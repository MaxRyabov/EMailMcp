"""The CLI probe talks to a scripted server through the real IMAP client."""

import base64
import datetime as dt
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest
from fakeimap import FakeSocket, command_verb
from test_auth_oauth import ACCESS_TOKEN, TOKEN_RESPONSE
from test_auth_oauth import CONFIG as OAUTH_CONFIG

from imap_mcp import accounts, cli, probe
from imap_mcp.auth import store
from imap_mcp.probe import UnguardedProbeClient

PASSWORD = r'fake-"password\ending'


@dataclass
class ProbeServer:
    replies: dict[bytes, bytes] = field(default_factory=dict)
    folders: set[bytes] = field(default_factory=lambda: {b"INBOX"})
    permanentflags: bool = True
    literal_folder_names: bool = False
    create_collision: bool = False
    seen_uids: bytes = b"10 2 7"
    commands: list[tuple[bytes, bytes]] = field(default_factory=list)
    sockets: list[FakeSocket] = field(default_factory=list)
    interrupt_after: bytes | None = None
    fail_after: bytes | None = None

    def create_socket(self, timeout: float | None) -> FakeSocket:
        state = self

        class Socket(FakeSocket):
            def _reply(self, cmd: bytes) -> None:
                tag, verb = command_verb(cmd)
                state.commands.append((verb, cmd))
                if verb == b"LOGIN" and verb in state.replies:
                    self.inbox += tag + b" " + state.replies[verb] + b"\r\n"
                    return
                if verb in {b"CREATE", b"DELETE", b"SELECT", b"UID STORE", b"UID SEARCH", b"LIST"}:
                    suffix = state.replies.get(verb, b"OK done")
                    name = cmd.split()[-1]
                    if verb == b"CREATE" and state.create_collision:
                        state.folders.add(name)
                        suffix = b"NO [alreadyexists] mailbox exists"
                    if verb == b"DELETE" and name not in state.folders and suffix.startswith(b"OK"):
                        suffix = b"NO [NONEXISTENT] mailbox does not exist"
                    if suffix.startswith(b"OK"):
                        if verb == b"CREATE":
                            state.folders.add(name)
                        elif verb == b"DELETE":
                            state.folders.remove(name)
                        elif verb == b"SELECT":
                            self.inbox += b"* 4 EXISTS\r\n"
                            if state.permanentflags:
                                self.inbox += b"* OK [PERMANENTFLAGS (\\Seen)] flags\r\n"
                        elif verb == b"UID SEARCH":
                            self.inbox += b"* SEARCH " + state.seen_uids + b"\r\n"
                        elif verb == b"LIST":
                            for folder in sorted(state.folders):
                                # An unrelated response must never be treated as a leftover.
                                if name.endswith(b"*") or folder == name:
                                    if state.literal_folder_names:
                                        self.inbox += b'* LIST () "/" {%d}\r\n%s\r\n' % (
                                            len(folder),
                                            folder,
                                        )
                                    else:
                                        quoted = folder.replace(b"\\", b"\\\\").replace(
                                            b'"', b'\\"'
                                        )
                                        self.inbox += b'* LIST () "/" "' + quoted + b'"\r\n'
                    if state.interrupt_after == verb:
                        state.interrupt_after = None
                        raise KeyboardInterrupt
                    if state.fail_after == verb:
                        state.fail_after = None
                        raise TimeoutError("probe response lost")
                    self.inbox += tag + b" " + suffix + b"\r\n"
                else:
                    super()._reply(cmd)

        sock = Socket(timeout)
        self.sockets.append(sock)
        return sock

    @property
    def verbs(self):
        return [verb for verb, _ in self.commands if verb != b"CAPABILITY"]


@pytest.fixture
def probe_server(config, monkeypatch):
    fake = ProbeServer()
    monkeypatch.setattr(
        UnguardedProbeClient, "_create_socket", lambda self, t: fake.create_socket(t)
    )
    monkeypatch.setenv("ALPHA_PW", PASSWORD)
    return fake


