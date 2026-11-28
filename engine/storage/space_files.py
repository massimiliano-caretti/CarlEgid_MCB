"""
The chat spaces' files as read-only tools see them (scripts/bench/profile_runs.py): no engine, no registry.

Every interlocutor keeps its chats, and the task store of their runs, in a file of its own (engine/storage/chat_spaces.py,
engine/storage/space_ids.py): a report over every chat reads every one of them.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from engine.core import persons


def every_space_file(data_dir: Path) -> list[Path]:
    """Every chat space's file on disk: the default space first, then each person's, then CarlEgid's with each user."""
    found = [persons.conversations_of(Path(data_dir))]
    found += [persons.layout(folder, key).conversations_file for key, folder in persons.folders(data_dir).items()]
    found += sorted((Path(data_dir) / persons.SYSTEM_ROOT).glob("*/conversations/conversations.sqlite3"))
    return [file for file in dict.fromkeys(found) if file.is_file()]


def read_only(database: Path) -> sqlite3.Connection:
    """A read-only connection (the path %-encoded: '#' and '?' in folder names); SystemExit when it cannot open."""
    try:
        return sqlite3.connect(f"{Path(database).resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise SystemExit(f"cannot open {database}: {exc}")


def task_parts(data_dir: Path, part: str) -> list[dict]:
    """One part (e.g. "routing") of every run in the task store of every chat space."""
    return [value for database in every_space_file(data_dir) for value in _parts_of(database, part)]


def _parts_of(database: Path, part: str) -> list[dict]:
    connection = read_only(database)
    try:
        rows = connection.execute("SELECT data FROM task_state WHERE part = ?", (part,)).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return []                                    # a space whose chats never ran a task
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


__all__ = ["every_space_file", "read_only", "task_parts"]
