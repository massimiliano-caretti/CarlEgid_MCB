"""
The order of the chats in the sidebar (UNS-19): pinned chats first, the rest the most recent first.

A user drags a pinned chat to another place (or drops an unpinned one among the pinned, which pins it there); the
place is kept per chat in conversations.sort_order (main migration step 24), so it follows the user on every device.
The date groups below stay chronological: their labels (Today, Yesterday...) say when a chat was last used.

  ORDER_SQL          the ORDER BY of the history: pinned on top; among them the ones never placed first (the most
                     recent first, as before UNS-19: a chat pinned now still appears on top), then the placed ones in
                     their order; the unpinned ones the most recent first. With no place set it is today's order.
  rank(chat)         the same order for chats merged from several chat spaces (sorted after the date sort)
  place(store, ...)  the chats of a user pinned in the given order (the full pinned list of the view)
  forget(store, id)  the place dropped when a chat is pinned or unpinned from its menu (it goes back on top)
"""

from __future__ import annotations

from typing import Any

from engine.storage import space_routing

MAX_PLACED = 500                  # a pinned list longer than this is not a sidebar: refused by the route

ORDER_SQL = ("c.pinned DESC, (c.pinned = 1 AND c.sort_order IS NOT NULL), "
             "CASE WHEN c.pinned = 1 THEN c.sort_order END, c.updated_at DESC")


def rank(chat: dict[str, Any]) -> tuple[int, int, float]:
    """Sort key matching ORDER_SQL once the chats are sorted the most recent first (a stable sort keeps that)."""
    if not chat.get("pinned"):
        return (1, 0, 0.0)
    placed = chat.get("sort_order")
    return (0, 0, 0.0) if placed is None else (0, 1, float(placed))


def place(store: Any, user_id: str | None, ids: list[str]) -> list[str]:
    """
    Pins the user's chats `ids` in this order (0 the top) without touching their dates; ids of chats that are not his
    (or not found) are skipped. Every chat space is written (a chat lives in one of them). Returns the ids placed.
    """
    ordered = list(dict.fromkeys(str(chat_id) for chat_id in ids))

    def write(_space: str) -> list[str]:
        done = []
        with store._db.transaction() as conn:
            for index, chat_id in enumerate(ordered):
                cursor = conn.execute("UPDATE conversations SET pinned = 1, sort_order = ? WHERE id = ? AND user_id IS ? "
                                      "AND temporary = 0", (float(index), chat_id, user_id))
                if cursor.rowcount:
                    done.append(chat_id)
        return done

    placed = {chat_id for _, found in space_routing.each(store._db, write) for chat_id in found}
    return [chat_id for chat_id in ordered if chat_id in placed]


def forget(store: Any, conversation_id: str) -> None:
    """The chat's place dropped (pinned or unpinned from its menu: it goes where a chat with no place goes)."""
    with store._db.transaction() as conn:
        conn.execute("UPDATE conversations SET sort_order = NULL WHERE id = ?", (conversation_id,))