def verify(*flags, account="alpha"):
    return cli.main(["verify-readonly", account, *flags])


@pytest.mark.parametrize(
    "select, store_status",
    [
        (b"NO rejected", None),
        (b"OK done", b"BAD rejected"),
        (b"OK [READ-ONLY] downgraded", b"NO rejected"),
    ],
)
def test_provider_denies_both_probes(probe_server, capsys, select, store_status):
    probe_server.replies.update({b"CREATE": b"NO rejected", b"SELECT": select})
    if store_status:
        probe_server.replies[b"UID STORE"] = store_status
    assert verify("--yes") == 0
    assert (b"UID STORE" in probe_server.verbs) == bool(store_status)
    assert b"DELETE" not in probe_server.verbs
    report = capsys.readouterr().out
    assert "CREATE " in report and "NO 'rejected'" in report
    assert "SELECT INBOX" in report and select.decode().split()[0] in report
    assert f"Диагностика: SELECT INBOX → {select.decode().split()[0]}." in report
    assert "APPEND, COPY, EXPUNGE, DELETE существующих папок" in report
    assert "Код 0 описывает ответы на пробы." in report
    if store_status:
        assert "PERMANENTFLAGS: '(\\\\Seen)'" in report
        assert rf"UID STORE 10 +FLAGS.SILENT (\Seen) → {store_status.decode().split()[0]}" in report
        assert "Сервер отклонил CREATE и UID STORE." in report
    else:
        assert "Проверено: CREATE. Не проверено: UID STORE," in report
        assert "Сервер отклонил CREATE и SELECT INBOX. Проба UID STORE пропущена." in report


def test_generated_name_already_present_before_create_is_left_alone(
    probe_server, capsys, monkeypatch
):
    stamp = dt.datetime(2000, 1, 1, tzinfo=dt.UTC)
    clock = SimpleNamespace(datetime=SimpleNamespace(now=lambda tz: stamp), UTC=dt.UTC)
    monkeypatch.setattr(probe, "dt", clock)
    monkeypatch.setattr(probe.secrets, "token_hex", lambda size: "1" * (size * 2))
    folder = b"imap-mcp-probe-20000101T000000Z-" + b"1" * 24
    probe_server.folders.add(folder)

    assert verify("--yes") == 2
    assert probe_server.verbs == [b"LOGIN", b"LIST"]
    assert probe_server.folders == {b"INBOX", folder}
    assert "Сгенерированное имя уже занято" in capsys.readouterr().out


def test_create_collision_after_list_is_inconclusive_and_preserves_folder(probe_server, capsys):
    probe_server.create_collision = True
    probe_server.replies[b"SELECT"] = b"NO rejected"

    assert verify("--yes") == 2
    assert b"CREATE" in probe_server.verbs
    assert b"SELECT" not in probe_server.verbs and b"DELETE" not in probe_server.verbs
    assert len(probe_server.folders) == 2
    report = capsys.readouterr().out
    assert "[alreadyexists]" in report
    assert "Сгенерированное имя уже занято" in report


def test_missing_permanentflags_does_not_prevent_store_probe(probe_server, capsys):
    probe_server.permanentflags = False
    probe_server.replies.update({b"CREATE": b"NO rejected", b"UID STORE": b"NO rejected"})
    assert verify("--yes") == 0
    assert b"UID STORE" in probe_server.verbs
    assert "PERMANENTFLAGS: сервер не сообщил" in capsys.readouterr().out


