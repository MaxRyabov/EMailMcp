"""Form POST to an OAuth provider on urllib.request, with error classification (D3).

Standard library on purpose: system certificates and proxies from the environment
and the registry, no extra dependency. Tests replace `opener`.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Collection
from http.client import HTTPException

from ..redact import MASK, redact

TIMEOUT = 15
MAX_RESPONSE_BYTES = 64 * 1024
_SECRET_FIELDS = frozenset(
    {
        "access_token",
        "refresh_token",
        "client_secret",
        "device_code",
        "code",
        "code_verifier",
        "password",
    }
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: a 307/308 would resend client_secret or a token to
    another host, a 301-303 would turn the POST into a GET (RFC 9700)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


opener = urllib.request.build_opener(_NoRedirect)


class NetworkError(Exception):
    """No usable answer: timeout, connection failure, 5xx, a body that is not JSON."""

    def __init__(self, host: str, kind: str):
        super().__init__(f"сетевая ошибка при обращении к {host}: {kind}")
        self.host = host
        self.kind = kind


class ProviderError(Exception):
    """A 4xx answer carrying an OAuth `error` code."""

    def __init__(self, code: str):
        super().__init__("провайдер отклонил запрос OAuth")
        self.code = code


def _json(body: bytes) -> dict | None:
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def post_form(
    url: str,
    fields: dict[str, str],
    trace: Callable[[str], None] | None = None,
    *,
    secret_fields: Collection[str] = (),
) -> dict:
    """POST url-encoded `fields` and return the JSON object of a 2xx answer."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https":  # the body carries client_secret, codes and tokens
        raise ValueError(f"OAuth request needs https, got {parts.scheme!r}")
    host = parts.hostname or url
    body = urllib.parse.urlencode(fields).encode("ascii")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    if trace:
        # Mask named form fields before quoting so encoded secret values cannot leak.
        visible = {
            key: MASK if key in _SECRET_FIELDS or key in secret_fields else value
            for key, value in fields.items()
        }
        trace(redact(f"HTTP > POST {url} {urllib.parse.urlencode(visible, safe='*')}"))
    try:
        with opener.open(request, timeout=TIMEOUT) as resp:
            status, payload = resp.status, resp.read(MAX_RESPONSE_BYTES + 1)
    # HTTPError is a subclass of URLError and carries the provider's answer.
    except urllib.error.HTTPError as e:
        try:
            with e:
                status, payload = e.code, e.read(MAX_RESPONSE_BYTES + 1)
        except (TimeoutError, OSError, HTTPException) as read_error:
            raise NetworkError(host, type(read_error).__name__) from None
    except urllib.error.URLError as e:
        reason = e.reason
        kind = type(reason).__name__ if isinstance(reason, BaseException) else type(e).__name__
        raise NetworkError(host, kind) from None
    # HTTPException: e.g. IncompleteRead when the connection drops mid-body.
    except (TimeoutError, OSError, HTTPException) as e:
        raise NetworkError(host, type(e).__name__) from None
    if len(payload) > MAX_RESPONSE_BYTES:
        raise NetworkError(host, f"HTTP {status}: ответ больше 64 КиБ")
    data = _json(payload)
    if trace:
        # Provider text can echo encoded credentials in any field. Report only timing metadata.
        metadata = []
        if data is not None and 200 <= status < 300:
            for name in ("interval", "expires_in"):
                value = data.get(name)
                if type(value) is int and 0 < value <= 2**63 - 1:
                    metadata.append(f"{name}={value}")
        trace(" ".join([f"HTTP < {status}", *metadata]))

    if 400 <= status < 500 and data is not None and isinstance(data.get("error"), str):
        raise ProviderError(data["error"])
    if status >= 300:
        raise NetworkError(host, f"HTTP {status}")
    if data is None:
        raise NetworkError(host, "ответ не JSON")
    return data
