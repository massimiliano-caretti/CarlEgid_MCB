"""
The complete end of a temporary chat (the CANC button, the delete route, the sweep): before the removal its run ids,
its registered files and its manifest are read; after it every path the manifest names is removed (only those exact
paths, wherever they are: manifest.py), and a verification searches every store and the data folder for the chat id
and its run ids. What is left is reported, never hidden.

    before(database, chat, root)        what the removal must reach: run ids, file paths, manifest entries
    after(data_dir, chat, found)        removes the registered files and the manifest's paths; returns those kept
    leftovers(database, data_dir, ...)  every place that still names the chat: ["row: person.messages", "file: ..."]

Refused, and so reported (the manifest keeps them for the next sweep): a path inside another temporary chat's folder,
a path that holds the data folder, the home folder or the root, a folder made by the turn that is not empty, a `tree`
whose name is not a token folder (manifest.TREE_NAME) or that is a link, a legacy path outside the data folder.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from engine.storage import space_routing
from engine.storage.temporary_chat import layout as layouts, manifest

SKIPPED_FOLDERS = frozenset({"backups", "models", "history"})     # copies made by hand, downloads: never searched
MAX_STORE_BYTES = 512 * 1024 * 1024


def _inside(path: str, folder: str) -> bool:
    return path.startswith(folder.rstrip(os.sep) + os.sep)


def before(database: Any, conversation_id: str, root: Path) -> dict:
    def in_space() -> tuple[list[str], list[str]]:
        runs = [row["id"] for row in database.query("SELECT id FROM task_runs WHERE conversation_id = ?",
                                                     (conversation_id,))] if _has(database, "task_runs") else []
        files = [row["path"] for row in database.query("SELECT path FROM files WHERE conversation_id = ?",
                                                        (conversation_id,)) if row["path"]] if _has(database, "files") else []
        return runs, files
    found = space_routing.gather(database, in_space)
    return {"runs": [run for runs, _ in found for run in runs], "files": [path for _, paths in found for path in paths],
            "entries": manifest.entries(root)}


def _has(database: Any, table: str) -> bool:
    return bool(database.query("SELECT 1 FROM pragma_table_list WHERE name = ?", (table,)))


def after(data_dir: Path | str, conversation_id: str, found: dict) -> list[str]:
    """
    Removes the chat's registered files (inside the data folder) and every path of its manifest (module docstring);
    returns the ones kept, which the caller reports. The manifest keeps only those, or goes when none is left.
    """
    data = os.path.realpath(data_dir)
    base = os.path.realpath(layouts.container(data_dir))
    own = os.path.join(base, conversation_id)
    kept: list[str] = []
    for raw in found.get("files", []):
        if os.path.lexists(raw) and not _remove(raw, manifest.LEGACY, data, base, own):
            kept.append(raw)
    left: list[tuple[str, str]] = []
    for kind, raw in reversed(found.get("entries", [])):
        if os.path.lexists(raw) and not _remove(raw, kind, data, base, own):
            kept.append(raw)
            left.append((kind, raw))
    if os.path.isdir(own):
        manifest.keep_only(own, list(reversed(left)))
    return kept


def _entry(raw: str) -> str:
    """Where the entry itself is: its folder resolved, the entry not followed (a link is removed as a link)."""
    return os.path.join(os.path.realpath(os.path.dirname(os.path.abspath(raw))), os.path.basename(raw))


def _refused(target: str, kind: str, data: str, base: str, own: str) -> bool:
    if _inside(target, base) and not _inside(target, own):
        return True                                  # another temporary chat's
    if kind == manifest.LEGACY and not _inside(target, data):
        return True                                  # an old manifest: never outside the data folder
    holders = {data, os.path.realpath(os.path.expanduser("~")), os.sep}
    return any(target == folder or _inside(folder, target) for folder in holders)


def _remove(raw: str, kind: str, data: str, base: str, own: str) -> bool:
    """True when the entry is gone; False when it is refused or the removal failed."""
    target = _entry(raw)
    if _refused(target, kind, data, base, own):
        return False
    try:
        if kind == manifest.TREE:
            if os.path.islink(target) or not os.path.isdir(target) or \
                    not manifest.TREE_NAME.match(os.path.basename(target)):
                return False
            shutil.rmtree(target)                    # rmtree never follows a link inside it
        elif os.path.isdir(target) and not os.path.islink(target):
            os.rmdir(target)                         # only an empty folder it made
        else:
            os.unlink(target)                        # a file or a link it made
    except OSError:
        return False
    return not os.path.lexists(target)


def retry(data_dir: Path | str, conversation_id: str) -> list[str]:
    """
    A chat folder whose chat is gone (an ended chat that could not remove every path then, or a crash): the paths of
    its manifest are tried again; those still kept (the folder then stays with its manifest only).
    """
    root = layouts.container(data_dir) / conversation_id
    return after(data_dir, conversation_id, {"entries": manifest.entries(root)}) if manifest.pending(root) else []


def leftovers(database: Any, data_dir: Path | str, conversation_id: str, run_ids: list[str]) -> list[str]:
    ids = [conversation_id, *run_ids]
    found = [f"row: {where}" for where in _rows(database, ids)]
    found += [f"file: {where}" for where in _files(Path(data_dir), ids)]
    found += [f"store: {where}" for where in _stores(database, Path(data_dir), ids)]
    return sorted(set(found))


def _searchable(conn, schema: str) -> list[tuple[str, list[str]]]:
    tables = []
    for name, sql in conn.execute(f'SELECT name, sql FROM "{schema}".sqlite_master WHERE type = \'table\'').fetchall():
        if name.startswith("sqlite_") or "VIRTUAL TABLE" in str(sql or "").upper() or "_fts_" in name:
            continue
        columns = [row[1] for row in conn.execute(f'PRAGMA "{schema}".table_info("{name}")').fetchall()
                   if not str(row[2]).upper().startswith(("INT", "REAL", "BLOB", "NUM"))]
        if columns:
            tables.append((name, columns))
    return tables


def _search(conn, ids: list[str], label: str = "") -> list[str]:
    hits = []
    for schema in [row[1] for row in conn.execute("PRAGMA database_list").fetchall() if row[1] != "temp"]:
        for table, columns in _searchable(conn, schema):        # one scan per table, every column and id at once
            test = " OR ".join(f'instr(CAST("{column}" AS TEXT), ?) > 0' for column in columns for _ in ids)
            values = tuple(value for _ in columns for value in ids)
            if conn.execute(f'SELECT 1 FROM "{schema}"."{table}" WHERE {test} LIMIT 1', values).fetchall():
                hits.append(f"{label}{schema}.{table}")
    return hits


def _rows(database: Any, ids: list[str]) -> list[str]:
    def in_space() -> list[str]:
        with database.transaction() as conn:
            return _search(conn, ids)
    return [hit for hits in space_routing.gather(database, in_space) for hit in hits]


def _files(data: Path, ids: list[str]) -> list[str]:
    names = set(ids) | {hashlib.sha256(ids[0].encode("utf-8")).hexdigest()[:24]}   # prompt_state's folder digest
    hits = []
    for folder, children, files in os.walk(data):
        if Path(folder) == data:
            children[:] = [name for name in children if name not in SKIPPED_FOLDERS]
        for name in (*children, *files):
            if any(value in name for value in names):
                hits.append(str((Path(folder) / name).relative_to(data)))
    return hits


def _stores(database: Any, data: Path, ids: list[str]) -> list[str]:
    """Every other SQLite file of the data folder (a domain's own store, the self's mind), read only."""
    def files_here() -> set[str]:
        with database.transaction() as conn:
            return {os.path.realpath(row[2]) for row in conn.execute("PRAGMA database_list") if row[2]}
    try:
        engine_files = set().union(*space_routing.gather(database, files_here))   # searched as rows already
    except sqlite3.Error:
        engine_files = set()
    hits = []
    for folder, children, files in os.walk(data):
        if Path(folder) == data:
            children[:] = [name for name in children if name not in SKIPPED_FOLDERS]
        for name in files:
            path = Path(folder) / name
            if not name.endswith((".sqlite3", ".sqlite", ".db")) or os.path.realpath(path) in engine_files:
                continue
            try:
                if path.stat().st_size > MAX_STORE_BYTES:
                    continue
                connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
                try:
                    hits += _search(connection, ids, f"{path.relative_to(data)}:")
                finally:
                    connection.close()
            except (sqlite3.Error, OSError):
                continue
    return hits
