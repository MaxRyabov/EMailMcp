"""IMAP wire tracing shared by the read-only server and CLI probe."""

import imaplib
import ssl
import sys
from collections.abc import Callable
from contextlib import suppress

from .redact import MASK, redact

# RFC 5530 authentication reply codes without parameters.
_AUTH_REPLY_CODES = frozenset(
    {"AUTHENTICATIONFAILED", "AUTHORIZATIONFAILED", "EXPIRED", "PRIVACYREQUIRED", "UNAVAILABLE"}
)


def auth_reply_code(text: str) -> str:
    code, closing, _ = text.removeprefix("[").partition("]")
    return f"[{code}]" if text.startswith("[") and closing and code in _AUTH_REPLY_CODES else ""


def default_imap_tls_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.minimum_version = max(context.minimum_version, ssl.TLSVersion.TLSv1_2)
    return context


def terminal_safe(text: str) -> str:
    """Keep printable text and visibly escape controls, including line separators."""
    if text.isprintable():
        return text
    return "".join(char if char.isprintable() else repr(char)[1:-1] for char in text)


class TracedIMAP4_SSL(imaplib.IMAP4_SSL):  # noqa: N801 -- mirrors imaplib.IMAP4_SSL
    def __init__(self, *args, tracer: Callable[[str], None] | None = None, **kwargs):
        # Set before imaplib reads the greeting.
        self.tracer = tracer
        self._auth_trace_command = None
        self._auth_trace_started = False
        super().__init__(*args, **kwargs)

    def _emit_trace(self, message: str | bytes) -> None:
        if self.tracer:
            try:
                safe = redact(message)
                line = f"IMAP < {safe!r}" if isinstance(message, bytes) else terminal_safe(safe)
                self.tracer(line)
            except Exception:
                # A failed trace sink must not interrupt a protocol operation.
                self.tracer = None
                with suppress(Exception):
                    print("Трассировка IMAP отключена из-за ошибки вывода.", file=sys.stderr)

    def _command(self, name: str, *args):
        command = name.upper()
        self._auth_trace_command = command if command in {"LOGIN", "AUTHENTICATE"} else None
        self._auth_trace_started = False
        return super()._command(name, *args)

    def send(self, data: bytes) -> None:
        if self.tracer:
            line = bytes(data).decode("utf-8", "replace").rstrip("\r\n")
            if self._auth_trace_command and self._auth_trace_started:
                line = MASK if line else ""
            elif self._auth_trace_command:
                self._auth_trace_started = True
                visible = 2 if self._auth_trace_command == "LOGIN" else 3
                parts = line.split(maxsplit=visible)
                if len(parts) > visible:
                    parts[visible] = MASK
                line = " ".join(parts)
            self._emit_trace(f"IMAP > {line}")
        return super().send(data)

    def _get_line(self) -> bytes:
        line = super()._get_line()
        if self.tracer:
            text = line.decode("utf-8", "replace")
            if self._auth_trace_command:
                # A provider may echo credentials in a challenge or tagged reply.
                parts = text.split(maxsplit=2)
                if text.startswith("+"):
                    text = f"+ {MASK}" if text[1:].strip() else "+"
                elif len(parts) >= 2 and parts[1] in {"OK", "NO", "BAD", "BYE", "CAPABILITY"}:
                    if len(parts) == 3:
                        code = auth_reply_code(parts[2])
                        parts[2] = f"{code} {MASK}" if code else MASK
                    text = " ".join(parts)
                else:
                    text = MASK
            self._emit_trace(f"IMAP < {text}")
        return line
