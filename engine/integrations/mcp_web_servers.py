"""
The web agents of the Agents-W chip (the owner, 2026-11-26: "come il bottone agenti dentro la chat"): every MCP
server of the Internet CarlEgid is configured to use, with how it is reached and its live state.

  listing(settings, connectors, now)  {enabled, now, agents: [{id, name, role, reach, state, doing, last_at, ...}]}
      role     search (Parallel Search for web_search) | registry (the official MCP registry) | connector (a remote
               connector: added from Settings > Connectors > From the Internet, from the registry, or by hand)
      reach    the host and the transport, never the full address (a query string may carry a key)
      state    off | idle | in_use; doing = its tools running now; last_at = when its last use ended
               (engine/core/platform/net_activity.py mcp_sources: the uses are labelled "<server>: <tool>")
A remote connector is listed whatever the MCP-W switch says: the switch governs Parallel Search and the registry, a
connector its own "enabled". Nothing here opens a connection: a dict lookup per server.
"""

from __future__ import annotations

import time
from typing import Any, Iterable
from urllib.parse import urlsplit

from engine.core.platform import net_activity
from engine.integrations import mcp_web

PARALLEL = "Parallel Search"          # the labels their uses carry (parallel_search.py, mcp_registry.py)
REGISTRY = "MCP registry"


def _host(url: str) -> str:
    return (urlsplit(str(url or "")).hostname or "").lower()


def _row(id_: str, name: str, role: str, reach: str, on: bool, uses: dict[str, dict], **extra: Any) -> dict[str, Any]:
    use = uses.get(name) or {}
    state = "off" if not on else ("in_use" if use.get("active") else "idle")
    return {"id": id_, "name": name, "role": role, "reach": reach, "state": state,
            "doing": list(use.get("what") or []) if on else [], "last_at": use.get("last_at"), **extra}


def listing(settings: Any, connectors: Iterable[dict[str, Any]] = (), now: float | None = None) -> dict[str, Any]:
    """
    connectors: {name, config, status, tools} of every configured MCP connector (running or added disabled); the ones
    on another computer are listed.
    """
    from engine.integrations.mcp_http import transport_of
    from engine.integrations.mcp_remote_tool import remote_server_address

    now = time.time() if now is None else now
    enabled = mcp_web.enabled(settings)
    section = mcp_web.options(settings)
    uses = net_activity.mcp_sources(now)
    parallel_url = str(section.get("parallel_url") or "")
    search = str(section.get("search") or "auto").lower() in ("auto", "parallel")
    agents = [
        _row("search", PARALLEL, "search", f"{_host(parallel_url)} · streamable-http", enabled and search
             and bool(parallel_url), uses),
        _row("registry", REGISTRY, "registry", f"{_host(section.get('registry_url'))} · https", enabled, uses),
    ]
    for connector in sorted(connectors, key=lambda item: str(item.get("name") or "")):
        config = connector.get("config") or {}
        if not remote_server_address(config):
            continue
        name = str(connector.get("name") or "")
        status = str(connector.get("status") or "")
        on = config.get("enabled", True) is not False and status != "disabled"
        agents.append(_row(f"connector:{name}", name, "connector", f"{_host(config.get('url'))} · {transport_of(config)}",
                           on, uses, status=status, tools=int(connector.get("tools") or 0),
                           source=str(config.get("source") or "")))
    return {"enabled": enabled, "now": now, "agents": agents}


__all__ = ["PARALLEL", "REGISTRY", "listing"]
