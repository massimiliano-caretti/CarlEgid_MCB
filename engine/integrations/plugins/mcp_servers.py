"""
The MCP servers of a plugin (.mcp.json, or the manifest's "mcpServers"), as connectors of the MCP bridge.

Claude Code's shapes: {"command", "args", "env", "cwd"} (stdio) or {"type": "http" | "sse", "url", "headers"}.
describe() is what the preview shows: the command line or the address, and only the NAMES of the variables and
headers (never their values). plugin_server_configs() gives the bridge the servers of the enabled plugins whose MCP
group the owner approved for their exact files: named <plugin>-<server>, started on demand in the plugin's folder,
every call asked (permission "ask"); ${CLAUDE_PLUGIN_ROOT} is the plugin's folder and ${VAR} / ${VAR:-default} are
read from the engine's environment only for these approved servers. An address the URL guard refuses is left out.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any

from engine.security.guards.url_guard import static_problem
from engine.storage.plugins.manifest import PluginError, mcp_block, with_root
from engine.storage.plugins.registry import ActivePlugin, active_plugins

logger = logging.getLogger(__name__)

VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
MAX_SERVERS = 20


# --------------------------------------------------------------------------- #
# What the preview shows
# --------------------------------------------------------------------------- #

def transport(raw: dict[str, Any]) -> str:
    kind = str(raw.get("type") or ("http" if raw.get("url") else "stdio")).lower()
    return kind if kind in ("stdio", "http", "sse") else "unknown"


def describe(name: str, raw: dict[str, Any]) -> dict[str, Any]:
    """One server as the owner reads it before approving: what runs or is reached, the variable names."""
    args = [str(arg) for arg in raw.get("args") or []] if isinstance(raw.get("args"), list) else []
    return {"name": name, "transport": transport(raw), "command": str(raw.get("command") or ""), "args": args,
            "url": str(raw.get("url") or ""), "env": sorted(str(k) for k in (raw.get("env") or {}) if isinstance(k, str)),
            "headers": sorted(str(k) for k in (raw.get("headers") or {}) if isinstance(k, str))}


# --------------------------------------------------------------------------- #
# The bridge's connectors
# --------------------------------------------------------------------------- #

def _expand(value: Any, root: Path) -> str:
    def variable(match: re.Match) -> str:
        return os.environ.get(match.group(1), match.group(2) or "")
    return VARIABLE.sub(variable, with_root(str(value), root))


def connector_name(plugin: str, server: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", f"{plugin}-{server}".lower()).strip("-_")[:40]


def server_config(plugin: ActivePlugin, name: str, raw: dict[str, Any]) -> dict[str, Any] | None:
    """The bridge configuration of one approved server (None when it cannot be used)."""
    root = plugin.root
    common = {"permission": "ask", "enabled": True, "start": "on_demand", "plugin": plugin.name}
    kind = transport(raw)
    if kind in ("http", "sse"):
        url = _expand(raw.get("url") or "", root)
        problem = static_problem(url)
        if problem:
            logger.info("MCP server %s of the plugin %s left out: %s", name, plugin.name, problem)
            return None
        headers = {str(k): _expand(v, root) for k, v in (raw.get("headers") or {}).items()}
        return {**common, "url": url, **({"headers": headers} if headers else {}),
                **({"transport": "sse"} if kind == "sse" else {})}
    if kind != "stdio" or not str(raw.get("command") or "").strip():
        return None
    args = raw.get("args") if isinstance(raw.get("args"), list) else []
    env = {str(k): _expand(v, root) for k, v in (raw.get("env") or {}).items()} if isinstance(raw.get("env"), dict) else {}
    cwd = _expand(raw.get("cwd"), root) if raw.get("cwd") else str(root)
    return {**common, "command": _expand(raw["command"], root), "args": [_expand(arg, root) for arg in args],
            **({"env": env} if env else {}), "cwd": cwd}


def plugin_server_configs(settings: Any = None) -> dict[str, dict[str, Any]]:
    """{connector name: configuration} of the approved servers of the enabled plugins ({} on any problem)."""
    servers: dict[str, dict[str, Any]] = {}
    try:
        plugins = active_plugins(settings)
    except Exception as exc:                  # the plugins are a help: never stop the connectors
        logger.warning("Plugins not read: %s", exc)
        return {}
    for plugin in plugins:
        if not plugin.mcp:
            continue
        try:
            block = mcp_block(plugin.root, plugin.manifest)
        except PluginError as exc:
            logger.info("MCP servers of the plugin %s not read: %s", plugin.name, exc)
            continue
        for name, raw in list(block.items())[:MAX_SERVERS]:
            config = server_config(plugin, name, raw)
            if config is not None:
                servers[connector_name(plugin.name, name)] = config
    return servers
