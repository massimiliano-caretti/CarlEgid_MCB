"""
Pinned MCP programs (security review 2026-12-18, SR26-29): a local (stdio) connector's program is pinned like its tool
definitions (mcp_pinning.py), so a binary swapped under the same name is caught.

What is pinned, per connector: each component's absolute path (symbolic links resolved) and the SHA-256 of the file.

  - program      the command as it resolves on the connector's PATH (npx -> /usr/share/nodejs/npm/bin/npx-cli.js);
  - interpreter  when the program is a script (#! line): the interpreter it names (#!/usr/bin/env node -> node on the
                 PATH; an MCP-W PyPI install's console script -> its venv's python, resolved);
  - entry        when the program is an interpreter (python, node, bun, deno...): the script file it is given (the
                 first argument that is not an option and is a file; MCP-W npm installs: the package's bin file).
                 `python -m module` and the packages npx / uvx fetch into their caches are NOT pinned: what runs there
                 is chosen by the module path and the cache, not by one file (the catalog fixes their versions).

  - first seen, or the owner changed the connector's command / arguments: pinned as it is (trust on first use);
  - the same identity later: nothing changes, nothing is asked;
  - another path or hash: the program CHANGED. Every tool of the connector asks once more, through the dialog of a
    changed tool definition (mcp_pinning.mark), with the old and new hash; the owner's OK pins the new identity for
    the whole connector. A new identity the owner explicitly approved in that dialog for another connector (node
    updated once, used by five connectors) is accepted without asking again; a first-use pin never counts as an
    approval for any other connector (a program swapped, then a new connector added, still asks for the older ones).
  - a remote (url) connector: "not verifiable", never a false OK.

Hashing never slows a reconnect: a file is hashed only when its (device, inode, size, mtime, ctime) changed since
the last hash (kept in memory and in the pin), and then in a worker thread, never on the event loop. Pins live in
<data_dir>/mcp_pins.json under "@executables" (a key no connector name can take); removing a connector forgets them.
Off: integrations.mcp_bridge.pin_programs false (or pin_tools false: the asking goes through the tool pins).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SECTION = "@executables"
VERIFIED, NEW, CHANGED, REMOTE, UNKNOWN = "verified", "new", "changed", "not_verifiable", "unknown"
PROGRAM, INTERPRETER, ENTRY = "program", "interpreter", "entry"
INTERPRETERS = re.compile(r"^(python[0-9.]*|pypy[0-9.]*|node|nodejs|bun|deno|ruby|perl|php)$")
_CHUNK = 1 << 20
_HASHES: dict[str, tuple[tuple, str]] = {}          # path -> (stat key, sha256): this process's hashes


def _stat_key(path: str) -> tuple:
    status = os.stat(path)
    return (status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns, status.st_ctime_ns)


def sha256_of(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def _search_path(config: dict) -> str:
    """The PATH the server is started with (its own env first, then the engine's, as server_environment)."""
    return str((config.get("env") or {}).get("PATH") or os.environ.get("PATH") or os.defpath)


def _resolve(command: str, search: str, cwd: str = "") -> str:
    if not command:
        return ""
    if os.sep in command:
        path = Path(command).expanduser()
        if not path.is_absolute() and cwd:
            path = Path(cwd).expanduser() / path
        return os.path.realpath(path) if path.is_file() else ""
    found = shutil.which(command, path=search)
    return os.path.realpath(found) if found else ""


def _shebang(path: str) -> list[str]:
    try:
        with open(path, "rb") as handle:
            head = handle.read(256)
    except OSError:
        return []
    if not head.startswith(b"#!"):
        return []
    return head[2:].split(b"\n", 1)[0].decode("utf-8", "replace").split()


def components(config: dict) -> list[tuple[str, str]]:
    """[(role, absolute path)] of a stdio connector (module docstring); [] for a remote one or a missing program."""
    if config.get("url") or not config.get("command"):
        return []
    search, cwd = _search_path(config), str(config.get("cwd") or "")
    program = _resolve(str(config["command"]), search, cwd)
    if not program:
        return []
    found = [(PROGRAM, program)]
    runner = program
    line = _shebang(program)
    if line:
        words = line[1:] if Path(line[0]).name == "env" else line
        words = [word for word in words if not word.startswith("-")]      # env -S, python -u
        interpreter = _resolve(words[0], search) if words else ""
        if interpreter and interpreter != program:
            found.append((INTERPRETER, interpreter))
            runner = interpreter
    if INTERPRETERS.match(Path(program).name) or (runner == program and INTERPRETERS.match(Path(str(config["command"])).name)):
        args = [str(arg) for arg in config.get("args") or []]
        if args and args[0] not in ("-m", "-c", "-e", "--eval", "-p"):
            script = next((arg for arg in args if not arg.startswith("-")), "")
            path = Path(script).expanduser()
            if script and not path.is_absolute() and cwd:
                path = Path(cwd).expanduser() / path
            if script and path.is_file():
                found.append((ENTRY, os.path.realpath(path)))
    return found


def config_signature(config: dict) -> str:
    """What the owner chose: a different command, arguments or folder pin the new program without asking."""
    chosen = {"command": config.get("command"), "args": [str(a) for a in config.get("args") or []],
              "cwd": config.get("cwd") or "", "path": (config.get("env") or {}).get("PATH", "")}
    return hashlib.sha256(json.dumps(chosen, sort_keys=True).encode()).hexdigest()


def _known(path: str, key: tuple, pinned: list[dict]) -> str:
    """The hash of a file whose stat key did not change (this process's or the pin's), "" when it must be hashed."""
    cached = _HASHES.get(path)
    if cached and cached[0] == key:
        return cached[1]
    for item in pinned:
        if item.get("path") == path and tuple(item.get("stat") or ()) == key and item.get("sha256"):
            _HASHES[path] = (key, item["sha256"])
            return item["sha256"]
    return ""


def _hash_all(paths: list[tuple[str, tuple]]) -> dict[str, str]:
    result = {}
    for path, key in paths:
        result[path] = sha256_of(path)
        _HASHES[path] = (key, result[path])
    return result


async def identity(config: dict, pinned: list[dict] | None = None) -> list[dict]:
    """[{role, path, sha256, stat}] of a stdio connector; the files not known by their stat are hashed off the loop."""
    found = components(config)
    keys = {path: _stat_key(path) for _, path in found}
    hashes = {path: _known(path, key, pinned or []) for path, key in keys.items()}
    missing = [(path, keys[path]) for path, value in hashes.items() if not value]
    if missing:
        hashes.update(await asyncio.to_thread(_hash_all, missing))
    return [{"role": role, "path": path, "sha256": hashes[path], "stat": list(keys[path])} for role, path in found]


# --------------------------------------------------------------------------- #
# The pins ("@executables" of mcp_pins.json)
# --------------------------------------------------------------------------- #

def _records(pins: dict) -> dict[str, dict]:
    section = pins.get(SECTION)
    return section if isinstance(section, dict) else {}


def save(server: str, record: dict) -> None:
    from engine.integrations import mcp_pinning
    store = mcp_pinning.store()
    with mcp_pinning._LOCK:
        pins = store.load()
        pins.setdefault(SECTION, {})
        if not isinstance(pins[SECTION], dict):
            pins[SECTION] = {}
        pins[SECTION][server] = record
        store._save(pins)


def _approved(record: Any) -> list[list[str]]:
    """The [path, sha256] identities the owner explicitly allowed for a connector (never a first-use pin)."""
    found = (record or {}).get("approved") if isinstance(record, dict) else None
    return [list(item) for item in found or [] if isinstance(item, (list, tuple)) and len(item) == 2]


def _approved_elsewhere(server: str, records: dict[str, dict]) -> set[tuple[str, str]]:
    return {(path, sha) for name, record in records.items() if name != server for path, sha in _approved(record)}


def compare(server: str, signature: str, current: list[dict], records: dict[str, dict]) -> tuple[str, list[dict], bool]:
    """(state, changed components [{role, path, was, old, new}], save now) against the pinned record."""
    record = records.get(server)
    if not isinstance(record, dict) or record.get("config") != signature:
        return NEW, [], True
    before = {item.get("role"): item for item in record.get("components") or []}
    now = {item["role"]: item for item in current}
    changed = []
    for role in sorted(set(before) | set(now)):
        old, new = before.get(role) or {}, now.get(role) or {}
        if old.get("path") != new.get("path") or old.get("sha256") != new.get("sha256"):
            changed.append({"role": role, "path": new.get("path", ""), "was": old.get("path", ""),
                            "old": str(old.get("sha256", ""))[:12], "new": str(new.get("sha256", ""))[:12]})
    if not changed:
        stale = any(tuple(before[role].get("stat") or ()) != tuple(now[role]["stat"]) for role in now)
        return VERIFIED, [], stale                       # touched but the same bytes: the new stat saves a rehash
    known = _approved_elsewhere(server, records)
    if all((now[item["role"]]["path"], now[item["role"]]["sha256"]) in known for item in changed if item["role"] in now):
        return VERIFIED, [], True                        # an update the owner already approved for another connector
    return CHANGED, changed, False


async def verify(connection) -> None:
    """Sets connection.provenance ({state, components, changed}); a failure leaves it unknown, never stops the start."""
    config = connection.config or {}
    options = getattr(connection, "options", None) or {}
    if not options.get("pin_programs", True):
        connection.provenance = None
        return
    if config.get("url"):
        connection.provenance = {"state": REMOTE, "components": [], "changed": []}
        return
    try:
        from engine.integrations import mcp_pinning
        records = _records(mcp_pinning.store().load())
        pinned = list((records.get(connection.name) or {}).get("components") or [])
        current = await identity(config, pinned)
        if not current:
            connection.provenance = {"state": UNKNOWN, "components": [], "changed": []}
            return
        state, changed, store_now = compare(connection.name, config_signature(config), current, records)
        record = {"config": config_signature(config), "components": current,
                  "approved": _approved(records.get(connection.name))}    # the owner's own OKs stay his
        if store_now:
            save(connection.name, record)
        if state == CHANGED:
            logger.warning("MCP server %s: its program changed since it was approved: %s", connection.name,
                           ", ".join(f"{item['role']} {item['path']}" for item in changed))
        connection.provenance = {"state": state, "components": current, "changed": changed,
                                 "pending": record if state == CHANGED else None}
    except Exception as exc:  # noqa: BLE001 - a program that cannot be read is not pinned, the connector still starts
        logger.warning("MCP server %s: program not pinned: %s", getattr(connection, "name", "?"), exc)
        connection.provenance = {"state": UNKNOWN, "components": [], "changed": []}


def caution(connection) -> str:
    """The dialog's warning when the connector's program changed ("" otherwise)."""
    provenance = getattr(connection, "provenance", None) or {}
    if provenance.get("state") != CHANGED:
        return ""
    from engine.core.i18n import msg
    details = "; ".join(f"{item['role']} {item['path']} ({item['old'] or '-'} -> {item['new'] or '-'})"
                        for item in provenance.get("changed") or [])
    return msg("The program of the MCP server {server} changed since you approved it: {details}. Allow only if you "
               "expected this update.", server=connection.name, details=details)


def approve(connection) -> None:
    """The owner allowed a call after the change: the new identity becomes the pinned one for the whole connector."""
    provenance = getattr(connection, "provenance", None) or {}
    if provenance.get("state") != CHANGED or not provenance.get("pending"):
        return
    record = provenance["pending"]
    identities = [[item["path"], item["sha256"]] for item in record.get("components") or []]
    record["approved"] = [*[item for item in _approved(record) if item not in identities], *identities]
    save(connection.name, record)                    # explicitly approved: also accepted for the other connectors
    provenance.update(state=VERIFIED, changed=[], pending=None)
    for tool in getattr(connection, "tools", None) or []:
        tool.program_caution = ""
        tool.pin_warning = "\n\n".join((getattr(tool, "pin_cautions", None) or {}).values())
        if getattr(tool, "definition_state", "") != CHANGED:
            tool.pin_state = "pinned"


def summary(connection, config: dict | None) -> dict[str, Any]:
    """What Settings shows: {state, components [{role, path, sha256}], changed}."""
    if (config or {}).get("url"):
        return {"state": REMOTE, "components": [], "changed": []}
    provenance = getattr(connection, "provenance", None) if connection is not None else None
    if not provenance:
        return {"state": UNKNOWN, "components": [], "changed": []}
    return {"state": provenance.get("state", UNKNOWN), "changed": list(provenance.get("changed") or []),
            "components": [{key: item[key] for key in ("role", "path", "sha256")} for item in provenance.get("components") or []]}


__all__ = ["CHANGED", "NEW", "REMOTE", "UNKNOWN", "VERIFIED", "approve", "caution", "compare", "components",
           "config_signature", "identity", "save", "sha256_of", "summary", "verify"]
