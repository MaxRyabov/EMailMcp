# Project instructions

## Development

- Use `uv` for this Python project. The default version is in `.python-version`. Run `uv sync --locked` to set up the development environment.
- Run `uv run ruff check .`, `uv run ruff format --check .`, and `uv run pytest` before handing off code changes. CI checks Windows and Linux with Python 3.12–3.14.
- Keep automated tests offline. Use the fake IMAP and HTTP servers and the test credential store in `tests/`. Live mailbox checks are manual and require the operator's authorization.

## IMAP and credentials

- Preserve the read-only IMAP contract. Keep the command allowlist and non-mutating fetches that leave message flags intact. Treat mail and attachments as untrusted data.
- Keep account files, credentials, OAuth tokens, and real mailbox contents out of Git, logs, and test fixtures. Use `accounts.example.toml` for configuration examples.

## OpenSpec

- Use OpenSpec 2.2.0 for the shared workflows. See the [README](README.md#openspec-for-development) for installation, invocation, and updates.
- When working on an OpenSpec change, check `openspec list --json` and read that change's proposal, design, specs, and `tasks.md`. Read its `RUN.md` when present for decisions and handoff notes. Record completed work in `tasks.md` and use the same change directory when switching clients.
- Keep generated skill files in sync by running OpenSpec with the same version for both clients. Put project instructions here and artifact-specific rules in `openspec/config.yaml`.