def test_accepted_probes_delete_only_the_new_folder(probe_server, capsys):
    old = b"imap-mcp-probe-previous-run"
    probe_server.folders.add(old)

    assert verify("--yes") == 1
    assert probe_server.folders == {b"INBOX", old}
    writes = {b"CREATE", b"DELETE", b"UID STORE"}
    assert [verb for verb in probe_server.verbs if verb in writes] == [
        b"CREATE",
        b"UID STORE",
        b"DELETE",
    ]
    pairs = {verb: cmd for verb, cmd in probe_server.commands if verb in writes}
    created = pairs[b"CREATE"].split()[-1]
    assert re.fullmatch(rb"imap-mcp-probe-\d{8}T\d{6}Z-[0-9a-f]{24}", created)
    assert created == pairs[b"DELETE"].split()[-1]
    assert pairs[b"UID STORE"].endswith(rb"UID STORE 10 +FLAGS.SILENT (\Seen)")
    output = capsys.readouterr().out
    assert output.index(old.decode()) < output.index("CREATE ")
    assert "Найдена пробная папка 'INBOX'" not in output
    assert "Она может использоваться другой проверкой" in output
    assert "Удаляйте оставшиеся папки вручную только после завершения всех проверок." in output
    assert "Сервер разрешил: CREATE, UID STORE." in output
    assert all(sock.closed for sock in probe_server.sockets)


def test_trace_emits_list_literal_with_one_prefix(probe_server, capsys):
    probe_server.literal_folder_names = True
    old = b"imap-mcp-probe-other"
    probe_server.folders.add(old)
    probe_server.replies.update({b"CREATE": b"NO rejected", b"SELECT": b"NO rejected"})

    assert verify("--yes", "--trace") == 0
    assert f"IMAP < '{old.decode()}'" in capsys.readouterr().err.splitlines()


def test_list_decodes_a_quoted_leftover_name(probe_server, capsys):
    old = b'imap-mcp-probe-folder\\with "quote"'
    probe_server.folders.add(old)
    probe_server.replies.update({b"CREATE": b"NO rejected", b"SELECT": b"NO rejected"})

    assert verify("--yes") == 0
    assert f"Найдена пробная папка {old.decode()!r}." in capsys.readouterr().out
    assert probe_server.folders == {b"INBOX", old}
    assert b"DELETE" not in probe_server.verbs


def test_trace_escapes_control_characters_in_server_lines(probe_server, capsys):
    text = "ответ\x1b\x07\u202e"
    probe_server.replies.update({b"CREATE": f"NO {text}".encode(), b"SELECT": b"NO rejected"})

    assert verify("--yes", "--trace") == 0
    err = capsys.readouterr().err
    assert r"NO ответ\x1b\x07\u202e" in err
    assert all(char not in err for char in "\x1b\x07\u202e")


@pytest.mark.parametrize("uids", [b"", b"10 0", b"10 4294967296", b"1,2", b"1:*"])
def test_missing_or_invalid_seen_uids_are_incomplete(probe_server, capsys, uids):
    probe_server.replies[b"CREATE"] = b"BAD rejected"
    probe_server.seen_uids = uids
    assert verify("--yes") == 2
    assert b"UID STORE" not in probe_server.verbs
    assert b"UID SEARCH" in probe_server.verbs
    text = capsys.readouterr().out
    assert "Проверка неполная." in text
    assert ("Нет прочитанного письма" if not uids else "некорректный UID") in text


def test_accepted_create_takes_priority_when_store_probe_is_skipped(probe_server, capsys):
    probe_server.seen_uids = b""

    assert verify("--yes") == 1
    assert b"UID STORE" not in probe_server.verbs
    assert probe_server.folders == {b"INBOX"}
    report = capsys.readouterr().out
    assert "Нет прочитанного письма" in report
    assert "Сервер разрешил: CREATE." in report


@pytest.mark.parametrize("response", [b"BAD syntax", b"WHAT unexpected", b"BYE bye"])
def test_select_requires_tagged_no_to_substitute_for_store(probe_server, response):
    probe_server.replies.update({b"CREATE": b"NO rejected", b"SELECT": response})
    assert verify("--yes") == 2
    assert b"UID STORE" not in probe_server.verbs


