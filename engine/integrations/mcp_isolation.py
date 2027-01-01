"""
Local MCP connectors in the sandbox by default (security review 2026-12-18, SR26-28).

A local (stdio) connector the owner adds by hand (a catalog entry, his own command, a package's connector enabled) is
enrolled when it is added: when bubblewrap isolates on this computer and integrations.mcp_bridge.sandbox_new_connectors
is on (the default) it gets `sandbox: true` (mcp_sandbox.py) and sees only what it was given:

  - its own folder, writable: <data_dir>/mcp_sandbox/<name> (its cwd), unless it already has one;
  - writable (`sandbox_write`): the folders and files chosen for it, i.e. a catalog entry's path fields (the folder
    of the file server, the repository of git, the folder of a database or memory file: SQLite writes its journal
    beside it)
    and the `roots` of the owner's own connector;
  - read-only (`sandbox_read`): the other paths named in its arguments, the folders of its program and script when
    they are in HOME (the system, the toolchains and the package caches are the task profile's, mounts.py) and what
    its catalog entry lists (git: ~/.gitconfig, the name a commit is made with);
  - the network on, an empty HOME and /tmp, the engine's secrets unset except its own variables (mcp_sandbox.py).

Otherwise (bubblewrap missing or refused, setting off) it gets `sandbox: false`, as before. A connector added before
this version has no `sandbox` key and is NOT changed: Settings lists it "not sandboxed", like one switched off. Each
connector added from the interface has its own switch (POST /api/mcp/servers/{name}/sandbox): off = the earlier way,
the rollback; on = enrolled now. A sandboxed connector that fails says it runs in the sandbox and how to switch it off.
Catalog entries that need the user's display or browser (sandbox: False in the entry) start outside, as before.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any

SANDBOXED, NOT_SANDBOXED, REMOTE = "sandboxed", "not_sandboxed", "remote"
FOLDER = "mcp_sandbox"
_FIELD = re.compile(r"^\{(\w+)\}$")


def isolation_works() -> bool:
    """bubblewrap installed and able to isolate here (probed once; may run a subprocess: call it off the loop)."""
    from engine.sandbox.core import detection
    return detection.bwrap_works()


def _real(raw: str) -> Path | None:
    text = str(raw or "").strip()
    if not text or "://" in text:
        return None
    path = Path(os.path.expanduser(text))
    return Path(os.path.realpath(path)) if path.is_absolute() else None


def _writable(path: Path) -> Path | None:
    """A chosen folder as it is; a file (or one still to create) by its folder, so its journal and temporaries fit."""
    if path.is_dir():
        return path
    return path.parent if path.parent.is_dir() and path.parent != Path(path.anchor) else None


def _field(template: Any) -> str:
    """The field a catalog template is made of entirely ("{folder}" -> "folder"), "" otherwise."""
    found = _FIELD.match(str(template))
    return found.group(1) if found else ""


def _unique(paths: list[Path]) -> list[str]:
    return list(dict.fromkeys(str(path) for path in paths))


def permitted(config: dict) -> tuple[list[str], list[str]]:
    """(writable, read-only) paths of a stdio connector, from its configuration alone (module docstring)."""
    from engine.integrations.mcp_catalog import catalog_entry
    from engine.integrations.mcp_provenance import _search_path, components
    from engine.sandbox.core.mounts import _bin_folder_binds

    args = [str(arg) for arg in config.get("args") or []]
    entry = catalog_entry(str(config.get("template") or "")) or {}
    keys = {field["key"] for field in entry.get("fields") or [] if field.get("kind") == "path"}
    chosen = {index for index, template in enumerate(entry.get("args") or []) if _field(template) in keys}
    env = config.get("env") or {}
    named = [args[index] for index in sorted(chosen) if index < len(args)]
    named += [str(env.get(key, "")) for key, template in (entry.get("env") or {}).items()
              if _field(template) in keys]                                       # the memory server's file
    write: list[Path] = []
    for raw in named:
        path = _real(raw)
        folder = _writable(path) if path else None
        if folder:
            write.append(folder)
    for root in config.get("roots") or []:
        path = _real(root)
        if path and path.is_dir():
            write.append(path)
    read: list[Path] = []
    for index, arg in enumerate(args):
        path = _real(arg)
        if index not in chosen and path and path.exists():
            read.append(path)
    read += [path for path in (_real(raw) for raw in entry.get("sandbox_read") or []) if path and path.exists()]
    home = Path(os.path.realpath(Path.home()))
    command = shutil.which(str(config.get("command") or ""), path=_search_path(config)) or ""
    programs = [Path(found).parent for _, found in components(config)]
    if command:                                      # a venv's python: the venv itself (pyvenv.cfg), as mounts.py
        programs.append(Path(os.path.abspath(command)).parent)
    for folder in programs:
        if folder != home and folder.is_relative_to(home):
            read += _bin_folder_binds(folder, home) if folder.name == "bin" else [folder]   # a script's neighbours
    write_list = _unique(write)
    return write_list, [path for path in _unique(read) if path not in write_list]


def enroll(name: str, config: dict, data_dir: Path | str, *, enabled: bool = True, works: bool | None = None) -> dict:
    """
    The configuration of a NEW connector added by hand: in the sandbox when it can be (module docstring). A remote
    connector, or one that already says `sandbox`, is returned unchanged. works: isolation_works() when already known.
    """
    if config.get("url") or not config.get("command") or "sandbox" in config:
        return config
    from engine.integrations.mcp_catalog import catalog_entry
    entry = catalog_entry(str(config.get("template") or "")) or {}
    if not enabled or entry.get("sandbox") is False or not (isolation_works() if works is None else works):
        return {**config, "sandbox": False}
    return switched(name, config, True, data_dir)


def switched(name: str, config: dict, on: bool, data_dir: Path | str) -> dict:
    """The connector's own switch: on = enrolled now (its folder created), off = run as before, outside."""
    if not on:
        return {**config, "sandbox": False}
    result = {**config, "sandbox": True}
    if not str(config.get("cwd") or "").strip():
        folder = Path(data_dir) / FOLDER / name
        folder.mkdir(parents=True, exist_ok=True)
        result["cwd"] = str(folder)
    write, read = permitted(result)
    result["sandbox_write"], result["sandbox_read"] = write, read
    return result


