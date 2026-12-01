"""IMAP wire tracing shared by the read-only server and CLI probe."""

import imaplib
from collections.abc import Callable

from .redact import redact


class TracedIMAP4_SSL(imaplib.IMAP4_SSL):  # noqa: N801 -- mirrors imaplib.IMAP4_SSL
    def __init__(self, *args, tracer: Callable[[str], None] | None = None, **kwargs):
        # Set before imaplib reads the greeting.
        self.tracer = tracer
        super().__init__(*args, **kwargs)

    def send(self, data):
        if self.tracer:
            parts = bytes(data).decode("utf-8", "replace").rstrip("\r\n").split(" ", 2)
            # The password on the wire can differ from the original due to quoting.
            if len(parts) == 3 and parts[1] == "LOGIN":
                parts[2] = "***"
            self.tracer(redact(f"IMAP > {' '.join(parts)}"))
        return super().send(data)

    def _get_line(self):
        line = super()._get_line()
        if self.tracer:
            self.tracer(redact(f"IMAP < {line.decode('utf-8', 'replace')}"))
        return line
