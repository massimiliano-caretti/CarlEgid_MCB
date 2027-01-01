"""
A copy of a database taken just before its schema is migrated (launch report, "install, update and recovery"): an
update that migrates the data can always be undone, code AND data (docs/UPDATES.md, "Going back by hand").

When migrations.migrate() is about to apply a step to a store that already has data (its version above 0 and below the
last step), every file of the connection (the framework's file and, when attached, the person's or a chat space's) is
copied first, with SQLite's backup API (a consistent copy of a WAL database, never a raw file copy), into

    <data dir>/backups/pre_migration/<label>-v<old>-to-v<new>-<UTC time>.sqlite

where <data dir> is the folder of the connection's main file (the framework's chat_history.sqlite3) and <label> is the
file's path inside it, without its suffix (chat_history; CARLEGID_SYSTEM_..._conversations_conversations for a
person's file). The copy is written as <name>.partial and renamed only once complete, in rollback-journal mode, so a
snapshot is one self-contained file. The 3 newest snapshots of each file are kept; only files named as above are ever
deleted. A file is copied once per process: the first copy is the state the older version left, the one going back
needs (the main steps, then the knowledge index's, migrate the same file at the same start).

A copy that fails stops the migration (MigrationSnapshotError): better not to start than to migrate without a way back.
A new store (version 0) or an in-memory database is not copied.
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

FOLDER = Path("backups") / "pre_migration"
KEEP = 3
SUFFIX = ".sqlite"
_LABEL_CHARACTERS = re.compile(r"[^A-Za-z0-9_]+")
_taken: set[str] = set()                    # the files already copied by this process (resolved paths)
_taken_lock = threading.Lock()


class MigrationSnapshotError(RuntimeError):
    """The copy before a migration could not be written: the migration does not start."""


def _raw(connection: sqlite3.Connection, sql: str) -> list:
    """A statement run as it is (no person-schema rewrite, no temporary-chat guard: person_split.SplitConnection)."""
    return sqlite3.Connection.execute(connection, sql).fetchall()


def files(connection: sqlite3.Connection) -> list[tuple[str, Path]]:
    """[(schema, file)] of the connection's databases kept in a file (main first; temp and in-memory left out)."""
    found = [(str(row[1]), Path(row[2])) for row in _raw(connection, "PRAGMA database_list")
             if row[1] != "temp" and row[2]]
    return sorted(found, key=lambda item: item[0] != "main")


def label(file: Path, data_dir: Path) -> str:
    """The name of a database's snapshots: its path inside the data folder, without suffix, as one word."""
    try:
        relative = file.resolve().relative_to(data_dir.resolve())
    except ValueError:
        relative = Path(file.name)
    words = _LABEL_CHARACTERS.sub("_", relative.with_suffix("").as_posix()).strip("_")
    return words or "database"


def _pattern(name: str) -> re.Pattern:
    return re.compile(rf"^{re.escape(name)}-v\d+-to-v\d+-(\d{{8}}T\d{{6}}Z)(?:_(\d+))?{re.escape(SUFFIX)}$")


def snapshots(folder: Path, name: str) -> list[Path]:
    """The snapshots of one database in folder, newest first (only the files named as this module names them)."""
    pattern = _pattern(name)
    found = []
    for path in folder.iterdir() if folder.is_dir() else ():
        match = pattern.match(path.name)
        if match and path.is_file():
            found.append(((match.group(1), int(match.group(2) or 0)), path))
    return [path for _, path in sorted(found, reverse=True)]


def _prune(folder: Path, name: str) -> None:
    for old in snapshots(folder, name)[KEEP:]:
        try:
            old.unlink()
        except OSError as exc:                     # an old copy left behind: not a reason to stop the start
            logger.warning("pre-migration snapshot %s not deleted: %s", old, exc)


def _target(folder: Path, name: str, old: int, new: int) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = f"{name}-v{int(old)}-to-v{int(new)}-{stamp}"
    target, number = folder / f"{base}{SUFFIX}", 1
    while target.exists():
        number += 1
        target = folder / f"{base}_{number}{SUFFIX}"
    return target


def _copy(connection: sqlite3.Connection, schema: str, target: Path) -> None:
    partial = target.with_name(target.name + ".partial")
    try:
        destination = sqlite3.connect(partial)
        try:
            connection.backup(destination, name=schema)
            destination.execute("PRAGMA journal_mode = DELETE").fetchone()   # one self-contained file
        finally:
            destination.close()
        os.replace(partial, target)
    except BaseException:
        for leftover in (partial, Path(f"{partial}-journal"), Path(f"{partial}-wal"), Path(f"{partial}-shm")):
            leftover.unlink(missing_ok=True)
        raise


def take(connection: sqlite3.Connection, store: str, old: int, new: int) -> list[Path]:
    """
    Copies every file of the connection not yet copied by this process (see the module docstring); returns the
    snapshots written. Raises MigrationSnapshotError when one cannot be written.
    """
    found = files(connection)
    main = next((file for schema, file in found if schema == "main"), None)
    if main is None:
        logger.debug("%s store: in-memory database, no pre-migration snapshot", store)
        return []
    data_dir = main.parent
    folder = data_dir / FOLDER
    written = []
    for schema, file in found:
        key = str(file.resolve())
        with _taken_lock:
            if key in _taken:
                continue
        name = label(file, data_dir)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            target = _target(folder, name, old, new)
            _copy(connection, schema, target)
        except (OSError, sqlite3.Error) as exc:
            raise MigrationSnapshotError(
                f"{store} store: the copy of {file} before migrating it from version {old} to {new} could not be "
                f"written in {folder} ({exc}). The migration was not started: free some disk space or fix the "
                "folder's permissions, then start CarlEgid again.") from exc
        with _taken_lock:
            _taken.add(key)
        written.append(target)
        logger.info("%s store: snapshot of %s before migrating from version %d to %d: %s", store, file, old, new,
                    target)
        _prune(folder, name)
    return written


__all__ = ["FOLDER", "KEEP", "MigrationSnapshotError", "files", "label", "snapshots", "take"]
