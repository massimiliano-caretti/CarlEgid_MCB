"""
The checks around a chat-space move: rows per table summed over every space's file (the same before and after: a
move never makes or loses a row), every file's integrity_check, and the full-text indexes' own integrity-check.
"""

from __future__ import annotations

from collections import Counter
from contextlib import closing
from pathlib import Path

from engine.maintenance.chat_space_move import files as move_files
from engine.maintenance.chat_space_move import schema_map

FTS_INDEXES = ("messages_fts", "memories_fts")


def totals(paths: list[Path], skip: frozenset[str] = frozenset({"chat_spaces"})) -> Counter:
    """table -> rows summed over the space files (the framework's file excluded: nothing of it moves)."""
    found: Counter = Counter()
    for path in paths:
        with closing(move_files.read_only(path)) as connection:
            for table in schema_map.tables(connection, "main"):
                if table not in skip:
                    found[table] += connection.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
            present = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            for name in FTS_INDEXES:                       # the documents each full-text index holds
                if f"{name}_docsize" in present:
                    found[f"{name} (indexed)"] += connection.execute(f"SELECT count(*) FROM {name}_docsize").fetchone()[0]
    return found


def fts_ok(path: Path) -> dict[str, bool]:
    """Each full-text index of the file passes FTS5's integrity-check (it matches the rows it indexes)."""
    import sqlite3

    found = {}
    with closing(sqlite3.connect(path)) as connection:
        present = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for name in FTS_INDEXES:
            if name not in present:
                continue
            try:
                connection.execute(f"INSERT INTO {name}({name}) VALUES ('integrity-check')")
                found[name] = True
            except sqlite3.DatabaseError:
                found[name] = False
            connection.rollback()
    return found


def report(paths: list[Path]) -> dict[str, dict]:
    return {str(path): {"integrity": move_files.integrity(path), "fts": fts_ok(path)} for path in paths}


__all__ = ["fts_ok", "report", "totals"]
