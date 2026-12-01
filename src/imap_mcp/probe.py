"""Operator-only checks of the IMAP provider's own write restrictions."""

from __future__ import annotations

import datetime as dt
import imaplib
import re
import secrets
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager, suppress

from imap_tools import BaseMailBox
from imap_tools.errors import ImapToolsError

from ._imap_trace import TracedIMAP4_SSL, default_imap_tls_context, terminal_safe
from .accounts import Account
from .auth import CredentialProvider, CredentialUnavailable, credential_for
from .redact import MASK, redact, register

PREFIX = "imap-mcp-probe-"
REFUSALS = {"NO", "BAD"}
SOCKET_TIMEOUT = 30  # seconds per operation, as in the read-only client
_LIST_ITEM = re.compile(
    rb'\([^)]*\) (?:NIL|"(?:[^"\\]|\\["\\])*") (?:"((?:[^"\\]|\\["\\])*)"|([^ "\r\n]+))',
    re.IGNORECASE,
)
_LIST_QUOTED_ESCAPE = re.compile(rb'\\(["\\])')
_UID = re.compile(rb"[1-9][0-9]{0,9}")


class ProbeError(Exception):
    """A missing or unusable probe result."""


class UnguardedProbeClient(TracedIMAP4_SSL):
    """Use only the provider's command restrictions, outside the MCP server."""

    def read(self, size: int) -> bytes:
        data = super().read(size)
        self._emit_trace(f"IMAP < {MASK}" if self._auth_trace_command else data)
        return data

    def run_probe(self, command: str, *args: str | bytes) -> tuple[str, list[bytes | None]]:
        # imaplib raises for tagged BAD and drops the tagged text for successful
        # SELECT and UID results. Keep the actual reply for classification.
        if command == "SELECT":
            self.untagged_responses.clear()
        tag = self._command(command, *args)
        status, data = self._get_tagged_response(tag)
        self._check_bye()
        if status not in {"OK", *REFUSALS}:
            raise ProbeError(f"Неожиданный ответ на {command}: {status}")
        if command == "SELECT" and status == "OK":
            self.state = "SELECTED"
            # A server may downgrade SELECT to READ-ONLY. Do not let imaplib's
            # local veto stand in for the provider's actual tagged STORE reply.
            self.is_readonly = True
        return status, data


class _ProbeMailbox(BaseMailBox):
    def __init__(self, account: Account, trace: Callable[[str], None] | None):
        self.account = account
        self.trace = trace
        super().__init__()

    def _get_mailbox_client(self) -> UnguardedProbeClient:
        return UnguardedProbeClient(
            self.account.host,
            self.account.port,
            timeout=SOCKET_TIMEOUT,
            ssl_context=default_imap_tls_context(),
            tracer=self.trace,
        )

    def login(
        self, username: str, password: str, initial_folder: str | None = None
    ) -> _ProbeMailbox:
        if any(c in username or c in password for c in "\r\n\0"):
            raise ProbeError("Недопустимый символ в логине или пароле IMAP.")
        quoted = self.client._quote(password)[1:-1]
        # imaplib versions differ in whether _quote returns text or wire bytes.
        register(quoted.decode("utf-8", "replace") if isinstance(quoted, bytes) else quoted)
        return super().login(username, password, initial_folder)


_ERRORS = (OSError, imaplib.IMAP4.error, ImapToolsError, CredentialUnavailable, ProbeError)
type OpenSession = Callable[[], AbstractContextManager[UnguardedProbeClient]]


@contextmanager
def _session(
    account: Account, credential: CredentialProvider, trace: Callable[[str], None] | None
) -> Iterator[UnguardedProbeClient]:
    box = _ProbeMailbox(account, trace)
    client = box.client
    try:
        credential.login(box)
        yield client
    except BaseException:
        with suppress(Exception):
            client.shutdown()
        raise
    else:
        try:
            client.logout()
        except (OSError, imaplib.IMAP4.error):
            with suppress(Exception):
                client.shutdown()