async def enroll_new(name: str, config: dict, settings: Any) -> dict:
    """enroll() for the routes that add a connector: the setting read, bubblewrap probed off the event loop."""
    if config.get("url") or not config.get("command") or "sandbox" in config:
        return config
    import asyncio

    from engine.core.settings.loading import integration_options
    enabled = bool(integration_options(settings, "mcp_bridge").get("sandbox_new_connectors", True))
    works = await asyncio.to_thread(isolation_works) if enabled else False
    return enroll(name, config, settings.paths.data_dir, enabled=enabled, works=works)


async def switch_checked(name: str, config: dict, on: bool, data_dir: Path | str) -> dict:
    """The switch of POST /api/mcp/servers/{name}/sandbox; ValueError for a remote connector or no isolation here."""
    from engine.core.i18n import msg
    if config.get("url") or not config.get("command"):
        raise ValueError(msg("Only a connector that runs a program on this computer has a sandbox"))
    if on:
        import asyncio
        if not await asyncio.to_thread(isolation_works):
            raise ValueError(msg("bubblewrap cannot isolate on this computer: Settings > Sandbox says why"))
    return switched(name, config, on, data_dir)


def isolation_of(config: dict | None) -> str:
    config = config or {}
    if config.get("url"):
        return REMOTE
    return SANDBOXED if config.get("sandbox") else NOT_SANDBOXED


def failure_note(name: str, config: dict | None, status: str) -> str:
    """Why a sandboxed connector may fail and how to switch the sandbox off ("" when it is not the case)."""
    if status != "error" or isolation_of(config) != SANDBOXED:
        return ""
    from engine.core.i18n import msg
    return msg("{name} runs in CarlEgid's sandbox: it sees only its own folder and the folders chosen for it. If it "
               "needs more, switch its sandbox off in Settings > Connectors (it then runs as before, outside).", name=name)


def entry_fields(server: dict, config: dict | None, connection: Any) -> dict[str, Any]:
    """The fields Settings shows for a connector: isolation, the failure note, the program's provenance."""
    from engine.integrations.mcp_provenance import summary
    return {"isolation": isolation_of(config), "sandbox_note": failure_note(server["name"], config, server.get("status", "")),
            "provenance": summary(connection, config)}


__all__ = ["NOT_SANDBOXED", "REMOTE", "SANDBOXED", "enroll", "enroll_new", "entry_fields", "failure_note", "isolation_of",
           "isolation_works", "permitted", "switch_checked", "switched"]
