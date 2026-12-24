"""
The chats' file as read-only tools see it (scripts/bench/profile_runs.py, rewrite_counts.py): no engine, no store.

The task store of the runs lives in the chats' file (chats_file: data/chat_history.sqlite3).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

CHATS_FILE = "chat_history.sqlite3"     # the engine's database in the data folder (PathSettings.database_file)


def chats_file(data_dir: Path | str) -> Path:
    """The chats' file of a data folder (the Entity's conversations, the task store too)."""
    return Path(data_dir) / CHATS_FILE


def chat_files(data_dir: Path) -> list[Path]:
    """The chats' file when it exists on disk ([] otherwise)."""
    found = chats_file(data_dir)
    return [found] if found.is_file() else []


def read_only(database: Path) -> sqlite3.Connection:
    """A read-only connection (the path %-encoded: '#' and '?' in folder names); SystemExit when it cannot open."""
    try:
        return sqlite3.connect(f"{Path(database).resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise SystemExit(f"cannot open {database}: {exc}")


def task_parts(data_dir: Path, part: str) -> list[dict]:
    """One part (e.g. "routing") of every run in the task store."""
    return [value for database in chat_files(data_dir) for value in _parts_of(database, part)]


def _parts_of(database: Path, part: str) -> list[dict]:
    connection = read_only(database)
    try:
        rows = connection.execute("SELECT data FROM task_state WHERE part = ?", (part,)).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return []                                    # chats that never ran a task
        raise SystemExit(f"cannot read the task store of {database}: {exc}")
    except sqlite3.Error as exc:
        raise SystemExit(f"cannot read the task store of {database}: {exc}")
    finally:
        connection.close()
    parts = []
    for (data,) in rows:
        try:
            value = json.loads(data)
        except ValueError:
            continue
        if isinstance(value, dict):
            parts.append(value)
    return parts


__all__ = ["CHATS_FILE", "chat_files", "chats_file", "read_only", "task_parts"]
