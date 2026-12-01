"""Claude Code PreToolUse hook for the mail workspace."""

import json
import sys

BLOCK_TOOL = 2  # Claude Code treats this exit code as a blocking hook error.

try:
    event = json.load(sys.stdin)
except ValueError:
    print("Could not read the Claude Code PreToolUse event.", file=sys.stderr)
    sys.exit(BLOCK_TOOL)

name = event.get("tool_name") if isinstance(event, dict) else None
if not isinstance(name, str):
    print("The Claude Code PreToolUse event has no valid tool_name.", file=sys.stderr)
    sys.exit(BLOCK_TOOL)

if name.startswith("mcp__imap-mcp__"):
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
sys.exit(BLOCK_TOOL)
