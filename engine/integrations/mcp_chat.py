"""
MCP servers of one chat request (POST /api/chat "mcp_servers"): the custom tools a script hosts in its own process
(carlegid_sdk.create_mcp_server, integrations/python-client) joined to the bridge for THAT chat's turn only.

    "mcp_servers": {"calc": {"url": "http://127.0.0.1:53127/mcp", "headers": {"Authorization": "Bearer ..."}}}

Rules (consent and scope):
  - owner only: a network user's request (or one from another host) with servers is refused by the route; the
    script runs with the owner's token on this computer, so registering them is the owner's own choice;
  - Streamable HTTP on a LOOPBACK address only (127.0.0.1, ::1, localhost): nothing is started by the engine, no
    command runs, nothing outside this computer is reached; at most MAX_SERVERS, names [a-z0-9_-];
  - every call asks (`permission: ask`): the request's allow rules ("mcp__calc__add") or the script's permission
    callback answer it like any other dialog, otherwise the owner in the interface;
  - the tools are offered and run only in the chat that registered them (with_chat_tools, call_refusal) and leave
    the bridge when its turn ends (release); a name already used by another connector or another running chat is
    refused (never a silent replacement).
Tool names are the bridge's: mcp__<server>__<tool>.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import threading
import urllib.parse
from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import McpAccess, McpTools

logger = logging.getLogger(__name__)

MAX_SERVERS = 8
MAX_HEADERS = 8
MAX_HEADER_CHARS = 4096
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")
LOOPBACK_NAMES = {"localhost"}
SOURCE = "chat_request"

_active: dict[str, dict[str, dict]] = {}          # conversation id -> {connector name: bridge configuration}
_lock = threading.Lock()


# --------------------------------------------------------------------------- #
# Validation of the request field
# --------------------------------------------------------------------------- #

def _loopback(host: str) -> bool:
    if host.lower() in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def validated(raw: Any) -> dict[str, dict]:
    """{name: {"url", "headers"}} of the request (ValueError naming every problem); {} for None / {}."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("mcp_servers must be an object {name: {url, headers}}")
    if len(raw) > MAX_SERVERS:
        raise ValueError(f"at most {MAX_SERVERS} MCP servers per request")
    servers, problems = {}, []
    for name, config in raw.items():
        if not isinstance(name, str) or not NAME.match(name):
            problems.append(f"{name!r}: a name is 1-24 characters a-z 0-9 _ -")
            continue
        if not isinstance(config, dict):
            problems.append(f"{name}: an object with url (and headers) is expected")
            continue
        url = str(config.get("url") or "")
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https") or not _loopback(parsed.hostname or ""):
            problems.append(f"{name}: only an http(s) address on this computer (127.0.0.1, ::1, localhost)")
            continue
        headers = config.get("headers") or {}
        if not isinstance(headers, dict) or len(headers) > MAX_HEADERS or any(
                not isinstance(key, str) or not isinstance(value, str) or len(key) + len(value) > MAX_HEADER_CHARS
                for key, value in headers.items()):
            problems.append(f"{name}: headers must be at most {MAX_HEADERS} short text values")
            continue
        servers[name] = {"url": url, "headers": dict(headers)}
    if problems:
        raise ValueError("; ".join(problems))
    return servers


# --------------------------------------------------------------------------- #
# The active chat connectors (joined to the bridge's configuration)
# --------------------------------------------------------------------------- #

def active_configs() -> dict[str, dict]:
    """Every running chat's connectors, as bridge configurations (mcp_project.connector_configs adds them)."""
    with _lock:
        return {name: dict(config) for servers in _active.values() for name, config in servers.items()}


def _bridge_config(conversation_id: str, server: dict) -> dict:
    return {"url": server["url"], "headers": server["headers"], "transport": "streamable-http",
            "permission": "ask", "chat_id": conversation_id, "source": SOURCE}


async def register(services: McpTools, conversation_id: str, servers: dict[str, dict]) -> str:
    """Joins the request's servers to the bridge for this chat; "" or the problem (the turn goes on without them)."""
    if not servers:
        return ""
    bridge = getattr(services, "mcp", None)
    if bridge is None or not hasattr(bridge, "sync"):
        return msg("the MCP bridge is not running")
    from engine.integrations.mcp_project import connector_configs

    others = {name for name, config in connector_configs(services).items()
              if (config or {}).get("chat_id") != conversation_id}
    taken = sorted(name for name in servers if name in others)
    if taken:
        return msg("the names {names} are already used by other MCP connectors", names=", ".join(taken))
    with _lock:
        _active[conversation_id] = {name: _bridge_config(conversation_id, server) for name, server in servers.items()}
    try:
        await bridge.sync(connector_configs(services), services.tools, services.permissions)
    except Exception as exc:                           # the chat goes on without the script's tools
        logger.warning("Chat MCP servers of %s not connected: %s", conversation_id, exc)
        return str(exc)[:300]
    down = [c.name for c in bridge.connections
            if (getattr(c, "config", None) or {}).get("chat_id") == conversation_id and not c.tools]
    return msg("no tools from {names}", names=", ".join(sorted(down))) if down else ""


async def release(services: McpTools, conversation_id: str) -> None:
    """The turn ended: this chat's connectors leave the bridge (the others keep running)."""
    with _lock:
        if _active.pop(conversation_id, None) is None:
            return
    bridge = getattr(services, "mcp", None)
    if bridge is None or not hasattr(bridge, "sync"):
        return
    from engine.integrations.mcp_project import connector_configs
    try:
        await bridge.sync(connector_configs(services), services.tools, services.permissions)
    except Exception as exc:
        logger.warning("Chat MCP servers of %s not removed: %s", conversation_id, exc)


# --------------------------------------------------------------------------- #
# Scope: offered and run only in the chat that registered them
# --------------------------------------------------------------------------- #

def _chat_of(tool: Any) -> str | None:
    return (getattr(getattr(tool, "_connection", None), "config", None) or {}).get("chat_id")


def with_chat_tools(services: McpAccess, tools: list, conversation_id: str | None, add: bool = True) -> list:
    """`tools` without another chat's connector tools, plus (with `add`) every tool of this chat's connectors."""
    kept = [tool for tool in tools if _chat_of(tool) in (None, conversation_id)]
    if not add:
        return kept
    names = {getattr(tool, "name", None) for tool in kept}
    bridge = getattr(services, "mcp", None)
    for connection in getattr(bridge, "connections", None) or []:
        if conversation_id and (getattr(connection, "config", None) or {}).get("chat_id") == conversation_id:
            kept.extend(tool for tool in connection.tools if tool.name not in names)
    return kept


def call_refusal(config: dict | None, conversation_id: str | None) -> str:
    """Why a call of this connector's tool is refused in this chat ("" = allowed)."""
    owner = (config or {}).get("chat_id")
    if not owner or owner == conversation_id:
        return ""
    return msg("This MCP server was registered by another chat's request: its tools work only in that chat.")
