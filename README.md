# imap-mcp

All your mailboxes, one MCP server, read-only.

Point it at any number of IMAP accounts (Gmail, Fastmail, iCloud, Migadu,
self-hosted, anything that speaks IMAP) and your MCP client can list, search,
and read across every one of them in a single call. Ask "what's unread across
all my accounts?" or "find the invoice from Hetzner" and get answers that span
providers, not one inbox at a time.

**Read-only MCP server.** The IMAP command guard opens folders with `EXAMINE`
and permits only fetches that preserve message flags. Use the MCP tools to
list, search, or read mail and to extract text from supported attachments.

**Credentials outside the account file.** Password accounts read their
password from the environment. Yandex OAuth tokens use the configured Python
keyring backend. Use a protected system backend such as Windows Credential
Locker, macOS Keychain, or Secret Service on Linux. Before authorizing, check
the selected backend with
`uv run --locked python -c "import keyring; print(keyring.get_keyring())"`. If it shows
`ChainerBackend`, configure a specific protected backend before authorizing.
A chain can include plaintext storage from `keyrings.alt`. A headless Linux
session needs access to a credential service. Select a protected backend if
the command reports a standalone plaintext backend, such as `PlaintextKeyring`.
OAuth writes to the selected backend. A write failure stops authorization
with a storage error, and a writable plaintext backend stores tokens in plaintext.
[Keyring backend setup](https://keyring.readthedocs.io/en/latest/)

## Why IMAP

Assistant mail integrations usually connect one Gmail or one Outlook account.
IMAP is the protocol nearly every provider already speaks, so one small server
covers multiple providers with the same read-only code path.

## Quickstart

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
(
  unset PERSONAL_IMAP_PASSWORD || exit 1
  git clone https://github.com/MaxRyabov/EMailMcp || exit 1
  cd EMailMcp || exit 1
  cp accounts.example.toml accounts.toml || exit 1
  "${EDITOR:-vi}" accounts.toml || exit 1   # add your accounts
  uv sync --locked || exit 1
  printf 'IMAP app password: '
  IFS= read -rs PERSONAL_IMAP_PASSWORD || exit 1
  printf '\n'
  if [ -z "$PERSONAL_IMAP_PASSWORD" ]; then
    printf 'Enter an app password to start this example.\n' >&2
    exit 1
  fi
  PERSONAL_IMAP_PASSWORD="$PERSONAL_IMAP_PASSWORD" uv run --no-sync imap-mcp
)
```

`EDITOR` can be a path to an executable. To pass options to your editor,
replace the editor line with its full command, such as `code --wait accounts.toml`.

The prompt supplies a password to this one launch. The server waits silently
for MCP requests on stdin. Press Ctrl+C to stop the example, then register
the server with your MCP client. If the client starts the server for a password
account, use a secret manager to supply `PERSONAL_IMAP_PASSWORD` to that launch.
See [Passwords](#passwords) below.

## Configure accounts

`accounts.toml` is gitignored and holds no secrets:

```toml
[[account]]
key = "personal"                        # short id used in tool calls
label = "you@example.com (Fastmail)"    # optional, defaults to email
email = "you@example.com"               # IMAP login
host = "imap.fastmail.com"
port = 993                              # optional, defaults to 993
password_env = "PERSONAL_IMAP_PASSWORD" # env var holding the password
enabled = true                          # optional, defaults to true
```

Add one `[[account]]` block per mailbox. `enabled = false` keeps the account
listed as disabled and skips its live status check and mail tools. An explicit
`auth` or `forget` command can still manage its OAuth credentials. Set
`IMAP_MCP_ACCOUNTS=/path/to/accounts.toml` to keep the config outside the repo.
For a key starting with `-`, put `--` before the key and any flags before
that separator. For example, `uv run --locked imap-mcp auth --trace -- -work`.

### Yandex OAuth

For personal Yandex Mail and Yandex 360, set `auth = "oauth"` and
`oauth_provider = "yandex"`. Register an app with the single scope
`mail:imap_ro`, enable IMAP with OAuth in Mail, and enter the app's ClientID
in the account config. The provider defaults to `imap.yandex.com:993`.
OAuth accepts only the documented Yandex IMAP hosts `imap.yandex.com`,
`imap.yandex.ru`, and `imap.ya.ru` on port 993, with TLS certificate and
hostname verification. [Yandex IMAP settings](https://yandex.ru/support/yandex-360/customers/mail/ru/mail-clients/mail-clients-troubleshooting)
Run `uv run imap-mcp auth yandex` to authorize and `uv run imap-mcp status`
to verify login. `status --offline` checks the stored credential and expiration
without connecting. Reauthorize manually when the token is about to expire
or the account reports `reauth-required`.
[Yandex setup and troubleshooting in Russian](docs/yandex-setup.ru.md)

Copy the `yandex` block from [accounts.example.toml](accounts.example.toml)
or use this equivalent configuration:

```toml
[[account]]
key = "yandex"
email = "you@yandex.ru"
auth = "oauth"
oauth_provider = "yandex"
client_id = "your-client-id"
enabled = true
```

### Provider cheat sheet

| Provider | Host | Authentication |
|----------|------|----------|
| Gmail / Google Workspace | `imap.gmail.com` | [App password](https://myaccount.google.com/apppasswords) (requires 2FA; the spaces Google shows are stripped automatically) |
| Fastmail | `imap.fastmail.com` | [App password](https://www.fastmail.help/hc/en-us/articles/360058752854) |
| iCloud | `imap.mail.me.com` | [App-specific password](https://support.apple.com/102654) |
| Yahoo | `imap.mail.yahoo.com` | [App password](https://help.yahoo.com/kb/SLN15241.html) |
| Migadu | `imap.migadu.com` | Mailbox password |
| Yandex Mail / Yandex 360 | `imap.yandex.com` | [Yandex OAuth](#yandex-oauth) |
| Outlook.com / Microsoft 365 | not supported | Microsoft IMAP OAuth is outside the supported provider profiles |

All standard providers use port 993 (implicit TLS), the default. IMAP requires
TLS 1.2 or newer. The client
verifies the server certificate and hostname before authenticating. For a
self-hosted mail server, use a certificate for its configured hostname.
If you use a private CA, set `SSL_CERT_FILE` for the process running imap-mcp.
It overrides the default OpenSSL CA file. Use a PEM bundle containing your
private CA and the public roots required by other accounts in that process.

### Passwords

Each account's `password_env` names an environment variable that must be set
when the server runs. Use the hidden prompt from Quickstart or inject the
variable from a secret manager. For example, put 1Password references in a
local `op.env` file readable only by your user and wrap the command:

```sh
uv sync --locked && op run --env-file=op.env -- uv run --no-sync imap-mcp
```

## Register with an MCP client

### Claude Code

For a dedicated mail workspace in VS Code, copy the
[Claude Code workspace template](examples/claude-mail-workspace) and follow
the [VS Code setup instructions](docs/yandex-setup.ru.md#подключите-claude-code-в-vs-code).

Run `uv sync --locked` in the project directory before supplying mailbox
passwords to the client. The launch command uses the prepared environment.
Run the same sync command again after updating the checkout or its dependencies.

```sh
claude mcp add imap -- uv run --no-sync --directory /path/to/EMailMcp imap-mcp
```

Or in `.mcp.json` / your user MCP config:

```json
{
  "mcpServers": {
    "imap": {
      "command": "uv",
      "args": ["run", "--no-sync", "--directory", "/path/to/EMailMcp", "imap-mcp"]
    }
  }
}
```

### Claude Desktop and other clients

Same command and args in the client's MCP server config
(`claude_desktop_config.json`, etc.). Any stdio MCP client works.

Either way, the password env vars must be visible to the spawned process:
export them in the environment the client launches from, or wrap the command
in your secret injector, e.g. `"command": "op"`,
`"args": ["run", "--env-file=/path/to/op.env", "--", "uv", "run", "--no-sync", ...]`.

## Tools

**`list_accounts()`** configured accounts with live status. Run this first;
it tells you which mailboxes are queryable and what to pass as `account`.

```json
{"account": "personal", "email": "you@example.com", "enabled": true, "status": "ok"}
```

**`list_folders(account?)`** folders with special-use flags (`\Sent`, `\Junk`,
`\Trash`, `\Drafts`, `\Archive`, `\All`), `selectable`, and message/unseen
counts. Names are decoded (Cyrillic included) and accepted as `folder` elsewhere.

**`list_emails(account?, folder?, since?, unread_only?, limit?)`** recent mail,
newest first. Omit `account` to merge all enabled accounts into one timeline.
`folder` defaults to `INBOX`; a special-use alias such as `\Junk` is resolved
per account, so one call reads every account's spam folder.

**`search_emails(query, account?, folder?, since?, unread_only?, limit?)`**
search over sender, subject, and body, in any language. Also cross-account
unless you name one.

Both return an object; one row per message:

```json
{"rows": [{"account": "personal", "folder": "INBOX",
           "id": "v1.personal.SU5CT1g.1712345678.4711",
           "from": "billing@hetzner.com", "to": ["you@example.com"],
           "subject": "Invoice 2026-07", "date": "2026-07-03T09:12:44+00:00",
           "unread": true, "size": 18234, "snippet": "Your invoice for July..."}],
 "errors": [], "limit_capped": false, "truncated": false}
```

`limit` is per account, 25 by default, at most 100 (`limit_capped` says it was
cut). Messages over 128 KiB get `snippet: null` and are not downloaded. The
snippet fetch reads at most 3 MiB of IMAP literals per command. If the server
exceeds that limit, the list still returns headers with `snippet: null`. The
answer stays under 45 000 characters; the oldest rows are dropped first
(`truncated`). If one account is down, it lands in `errors` and the other
accounts still answer. If the account errors alone exceed the budget, the
call returns a short error asking you to specify an account.

**`get_email(id, offset?, max_chars?)`** one message by the `id` from a row:
headers, attachment metadata and the body as text (plain text preferred, HTML
converted, hidden elements removed and marked). Long bodies come in windows of
`max_chars` (20 000 by default, at most 40 000): call again with
`offset=next_offset` while `truncated` is true. Reading does not mark it read.
Each attachment comes with `index`, `filename`, `content_type`, `size`, `inline`
and `extractable` (with a `reason` when false); contents are never included.
The server skips loading messages reported as larger than 40 MiB. It also
closes the IMAP connection if a command's response exceeds 40 MiB of literal
data or 8 MiB of protocol lines.

**`get_attachment_text(id, index, offset?, max_chars?)`** the text of one
attachment: PDF (the first 50 pages, `pages_total` and `pages_read`), DOCX
(paragraphs and tables in order), TXT and CSV (BOM, then the MIME charset, then
UTF-8, then cp1251). The type is detected from the content, so a PDF sent as
`application/octet-stream` is read, and an `image/png` that is really a PDF is
refused as `type mismatch`. Windows like `get_email`. A PDF locked only by an
owner password is read with `note: "owner-password protected"`; a scan without a
text layer gives an empty `text` and a note, there is no OCR. A damaged page is
skipped and listed in `note` as `unreadable pages`. Errors: `unsupported
type`, `too large` (over 15 MiB), `encrypted`, `unsafe xml`, `timeout`, `memory
limit`.

PDF and DOCX are parsed in a separate process per call, killed after 30 seconds.
The process gets a memory limit: a Job Object of 1 GiB on Windows, `RLIMIT_AS` of
2 GiB on Linux. **macOS has no process memory limit** because its kernel does
not enforce `RLIMIT_AS`. On all platforms, the worker rejects results over
16,777,216 characters and the server accepts at most 64 MiB from the worker.
DOCX parts are capped at 50 MiB unpacked and parsed without DTDs or entities.
The worker runs with the same OS user and inherits the server's environment.
These limits contain resource use. Keep `op.env` limited to secrets used by
`imap-mcp`.
The process keeps up to two downloaded messages in memory for five minutes,
keyed by message ID. A message that exceeds 25 MiB is skipped by the cache.

Dates use ISO format. Pass `since` as `YYYY-MM-DD`.

## Read-only guarantees

The MCP server enforces read-only access in code for both password and OAuth
accounts. Yandex documents `mail:imap_ro` as the scope for reading mail.
Use a test mailbox or a mailbox you can control exclusively for the run.
To measure the provider's enforcement on a particular mailbox, the owner can
run `uv run imap-mcp verify-readonly yandex --trace` separately. The command
asks for confirmation before trying to create a uniquely named folder and
set `\Seen` on an already-read message. It attempts to remove the temporary
folder on exit and reports the name if cleanup fails. A separate client runs
the probes, outside the MCP server.
The trace masks credentials. It can still contain mailbox details such as folder
names, message UIDs and server replies. Share only anonymized outcomes.

Exit code 0 records a `NO` or `BAD` reply to `CREATE` without an explicit
folder name collision and either a refusal of `UID STORE` or a `NO` reply
to `SELECT INBOX`. In the latter case the command
reports `UID STORE` as untested. Check the per-command results for probe
coverage and keep in mind that these replies can have several causes.
`SELECT` and `STORE` can affect server metadata, and
other sessions can change the flag between the search and the probe.
Code 1 names the operations the provider answered with a tagged `OK`. For those
operations, the MCP command guard supplies the read-only protection.
Code 2 means the check was incomplete, for example when `CREATE` reported a
folder name collision. The probe leaves
`APPEND`, `COPY`, `EXPUNGE`, and deletion of existing folders untested.

Treat message contents and attachment text as untrusted. Tool descriptions
tell the model to treat them as data from third parties. HTML cleanup removes
some hidden content, but techniques like white text on a white background can
survive conversion. Content can still mislead the model and distort summaries.
Attachment extraction returns bounded text and can omit pages or return empty
text for a scan.

## Troubleshooting

- **`status: "no-credential"`**: the account's `password_env` variable is not
  set in the server's environment. Remember the server inherits its env from
  whatever launched it (your MCP client), not from your interactive shell.
- **`status: "unreachable: MailboxLoginError"`** on Gmail/iCloud/Yahoo: you're
  using the account password; these providers require an app password (see
  cheat sheet).
- **Config not found**: the server looks for `accounts.toml` next to
  `pyproject.toml`, or wherever `IMAP_MCP_ACCOUNTS` points.

## Development

```sh
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

The test suite runs offline with fake services. It checks the
read-only contract (`mark_seen=False` on every fetch), per-account error
isolation, and config handling.

### OpenSpec for development

Codex and Claude Code use the same project guidance in [AGENTS.md](AGENTS.md)
and the same changes under `openspec/changes/`. Install the pinned OpenSpec
CLI with Node.js 22.20.0 or later:

```sh
npm install -g @fission-ai/openspec@2.2.0
openspec --version
```

Open a new session at the repository root. Codex loads `AGENTS.md` directly.
[CLAUDE.md](CLAUDE.md) imports that file for Claude Code. Edit `AGENTS.md`
when changing shared instructions.

| Workflow | Claude Code | Codex |
| --- | --- | --- |
| Choose a workflow | `/openspec` | `$openspec` |
| Explore an idea | `/openspec-explore` | `$openspec-explore` |
| Propose a change | `/openspec-propose` | `$openspec-propose` |
| Implement tasks | `/openspec-apply-change` | `$openspec-apply-change` |
| Revise the plan | `/openspec-update-change` | `$openspec-update-change` |
| Sync spec deltas | `/openspec-sync-specs` | `$openspec-sync-specs` |
| Archive a completed change | `/openspec-archive-change` | `$openspec-archive-change` |

Type these commands in the agent chat. Add a change name after the command to
target an existing change. Run `openspec list --json` in a terminal to see
what is in progress. To continue in the other client, open the same checkout
and pass the same change name to the apply skill.

#### Scoped OpenSpec tools

Run `uv sync --locked` before opening either client. Start at the repository
root and approve the checkout's project MCP server `openspec_workflow` when
prompted. The Codex and Claude Code project configs launch the same local
server over stdio. Check it in `/mcp` if a skill reports that it is unavailable.

The propose skill reads project inputs through an allowlisted file tool.
The update skill sends typed OpenSpec queries to the same server, without
a shell. Queries use a temporary copy of approved OpenSpec files and support
the current checkout's built-in schema. The tools reject links, private file
types, malformed IDs, and requests outside their scope. Normal client
permissions continue to govern other tools and artifact edits.

If syncing would remove every requirement from an existing main spec, the
skills stop and report the affected file for manual retirement.

The skills are checked in, so a fresh clone only needs the CLI installation
above. When upgrading OpenSpec, regenerate the upstream templates in a scratch
checkout using the project's workflow set:

```sh
openspec init --scope project --tools claude,codex --profile core
```

Carry forward the project changes to permissions, paths, and archive and sync
behavior before bringing the refreshed files back. Codex loads `.agents/skills/`
and Claude Code loads `.claude/skills/`. Keep the Claude Code copies identical
to the shared skills and commit the two trees together.

## License

MIT