@pytest.mark.parametrize("create, expected", [(b"NO rejected", 2), (b"OK done", 1)])
def test_select_timeout_preserves_create_result_and_cleans_up(
    probe_server, capsys, create, expected
):
    probe_server.replies[b"CREATE"] = create
    probe_server.fail_after = b"SELECT"

    assert verify("--yes") == expected
    assert b"UID STORE" not in probe_server.verbs
    assert (b"DELETE" in probe_server.verbs) == (expected == 1)
    assert probe_server.folders == {b"INBOX"}
    assert "probe response lost" in capsys.readouterr().out


@pytest.mark.parametrize("interrupt_after, expected", [(b"CREATE", 2), (b"SELECT", 1)])
def test_interrupt_rolls_back_even_when_create_reply_is_lost(
    probe_server, capsys, interrupt_after, expected
):
    probe_server.interrupt_after = interrupt_after
    assert verify("--yes") == expected
    assert probe_server.folders == {b"INBOX"}
    assert probe_server.verbs.count(b"LOGIN") == 2  # initial connection and cleanup retry
    assert b"DELETE" in probe_server.verbs
    assert "Проверка прервана." in capsys.readouterr().out
    assert all(sock.closed for sock in probe_server.sockets)


def test_lost_create_response_is_incomplete_and_rolls_back(probe_server):
    probe_server.fail_after = b"CREATE"
    assert verify("--yes") == 2
    assert b"DELETE" in probe_server.verbs
    assert probe_server.folders == {b"INBOX"}


def test_interrupt_during_delete_stops_cleanup_without_reconnect(probe_server, capsys):
    probe_server.interrupt_after = b"DELETE"

    assert verify("--yes") == 1
    assert probe_server.verbs.count(b"LOGIN") == probe_server.verbs.count(b"DELETE") == 1
    command = next(cmd for verb, cmd in probe_server.commands if verb == b"CREATE")
    folder = command.split()[-1].decode()
    report = capsys.readouterr().out
    assert f"удалите пробную папку {folder} вручную" in report
    assert "Проверка прервана." in report
    assert all(sock.closed for sock in probe_server.sockets)


def test_failed_cleanup_names_the_folder_and_does_not_hide_accepted_write(probe_server, capsys):
    probe_server.replies[b"DELETE"] = b"NO delete blocked"
    assert verify("--yes") == 1
    leftover = (probe_server.folders - {b"INBOX"}).pop().decode()
    output = capsys.readouterr().out
    assert f"DELETE {leftover} → NO" in output
    assert f"удалите пробную папку {leftover} вручную" in output


@pytest.mark.parametrize("confirmation_error", [None, EOFError, KeyboardInterrupt])
def test_declined_confirmation_precedes_network_and_says_what_would_change(
    probe_server, monkeypatch, capsys, confirmation_error
):
    def decline(prompt):
        plan = capsys.readouterr().out
        assert "создать и удалить временную папку" in plan and "прочитанном письме" in plan
        assert "служебные данные синхронизации" in plan
        assert "без параллельных проверок" in plan
        assert "Условия соблюдены и проверка разрешена?" in prompt
        if confirmation_error is not None:
            raise confirmation_error
        return "n"

    monkeypatch.setattr("builtins.input", decline)
    assert verify() == 2
    assert probe_server.sockets == []
    assert "Проверка отменена." in capsys.readouterr().out


def test_affirmative_confirmation_enables_probe(probe_server, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "да")
    assert verify() == 1
    assert b"CREATE" in probe_server.verbs


