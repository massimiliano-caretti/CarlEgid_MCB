"""
The ids of the chat spaces (engine/storage/chat_spaces.py) and the registry of the chats kept outside the default one.

Every interlocutor keeps its chats in a database of its own (the owner, 2026-11-21):

    person:<person id>   a synthetic person's chats, in her folder (persons.layout(...).conversations_file)
    carlegid:<user id>   CarlEgid's chats with one user (the system, not a person), persons.system_conversations_file

The registry (framework table chat_spaces, main_migrations step 21) names the space of each chat that is not in the
default space (the main person's file); a chat without a row is in the default space.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from engine.core import persons

PERSON, SYSTEM = "person", "carlegid"
KINDS = (PERSON, SYSTEM)


def person_space(person_id: str) -> str:
    return f"{PERSON}:{person_id}"


def system_space(user_id: str | None) -> str:
    return f"{SYSTEM}:{user_id or ''}"


def parse(space: str) -> tuple[str, str]:
    """(kind, key) of a space id; ValueError for an id of no known kind."""
    kind, colon, key = str(space or "").partition(":")
    if not colon or kind not in KINDS:
        raise ValueError(f"not a chat space id: {space!r}")
    return kind, key


def space_file(space: str, data_dir: Path, username_of: Callable[[str], str]) -> Path | None:
    """
    The conversations file of a space; None when the space has no file of its own yet (a person unknown or still at
    the legacy places, whose chats are in the default space). `username_of(user id)` names a user's folder.
    """
    kind, key = parse(space)
    if kind == PERSON:
        folder = persons.folders(data_dir).get(key)
        return persons.layout(folder, key).conversations_file if folder is not None else None
    return persons.system_conversations_file(data_dir, username_of(key), key)


# -- the registry (a framework table: any space's connection reaches it) ---------------------------------------------

def space_of(database, conversation_id: str) -> str | None:
    """The space a chat was registered in; None = the default space."""
    rows = database.query("SELECT space FROM chat_spaces WHERE conversation_id = ?", (conversation_id,))
    return rows[0]["space"] if rows else None


def register(database, conversation_id: str, space: str) -> None:
    """Records the space of a chat created outside the default space (when it is created there, in phase 2; the
    default space has no rows: nothing to register)."""
    parse(space)
    with database.transaction() as conn:
        conn.execute("INSERT OR REPLACE INTO chat_spaces (conversation_id, space) VALUES (?, ?)",
                     (conversation_id, space))


def registered_spaces(database) -> list[str]:
    """Every space that holds at least one registered chat."""
    return [row["space"] for row in database.query("SELECT DISTINCT space FROM chat_spaces ORDER BY space")]


__all__ = ["KINDS", "PERSON", "SYSTEM", "parse", "person_space", "register", "registered_spaces", "space_file",
           "space_of", "system_space"]
