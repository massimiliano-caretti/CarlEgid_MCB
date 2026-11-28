"""
The side a chat belongs to (CHS-1, the owner 2026-11-25): CarlEgid.SYSTEM or one synthetic person, never both.

    "carlegid"            CarlEgid's own chats with a user (a space carlegid:<user id>)
    "person:<person id>"  a person's chats (her space, or the default space: the main person's file)

A framework table (main_migrations step 27) holds one row per chat, written in the transaction that creates it (every
way of making a chat goes through space_routing.register_here) and never changed afterwards: an UPDATE is refused by a
trigger and every write is INSERT OR IGNORE, so a chat moved to another file keeps its side. A chat of before CHS-1
has no row: its side is read from its space and its owner (engine/agents/chat/interlocutors.py chat_side) and written
once, origin "classified", at its first checked turn; its messages are never touched.
"""

from __future__ import annotations

from typing import Any, Iterable

from engine.core.ids import utc_now_iso
from engine.storage import space_ids

CarlEgid = "carlegid"
CREATED, CLASSIFIED = "created", "classified"

SQL = (
    "CREATE TABLE IF NOT EXISTS chat_sides (conversation_id TEXT PRIMARY KEY, side TEXT NOT NULL, origin TEXT NOT NULL, "
    "recorded_at TEXT NOT NULL)",
    "CREATE TRIGGER IF NOT EXISTS chat_sides_fixed BEFORE UPDATE ON chat_sides "
    "BEGIN SELECT RAISE(ABORT, 'a chat keeps the side it was made on'); END",
)


def side_of_space(space: str) -> str:
    """The side of a chat made in `space` (a space id): "carlegid" for CarlEgid's, the space id for a person's."""
    kind, _ = space_ids.parse(space)
    return CarlEgid if kind == space_ids.SYSTEM else space


def valid(side: str | None) -> bool:
    if side == CarlEgid:
        return True
    try:
        kind, key = space_ids.parse(str(side or ""))
    except ValueError:
        return False
    return kind == space_ids.PERSON and bool(key)


def record(conn, conversation_id: str, side: str, origin: str = CREATED) -> None:
    """The chat's side, in the caller's transaction; a chat that has one keeps it (INSERT OR IGNORE)."""
    if not valid(side):
        raise ValueError(f"not a chat side: {side!r}")
    conn.execute("INSERT OR IGNORE INTO chat_sides (conversation_id, side, origin, recorded_at) VALUES (?, ?, ?, ?)",
                 (conversation_id, side, origin, utc_now_iso()))


def forget(conn, conversation_id: str) -> None:
    """In the transaction that deletes a chat: its side goes with it."""
    conn.execute("DELETE FROM chat_sides WHERE conversation_id = ?", (conversation_id,))


def stored(database: Any, conversation_id: str) -> str | None:
    rows = database.query("SELECT side FROM chat_sides WHERE conversation_id = ?", (conversation_id,))
    return rows[0]["side"] if rows else None


def stored_many(database: Any, conversation_ids: Iterable[str]) -> dict[str, str]:
    """{chat id: side} of the chats that have one (one query per 500 ids: a sidebar list)."""
    ids, found = list(dict.fromkeys(conversation_ids)), {}
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        rows = database.query(f"SELECT conversation_id, side FROM chat_sides WHERE conversation_id IN "
                              f"({','.join('?' * len(chunk))})", tuple(chunk))
        found.update((row["conversation_id"], row["side"]) for row in rows)
    return found


__all__ = ["CLASSIFIED", "CREATED", "CarlEgid", "SQL", "forget", "record", "side_of_space", "stored", "stored_many",
           "valid"]