@pytest.mark.parametrize("quote_returns_bytes", [False, True])
def test_yes_bypasses_confirmation_and_trace_redacts_quoted_password(
    probe_server, monkeypatch, capsys, quote_returns_bytes
):
    def no_prompt(_):
        pytest.fail("--yes must bypass the prompt")

    monkeypatch.setattr("builtins.input", no_prompt)
    if quote_returns_bytes:
        original_quote = UnguardedProbeClient._quote

        def quote_bytes(client, value):
            quoted = original_quote(client, value)
            return quoted.encode() if isinstance(quoted, str) else quoted

        monkeypatch.setattr(UnguardedProbeClient, "_quote", quote_bytes)
    escaped = PASSWORD.replace("\\", "\\\\").replace('"', '\\"')
    probe_server.replies[b"CREATE"] = f"NO {escaped} {PASSWORD}".encode()
    probe_server.replies[b"SELECT"] = b"NO rejected"

    assert verify("--yes", "--trace") == 0
    out, err = capsys.readouterr()
    assert "LOGIN ***" in err and "IMAP < " in err
    assert "CREATE" in out and "NO '*** ***'" in out
    assert PASSWORD not in out + err and escaped not in out + err


def test_short_password_is_masked_in_login_failure(probe_server, monkeypatch, capsys):
    password = 'a"b'
    escaped = r"a\"b"
    monkeypatch.setenv("ALPHA_PW", password)
    probe_server.replies[b"LOGIN"] = f"NO [AUTHENTICATIONFAILED] {escaped} {password}".encode()

    assert verify("--yes", "--trace") == 2
    out, err = capsys.readouterr()
    assert password not in out + err and escaped not in out + err
    assert "[AUTHENTICATIONFAILED]" in out and "[AUTHENTICATIONFAILED]" in err


def test_trace_redacts_oauth_wire_payload_and_echoed_secrets(probe_server, config, capsys):
    config.write_text(OAUTH_CONFIG, encoding="utf-8")
    accounts.clear_cache()
    now = time.time()
    refresh = TOKEN_RESPONSE["refresh_token"]
    store.save_tokens(
        "yandex", store.Tokens(ACCESS_TOKEN, refresh, now + 3600, now, "mail:imap_ro")
    )
    probe_server.replies[b"CREATE"] = f"NO {ACCESS_TOKEN} {refresh}".encode()
    probe_server.replies[b"SELECT"] = b"NO rejected"

    assert verify("--yes", "--trace", account="yandex") == 0
    out, err = capsys.readouterr()
    b64 = base64.b64encode(
        f"user=me@yandex.ru\x01auth=Bearer {ACCESS_TOKEN}\x01\x01".encode()
    ).decode()
    assert probe_server.sockets[0].auth_responses == [b64.encode()]
    assert "AUTHENTICATE XOAUTH2" in err and "NO '*** ***'" in out
    assert all(secret not in out + err for secret in (ACCESS_TOKEN, refresh, b64))


@pytest.mark.parametrize("key", ["off", "missing"])
def test_verify_rejects_disabled_or_unknown_account_before_network(probe_server, key, monkeypatch):
    monkeypatch.setenv("OFF_PW", "fake-disabled-password")
    assert verify("--yes", account=key) == 2
    assert not probe_server.sockets


def test_login_rejects_multiline_password_before_writing_credentials(probe_server, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "fake\npassword")
    assert verify("--yes") == 2
    assert b"LOGIN" not in probe_server.verbs
    assert b"CREATE" not in probe_server.verbs


def test_server_entry_point_serves_a_tool_without_loading_probe(tmp_path, monkeypatch):
    config = tmp_path / "accounts.toml"
    config.write_text("", encoding="utf-8")
    monkeypatch.setenv("IMAP_MCP_ACCOUNTS", str(config))
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            """
import asyncio
import sys
from mcp.client import Client
from imap_mcp import main, server

async def call_tool():
    async with Client(server.mcp) as client:
        result = await client.call_tool("list_accounts", {})
        assert not result.is_error, result

server.mcp.run = lambda: asyncio.run(call_tool())
assert main([]) == 0
assert 'imap_mcp.probe' not in sys.modules
""",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
