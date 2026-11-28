"""
MCP servers of the owner's Claude Code (~/.claude.json, user scope) and Cursor (~/.cursor/mcp.json) as CarlEgid
connectors: added to the interface's connector store (data/mcp_servers.json, 0600) DISABLED, with their values
as written; `${VAR}` stays in the store and is expanded from the engine's environment only for an entry the owner
enabled (expanded_imports, called by mcp_project.connector_configs every time the bridge starts or reloads).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.integrations.mcp_project_file import describe_server, expand_config, read_server_file

IMPORTED_FROM = "imported_from"
EXPAND_ENV = "expand_env"
CLAUDE_FILE_MAX_BYTES = 16 * 1024 * 1024        # ~/.claude.json also keeps Claude Code's history of projects
NAME_CHARS = re.compile(r"[^a-z0-9_-]+")


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def source_files(home: Path) -> list[tuple[str, Path, int | None]]:
    """(label, path, size cap) of the files read, in order (the first one wins a name both files use)."""
    return [("~/.claude.json", home / ".claude.json", CLAUDE_FILE_MAX_BYTES),
            ("~/.cursor/mcp.json", home / ".cursor" / "mcp.json", None)]


def connector_name(name: str) -> str:
    """A valid connector name (mcp_catalog NAME_PATTERN): lowercase letters, digits, '-' and '_', at most 31."""
    clean = NAME_CHARS.sub("-", str(name).lower()).strip("-_")
    return (clean or "server")[:31]


def proposed_servers(home: Path, existing: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """
    Rows {name, connector, source, summary, config, exists} of every server of the two files (a connector of that
    name already configured: exists, never replaced) and the problems of the files.
    """
    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    taken: set[str] = set()
    for label, path, cap in source_files(home):
        found = read_server_file(path, cap) if cap else read_server_file(path)
        problems += [f"{label}: {problem}" for problem in found.problems]
        for name, config in found.servers.items():
            connector = connector_name(name)
            if connector in taken:
                problems.append(msg("{file}: {name} is already listed by another file, not added twice",
                                    file=label, name=name))
                continue
            taken.add(connector)
            rows.append({"name": name, "connector": connector, "source": label,
                         "summary": describe_server(connector, config), "config": config,
                         "exists": connector in existing})
    return rows, problems


# --------------------------------------------------------------------------- #
# Writing and running
# --------------------------------------------------------------------------- #

def stored_config(row: dict[str, Any]) -> dict[str, Any]:
    """The store entry of one proposed server: disabled, every call asked, ${VAR} kept for later."""
    return {**row["config"], "enabled": False, "permission": "ask", IMPORTED_FROM: row["source"], EXPAND_ENV: True}


def add_disabled(store: Any, rows: list[dict[str, Any]]) -> list[str]:
    """Adds the new rows to the connector store, disabled; returns the connector names added."""
    current = store.load()
    added = []
    for row in rows:
        if row["exists"] or row["connector"] in current:
            continue
        store.add(row["connector"], stored_config(row))
        added.append(row["connector"])
    return added


def waiting(config: Any) -> bool:
    """An imported connector still disabled (the owner may enable it)."""
    return isinstance(config, dict) and bool(config.get(IMPORTED_FROM)) and not config.get("enabled", True)


def enable_imported(store: Any, name: str) -> bool:
    """The owner enables one imported connector (False when there is no such disabled imported entry)."""
    config = store.load().get(name)
    if not waiting(config):
        return False
    store.add(name, {**config, "enabled": True})
    return True


def expanded_imports(configs: dict[str, Any], environ: dict[str, str] | None = None) -> dict[str, Any]:
    """The bridge's configurations with ${VAR} expanded in the ENABLED imported entries only."""
    return {name: expand_config(config, environ)
            if isinstance(config, dict) and config.get(EXPAND_ENV) and config.get("enabled", True) else config
            for name, config in configs.items()}
