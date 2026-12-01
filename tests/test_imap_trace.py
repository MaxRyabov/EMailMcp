import base64

import pytest
from fakeimap import FakeSocket, verbs

from imap_mcp.guard import ReadOnlyMailBox


@pytest.mark.parametrize("inline", [False, True])
def test_trace_hides_auth_payload_and_server_echo(sockets, monkeypatch, inline):
    payload = b"\x00example-user\x00example-password"
    encoded = base64.b64encode(payload)
    lines = []

    def finish_auth(sock, tag):
        sock.inbox += tag + b" OK " + encoded + b"\r\n"

    monkeypatch.setattr(FakeSocket, "_finish_auth", finish_auth)
    normal_reply = FakeSocket._reply

    def reply_with_challenge(sock, command):
        normal_reply(sock, command)
        if sock.inbox.endswith(b"+ \r\n"):
            sock.inbox[-2:] = encoded + b"\r\n"

    monkeypatch.setattr(FakeSocket, "_reply", reply_with_challenge)
    box = ReadOnlyMailBox("example.invalid", tracer=lines.append)
    if inline:
        assert box.client._simple_command("AUTHENTICATE", "PLAIN", encoded)[0] == "OK"
    else:
        assert box.client.authenticate("PLAIN", lambda _: payload)[0] == "OK"
        assert sockets[-1].auth_responses == [encoded]
        assert "IMAP < + ***" in lines
    assert encoded in sockets[-1].sent
    assert any(
        line.endswith("AUTHENTICATE PLAIN ***" if inline else "AUTHENTICATE PLAIN")
        for line in lines
    )
    assert any(line.endswith("OK ***") for line in lines)
    assert encoded.decode() not in "\n".join(lines)
    box.client.noop()
    assert lines[-1].endswith("OK done")
    box.client.logout()


@pytest.mark.parametrize("prefix", ["IMAP < ", "IMAP > "])
def test_failing_tracer_does_not_interrupt_protocol(sockets, prefix):
    failures = []

    def trace(message):
        if message.startswith(prefix):
            failures.append(message)
            raise OSError("trace sink is closed")

    box = ReadOnlyMailBox("example.invalid", tracer=trace)
    box.login("example-user", "example-password", initial_folder=None)
    box.folder.set("INBOX", readonly=True)
    box.client.logout()

    assert verbs(sockets[-1]) == [b"LOGIN", b"EXAMINE", b"LOGOUT"]
    assert sockets[-1].closed
    assert len(failures) == 1
