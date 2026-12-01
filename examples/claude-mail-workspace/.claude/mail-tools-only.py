"""Claude Code PreToolUse hook for the mail workspace."""

import json
import sys

try:
    event = json.load(sys.stdin)
    name = event["tool_name"]
except (ValueError, KeyError, TypeError):
    print("Could not read the Claude Code PreToolUse event.", file=sys.stderr)
    sys.exit(2)

if isinstance(name, str) and name.startswith("mcp__imap-mcp__"):
    server = event.get("mcp_server")
    if (
        isinstance(server, dict)
        and server.get("name") == "imap-mcp"
        and server.get("source") == "project"
    ):
        sys.exit(0)
    print("Claude Code did not identify this call as project imap-mcp.", file=sys.stderr)
else:
    print("This workspace permits only imap-mcp tools.", file=sys.stderr)
sys.exit(2)
