"""The versions of the answer to one message (a regenerate, a fix round's earlier reply kept hidden)."""

from __future__ import annotations

from typing import Any


def info(db: Any, conversation_id: str, user_message_id: str) -> dict[str, Any]:
    """How many versions of the answer to a message exist and which one is shown (1-based)."""
    archived = sorted({r[0] for r in db.query(
        "SELECT variant_index FROM messages WHERE conversation_id = ? AND variant_group = ? AND hidden = 1",
        (conversation_id, user_message_id))})
    current = db.query(
        "SELECT variant_index FROM messages WHERE conversation_id = ? AND variant_group = ? AND hidden = 0 LIMIT 1",
        (conversation_id, user_message_id))
    indexes = sorted(set(archived) | ({current[0][0]} if current and current[0][0] else set()))
    total = len(indexes) + (0 if current and current[0][0] else 1)
    position = indexes.index(current[0][0]) + 1 if current and current[0][0] else total
    return {"total": total, "current": position, "indexes": indexes}


def hidden_rows(db: Any, conversation_id: str) -> list:
    """The kept earlier versions of a chat (regenerated answers, edited branches): every hidden row, grouped."""
    return db.query("SELECT * FROM messages WHERE conversation_id = ? AND hidden = 1 "
                    "ORDER BY variant_group, variant_index, seq", (conversation_id,))
