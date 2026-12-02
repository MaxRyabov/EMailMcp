"""auth/store.py on an in-memory keyring and auth/http.py on a scripted opener."""

import http.client as http_client
import json
import urllib.error
import urllib.parse

import keyring
import pytest
from fakehttp import FakeOpener, reply
from keyring.backends import Windows, fail
from keyring.backends.Windows import WinVaultKeyring

from imap_mcp.auth import http, store

TOKENS = store.Tokens(
    access_token="y0_access-token-value",
    refresh_token="1:refresh-token-value",
    expires_at=2_000_000_000.0,
    obtained_at=1_900_000_000.0,
    scope="mail:imap_ro",
)


# --- store ------------------------------------------------------------------------


def test_tokens_roundtrip_one_json_record_and_secret_apart(memory_keyring):
    store.save_tokens("yandex", TOKENS)
    store.save_client_secret("yandex", "client-secret-value")
    assert store.load_tokens("yandex") == TOKENS
    assert store.load_client_secret("yandex") == "client-secret-value"
    assert set(memory_keyring.data) == {
        ("imap-mcp", "yandex"),
        ("imap-mcp", "yandex:client_secret"),
    }
    assert json.loads(memory_keyring.data[("imap-mcp", "yandex")])["scope"] == "mail:imap_ro"


def test_missing_records_and_delete():
    assert store.load_tokens("yandex") is None
    assert store.load_client_secret("yandex") is None
    assert store.delete_tokens("yandex") is False
    store.save_tokens("yandex", TOKENS)
    assert store.delete_tokens("yandex") is True
    assert store.load_tokens("yandex") is None


def test_failed_delete_of_existing_record_is_an_error(memory_keyring, monkeypatch):
    store.save_tokens("yandex", TOKENS)

    def refuse(service, username):
        raise keyring.errors.PasswordDeleteError(username)

    monkeypatch.setattr(memory_keyring, "delete_password", refuse)
    with pytest.raises(store.StoreError, match="не удалось удалить"):
        store.delete_tokens("yandex")


def test_corrupt_record_is_reported(memory_keyring):
    memory_keyring.data[("imap-mcp", "yandex")] = "{not json"
    with pytest.raises(store.CorruptRecord, match="yandex"):
        store.load_tokens("yandex")


def test_record_over_credential_manager_limit_is_not_written(memory_keyring):
    long = store.Tokens(**{**TOKENS.__dict__, "access_token": "x" * 1300})
    with pytest.raises(store.StoreError) as e:
        store.save_tokens("yandex", long)
    assert "лимит 1280" in str(e.value)
    assert str(len(json.dumps(long.__dict__))) in str(e.value)
    assert memory_keyring.data == {}


def test_unavailable_backend_names_it():
    keyring.set_keyring(fail.Keyring())
    with pytest.raises(store.StoreError, match=r"keyring\.backends\.fail\.Keyring"):
        store.load_tokens("yandex")


class FakeWinVault(WinVaultKeyring):
    """WinVaultKeyring type without win32cred: persist is a plain attribute here."""

    persist = None

    def get_password(self, service, username):
        return None


def test_persist_local_machine_only_on_windows_backend(memory_keyring):
    store.load_tokens("yandex")
    assert not hasattr(memory_keyring, "persist")

    win = FakeWinVault()
    keyring.set_keyring(win)
    store.load_tokens("yandex")
    assert win.persist == "local_machine"


def test_native_windows_keyring_failure_is_reported_without_error_details(monkeypatch):
    if not hasattr(Windows, "pywintypes"):
        pytest.skip("native Windows keyring adapter unavailable")

    def refuse_write(credential, flags):
        raise Windows.pywintypes.error(5, "CredWrite", "private backend diagnostic")

    monkeypatch.setattr(FakeWinVault, "_read_credential", lambda self, target: None)
    monkeypatch.setattr(Windows.win32cred, "CredWrite", refuse_write)
    keyring.set_keyring(FakeWinVault())
    with pytest.raises(store.StoreError, match="FakeWinVault") as error:
        store.save_tokens("yandex", TOKENS)
    assert "private backend diagnostic" not in str(error.value)


# --- http -------------------------------------------------------------------------

URL = "https://oauth.yandex.ru/token"


@pytest.fixture
def opener(monkeypatch):
    fake = FakeOpener()
    monkeypatch.setattr(http, "opener", fake)
    return fake


def test_post_form_returns_json_with_timeout(opener):
    opener.script[URL] = [reply(200, {"access_token": "t"})]
    assert http.post_form(URL, {"a": "1"}) == {"access_token": "t"}
    assert opener.requests == [("POST", URL, {"a": "1"}, 15)]