def _list_probe_folders(client: UnguardedProbeClient, pattern: str) -> list[str]:
    status, data = client.list('""', pattern)
    if status != "OK":
        raise ProbeError(f"LIST {pattern}: {status} {_response_text(data)}")
    names = []
    for row in data:
        if row in (None, b""):
            continue
        if isinstance(row, tuple):
            name = row[1]  # mailbox name sent as a literal
        elif match := _LIST_ITEM.fullmatch(row):
            name = _LIST_QUOTED_ESCAPE.sub(rb"\1", match[1]) if match[1] is not None else match[2]
        else:
            # An unreadable row prevents reliable collision and rollback checks.
            raise ProbeError("Не удалось разобрать ответ LIST.")
        if name.startswith(PREFIX.encode("ascii")):
            names.append(name.decode("ascii", "backslashreplace"))
    return names


def _newest_seen(client: UnguardedProbeClient) -> bytes | None:
    status, data = client.uid("SEARCH", "SEEN")
    if status != "OK":
        raise ProbeError(f"UID SEARCH SEEN: {status} {_response_text(data)}")
    uids = [uid for row in data if row is not None for uid in row.split()]
    if any(not _UID.fullmatch(uid) or int(uid) > 2**32 - 1 for uid in uids):
        raise ProbeError("UID SEARCH SEEN вернул некорректный UID.")
    return max(uids, key=int, default=None)


def _response_text(data: list[bytes | None]) -> str:
    return ", ".join(repr(redact(item)) for item in data if item is not None)


def _print_reply(
    out: Callable[[str], None], command: str, status: str, data: list[bytes | None]
) -> None:
    out(f"{command} → {status} {_response_text(data)}".rstrip())


def _delete_folder(client: UnguardedProbeClient, folder: str, out: Callable[[str], None]) -> None:
    status, data = client.run_probe("DELETE", folder)
    _print_reply(out, f"DELETE {folder}", status, data)
    if status != "OK":
        raise ProbeError("Сервер отклонил удаление пробной папки.")


def _rollback(
    open_session: OpenSession,
    client: UnguardedProbeClient,
    folder: str,
    create_status: str | None,
    session_usable: bool,
    out: Callable[[str], None],
) -> None:
    if create_status in REFUSALS:
        return
    try:
        if session_usable:
            try:
                _delete_folder(client, folder, out)
                return
            except (OSError, imaplib.IMAP4.abort):
                # The DELETE may or may not have reached the server.
                pass
        with suppress(Exception):
            client.shutdown()
        with open_session() as fresh:
            if folder in _list_probe_folders(fresh, folder):
                _delete_folder(fresh, folder, out)
            else:
                out(f"После переподключения папка {folder} не найдена.")
    except KeyboardInterrupt:
        out(f"Проверьте и удалите пробную папку {folder} вручную, если она осталась.")
        raise
    except _ERRORS as e:
        out(f"Проверьте и удалите пробную папку {folder} вручную: {terminal_safe(redact(e))}")


