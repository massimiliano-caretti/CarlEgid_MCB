"""
Snapshots of everything a turn can leave behind: every file under a folder (path -> size and digest) and every row
of every SQLite database under it (database -> table -> sorted rows). Used by the temporary-chat isolation proofs.
"""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
import tempfile
from pathlib import Path

SQLITE_SUFFIXES = (".sqlite3", ".sqlite", ".db")
# SQLite's side files and the lock files of the stores: their bytes change with any read, never their content
SIDE_SUFFIXES = ("-wal", "-shm", "-journal", ".lock")


def files_under(root: Path) -> dict[str, str]:
    """Every regular file (symlinks included, not followed) under root: relative path -> digest of its bytes."""
    found: dict[str, str] = {}
    if not root.exists():
        return found
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            found[str(path.relative_to(root))] = "symlink:" + str(path.readlink())
        elif path.is_file():
            found[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    return found


def content_files(files: dict[str, str]) -> dict[str, str]:
    """The files whose bytes are content: SQLite's write-ahead and lock files left out (their rows are compared)."""
    return {path: value for path, value in files.items() if not path.endswith(SIDE_SUFFIXES)}


def tables_under(root: Path) -> dict[str, dict[str, list]]:
    """database (relative path) -> table -> sorted rows, read from a copy (the engine may hold the file open)."""
    found: dict[str, dict[str, list]] = {}
    if not root.exists():
        return found
    with tempfile.TemporaryDirectory(prefix="carlegid-snapshot-") as scratch:
        for path in sorted(root.rglob("*")):
            if not path.is_file() or not path.name.endswith(SQLITE_SUFFIXES):
                continue
            copy = Path(scratch) / f"{len(found)}.sqlite3"
            shutil.copyfile(path, copy)
            for suffix in ("-wal", "-shm"):
                side = path.with_name(path.name + suffix)
                if side.exists():
                    shutil.copyfile(side, copy.with_name(copy.name + suffix))
            found[str(path.relative_to(root))] = _tables(copy)
    return found


def _tables(path: Path) -> dict[str, list]:
    connection = sqlite3.connect(path)
    try:
        names = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
        tables: dict[str, list] = {}
        for name in names:
            try:
                rows = connection.execute(f'SELECT * FROM "{name}"').fetchall()
            except sqlite3.DatabaseError:          # a virtual table whose module is not loaded here
                continue
            tables[name] = sorted(repr(row) for row in rows)
        return tables
    except sqlite3.DatabaseError:
        return {}
    finally:
        connection.close()


def new_rows(before: dict[str, dict[str, list]], after: dict[str, dict[str, list]]) -> dict[str, list[str]]:
    """database:table -> the rows present after and not before."""
    gained: dict[str, list[str]] = {}
    for database, tables in after.items():
        for table, rows in tables.items():
            old = set(before.get(database, {}).get(table, []))
            added = [row for row in rows if row not in old]
            if added:
                gained[f"{database}:{table}"] = added
    return gained