def test_plain_http_is_refused_before_sending(opener):
    with pytest.raises(ValueError, match="https"):
        http.post_form("http://oauth.yandex.ru/token", {"client_secret": "s"})
    assert opener.requests == []


def test_4xx_with_error_is_provider_error(opener):
    body = {"error": "invalid_grant", "error_description": "Code has expired"}
    opener.script[URL] = [reply(400, body)]
    with pytest.raises(http.ProviderError) as e:
        http.post_form(URL, {})
    assert e.value.code == "invalid_grant"
    assert "Code has expired" not in str(e.value)


@pytest.mark.parametrize(
    "answer, kind",
    [
        (reply(503, {"error": "unavailable"}), "HTTP 503"),
        (reply(400, b"<html>bad request</html>"), "HTTP 400"),
        (reply(200, b"<html>captive portal</html>"), "ответ не JSON"),
        (TimeoutError("timed out"), "TimeoutError"),
        (urllib.error.URLError(ConnectionRefusedError()), "ConnectionRefusedError"),
        (urllib.error.URLError("getaddrinfo failed"), "URLError"),
        (http_client.IncompleteRead(b"{", 10), "IncompleteRead"),
    ],
)
def test_network_errors_name_host_and_kind(opener, answer, kind):
    opener.script[URL] = [answer]
    with pytest.raises(http.NetworkError) as e:
        http.post_form(URL, {})
    assert (e.value.host, e.value.kind) == ("oauth.yandex.ru", kind)
    assert "oauth.yandex.ru" in str(e.value)


def test_real_opener_does_not_follow_redirects():
    assert any(isinstance(h, http._NoRedirect) for h in http.opener.handlers)
    assert http._NoRedirect().redirect_request(None, None, 307, "", {}, "https://evil") is None


def test_redirect_answer_is_network_error(opener):
    opener.script[URL] = [reply(307, b"")]
    with pytest.raises(http.NetworkError, match="HTTP 307"):
        http.post_form(URL, {"client_secret": "s"})


def test_trace_is_redacted(opener):
    opener.script[URL] = [reply(200, {"access_token": "y0_secret-access-token"})]
    lines = []
    http.post_form(URL, {"client_secret": "secret-value-123", "code": "1234567"}, lines.append)
    assert lines[0].startswith(f"HTTP > POST {URL}")
    assert lines[1].startswith("HTTP < 200")
    joined = "\n".join(lines)
    assert "secret-value-123" not in joined
    assert "y0_secret-access-token" not in joined


def test_trace_projects_only_http_status_and_numeric_timing(opener):
    response = {
        "access_token": {"first": "mock credential", "second": "mock credential suffix"},
        "wrapper": [{"refresh_token": ["mock credential in nested field"]}],
        "provider_extension": "mock+credential%2Fvalue",
        "expires_in": 300,
        "interval": "unexpected text",
    }
    opener.script[URL] = [reply(200, response)]
    lines = []

    assert http.post_form(URL, {}, lines.append) == response
    assert lines[1] == "HTTP < 200 expires_in=300"


def test_trace_only_reports_status_for_non_json_body(opener):
    opener.script[URL] = [reply(200, b"<html>mock credential</html>")]
    lines = []

    with pytest.raises(http.NetworkError, match="ответ не JSON"):
        http.post_form(URL, {}, lines.append)

    assert lines[1] == "HTTP < 200"


@pytest.mark.parametrize("status", [200, 400])
def test_response_larger_than_limit_is_rejected_before_parsing_or_tracing(opener, status):
    response = {"error": "invalid_grant", "padding": "x" * http.MAX_RESPONSE_BYTES}
    opener.script[URL] = [reply(status, response)]
    lines = []

    with pytest.raises(http.NetworkError, match=f"HTTP {status}: ответ больше 64 КиБ"):
        http.post_form(URL, {}, lines.append)

    assert len(lines) == 1 and lines[0].startswith("HTTP >")


def test_trace_masks_standard_oauth_form_secrets(opener):
    opener.script[URL] = [reply(200, {})]
    fields = {"code": "authorization+/= example", "code_verifier": "pkce+/= example"}
    lines = []
    assert http.post_form(URL, fields, lines.append) == {}
    assert opener.requests == [("POST", URL, fields, 15)]
    assert lines[0].endswith("code=***&code_verifier=***")
    for secret in fields.values():
        assert secret not in lines[0]
        assert urllib.parse.quote_plus(secret) not in lines[0]