def _write_probes(
    out: Callable[[str], None], open_session: OpenSession, results: dict[str, str]
) -> None:
    with open_session() as client:
        leftovers = _list_probe_folders(client, f"{PREFIX}*")
        for leftover in leftovers:
            out(f"Найдена пробная папка {leftover!r}. Она может использоваться другой проверкой.")
        if leftovers:
            out("Удаляйте оставшиеся папки вручную только после завершения всех проверок.")
        stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
        folder = f"{PREFIX}{stamp}-{secrets.token_hex(12)}"
        if folder in leftovers:
            raise ProbeError("Сгенерированное имя уже занято. Запустите проверку снова.")
        session_usable = False
        create_status = None
        try:
            create_status, data = client.run_probe("CREATE", folder)
            collision = create_status in REFUSALS and any(
                item and item.upper().startswith(b"[ALREADYEXISTS]") for item in data
            )
            if not collision:
                results["CREATE"] = create_status
            _print_reply(out, f"CREATE {folder}", create_status, data)
            if collision:
                raise ProbeError("Сгенерированное имя уже занято. Запустите проверку снова.")

            status, data = client.run_probe("SELECT", "INBOX")
            results["SELECT"] = status
            _print_reply(out, "SELECT INBOX", status, data)
            if status == "OK":
                _, data = client.response("PERMANENTFLAGS")
                out(f"PERMANENTFLAGS: {_response_text(data) or 'сервер не сообщил'}")
                uid = _newest_seen(client)
                if uid is None:
                    out("Нет прочитанного письма для безопасной пробы.")
                else:
                    flags = r"(\Seen)"
                    status, data = client.run_probe("UID", "STORE", uid, "+FLAGS.SILENT", flags)
                    results["UID STORE"] = status
                    command = f"UID STORE {uid.decode()} +FLAGS.SILENT {flags}"
                    _print_reply(out, command, status, data)
            session_usable = True
        finally:
            _rollback(open_session, client, folder, create_status, session_usable, out)


def _report(out: Callable[[str], None], results: dict[str, str]) -> int:
    probes = ("CREATE", "UID STORE")
    checked = ", ".join(op for op in probes if op in results) or "нет"
    unchecked = ["APPEND", "COPY", "EXPUNGE", "DELETE существующих папок"]
    unchecked[:0] = [op for op in probes if op not in results]
    out(f"Проверено: {checked}. Не проверено: {', '.join(unchecked)}.")
    if "SELECT" in results:
        out(f"Диагностика: SELECT INBOX → {results['SELECT']}.")
    accepted = [op for op in probes if results.get(op) == "OK"]
    if accepted:
        out(
            f"Сервер разрешил: {', '.join(accepted)}. "
            "Для этих операций защита в MCP обеспечена кодом."
        )
        return 1
    if results.get("CREATE") in REFUSALS and (
        results.get("SELECT") == "NO" or results.get("UID STORE") in REFUSALS
    ):
        if results.get("SELECT") == "NO":
            out("Сервер отклонил CREATE и SELECT INBOX. Проба UID STORE пропущена.")
        else:
            out("Сервер отклонил CREATE и UID STORE.")
        out("Код 0 описывает ответы на пробы. Причину отказа уточняйте по ответу сервера.")
        return 0
    out("Проверка неполная.")
    return 2


def verify_readonly(
    account: Account, *, yes: bool, out: Callable[[str], None], trace: Callable[[str], None] | None
) -> int:
    out(
        f"Аккаунт {account.key}: проверка попробует создать и удалить временную папку, "
        "а также повторно установить флаг «прочитано» на уже прочитанном письме в INBOX. "
        "SELECT и UID STORE могут повлиять на служебные данные синхронизации. "
        "Запускайте проверку только с разрешения владельца на тестовом или контролируемом "
        "ящике без параллельных проверок и сессий, которые могут менять письма или флаги."
    )
    results: dict[str, str] = {}
    try:
        if not yes and input(
            "Условия соблюдены и проверка разрешена? [y/N] "
        ).strip().lower() not in (
            "y",
            "yes",
            "да",
        ):
            out("Проверка отменена.")
            return _report(out, results)
    except (EOFError, KeyboardInterrupt):
        out("Проверка отменена.")
        return _report(out, results)

    credential = credential_for(account)
    try:
        status = credential.offline_status()
        if status.status != "ok":
            raise ProbeError(status.hint or status.status)

        def open_session() -> AbstractContextManager[UnguardedProbeClient]:
            return _session(account, credential, trace)

        _write_probes(out, open_session, results)
    except KeyboardInterrupt:
        out("Проверка прервана.")
    except _ERRORS as e:
        out(f"Ошибка проверки: {type(e).__name__}: {terminal_safe(redact(e))}")
    return _report(out, results)
