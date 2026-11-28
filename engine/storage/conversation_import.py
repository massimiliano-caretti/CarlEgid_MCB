"""
Chats imported from another assistant's history (Settings > Import from Claude Code / Cursor), main database.

An imported chat is an ordinary conversation of its owner with its messages as plain text (role user / assistant, no
tool calls: nothing in it can run again), its title and its timestamps as the source wrote them; the table
conversation_imports (main_migrations step 9) records (source, original session id) -> conversation id, so the same
session is never imported twice. Deleting the chat deletes the row too (ON DELETE CASCADE): it may then be imported
again. The chat and its messages are written in ONE transaction: a failure leaves nothing behind.
"""

from __future__ import annotations

from typing import Any

from engine.core.ids import new_id, utc_now_iso
from engine.storage import space_routing
from engine.storage.database import Database


def imported_ids(database: Database, source: str) -> dict[str, str]:
    """{original session id: conversation id} of the sessions of `source` already imported."""
    rows = database.query("SELECT original_id, conversation_id FROM conversation_imports WHERE source = ?", (source,))
    return {row["original_id"]: row["conversation_id"] for row in rows}


def import_conversation(database: Database, *, source: str, original_id: str, title: str, user_id: str | None,
                        messages: list[dict[str, Any]], created_at: str = "", updated_at: str = "") -> str | None:
    """
    Writes one imported chat: `messages` are {role, content, created_at?, model?} in order. Returns the new
    conversation id, or None when that session is already imported (nothing written).
    """
    now = utc_now_iso()
    created = created_at or (messages[0].get("created_at") if messages else "") or now
    updated = updated_at or (messages[-1].get("created_at") if messages else "") or created
    conversation_id = new_id()
    with database.transaction() as conn:
        if conn.execute("SELECT 1 FROM conversation_imports WHERE source = ? AND original_id = ?",
                        (source, original_id)).fetchone():
            return None
        conn.execute("INSERT INTO conversations (id, title, user_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                     (conversation_id, title, user_id, created, updated))
        space_routing.register_here(database, conn, conversation_id)     # outside the default chat space
        for message in messages:
            conn.execute("INSERT INTO messages (id, conversation_id, role, content, model, created_at) "
                         "VALUES (?, ?, ?, ?, ?, ?)",
                         (new_id(), conversation_id, message["role"], message["content"], message.get("model"),
                          message.get("created_at") or created))
        conn.execute("INSERT INTO conversation_imports (source, original_id, conversation_id, imported_at) "
                     "VALUES (?, ?, ?, ?)", (source, original_id, conversation_id, now))
    return conversation_id
