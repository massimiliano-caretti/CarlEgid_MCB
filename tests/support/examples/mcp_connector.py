"""
A minimal MCP connector (docs/EXTENDING.md "An MCP connector"): one entry of data/mcp_servers.json (or of
settings mcp_servers) that starts a real MCP server over stdio. The server is tests/support/fake_mcp_server.py, built
with the official `mcp` SDK; any other server is the same entry with its own command (pinned `<package>@<version>`
for the catalogue entries, AR-29) or a "url" for Streamable HTTP.

An MCP connector needs no CarlEgid code: the bridge (engine/integrations/mcp_bridge.py) starts it, lists its tools
(mcp__<server>__<tool>), registers them with the entry's permission policy and removes them when it stops.
"""

from __future__ import annotations

import sys
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1] / "fake_mcp_server.py"


def connector_entry(enabled: bool = True, permission: str = "ask") -> dict:
    """The mcp_servers.json entry: command + args (stdio), permission "ask" (default) or "auto", enabled."""
    return {"command": sys.executable, "args": [str(SERVER), "10"], "permission": permission, "enabled": enabled}


def servers(enabled: bool = True, permission: str = "ask") -> dict[str, dict]:
    return {"example": connector_entry(enabled, permission)}
