"""UID SEARCH for the tools, including queries in Cyrillic (D9).

imaplib sends at most one literal per command, at its end, while the criterion
`OR OR FROM q SUBJECT q TEXT q` holds the query three times. A non-ASCII query is
therefore sent as three commands, one per field, each with the UTF-8 query as a
trailing literal; the UIDs are merged here. An ASCII query keeps the imap-tools
path: one `UID SEARCH CHARSET US-ASCII` without a literal, as upstream does.
"""

from __future__ import annotations

import datetime as dt
import heapq
import re
from collections.abc import Iterable, Iterator

from imap_tools import AND, OR, MailBox

from .pool import MailError

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_FIELDS = ("FROM", "SUBJECT", "TEXT")
_UID_TOKEN = re.compile(rb"\S+")
_MAX_UID = 2**32 - 1


def criteria(query: str | None, since: dt.date | None, unread_only: bool):
    """imap-tools criteria for the ASCII path."""
    parts = []
    if query:
        parts.append(OR(from_=query, subject=query, text=query))
    if since:
        parts.append(AND(date_gte=since))
    if unread_only:
        parts.append(AND(seen=False))
    if not parts:
        return AND(all=True)
    return AND(*parts) if len(parts) > 1 else parts[0]


def _imap_date(d: dt.date) -> str:
    return f"{d.day}-{_MONTHS[d.month - 1]}-{d.year}"  # not strftime: locale-independent


def uids(
    box: MailBox, query: str | None, since: dt.date | None, unread_only: bool, *, limit: int
) -> list[int]:
    """Keep up to limit distinct matching UIDs, largest first."""
    if limit <= 0:
        return []
    if query is None or query.isascii():
        candidates = map(_parse_uid, box.uids(criteria(query, since, unread_only)))
    else:
        candidates = _utf8_uids(box, query, since, unread_only)
    return _latest_unique(candidates, limit)


def _utf8_uids(box: MailBox, query: str, since: dt.date | None, unread_only: bool) -> Iterator[int]:
    common = []
    if since:
        common += ["SINCE", _imap_date(since)]
    if unread_only:
        common.append("UNSEEN")
    client = box.client
    literal = query.encode("utf-8")
    for field in _FIELDS:
        client.literal = literal
        typ, data = client.uid("SEARCH", "CHARSET", "UTF-8", *common, field)
        if typ != "OK":
            raise MailError(f"сервер отклонил поиск по {field}: {_text(data)}")
        for line in data:
            if line:
                for match in _UID_TOKEN.finditer(line):
                    yield _parse_uid(match.group())


def _parse_uid(value: str | bytes) -> int:
    if len(value) <= 10 and value.isascii() and value.isdigit():
        uid = int(value)
        if 0 < uid <= _MAX_UID:
            return uid
    raise MailError("сервер вернул недопустимый UID в ответе SEARCH")


def _latest_unique(candidates: Iterable[int], limit: int) -> list[int]:
    """Track only the largest distinct UIDs across all replies."""
    retained: set[int] = set()
    heap: list[int] = []
    for uid in candidates:
        if uid in retained:
            continue
        if len(heap) < limit:
            heapq.heappush(heap, uid)
        elif uid > heap[0]:
            retained.remove(heapq.heapreplace(heap, uid))
        else:
            continue
        retained.add(uid)
    return sorted(heap, reverse=True)


def _text(data) -> str:
    return " ".join(d.decode("utf-8", "replace") for d in data if isinstance(d, bytes))
