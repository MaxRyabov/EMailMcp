"""Claude Code PreToolUse hook for the mail workspace."""

import json
import sys

try:
    event = json.load(sys.stdin)
    name = event["tool_name"]
    server = event["mcp_server"]
    if (
        isinstance(name, str)
        and name.startswith("mcp__imap-mcp__")
        and server["name"] == "imap-mcp"
        and server["source"] == "project"
    ):
        sys.exit(0)
except (ValueError, KeyError, TypeError):
    pass

print("This workspace permits only imap-mcp tools.", file=sys.stderr)
sys.exit(2)
