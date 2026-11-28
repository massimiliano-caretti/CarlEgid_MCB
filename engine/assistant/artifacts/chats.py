"""
The chat inside an artifact (docs/ARTIFACTS.md §7): each artifact has its OWN conversation per account (main migration
step 18, artifact_chats), made at first use, so the history of the changes asked from its chat pane reopens with it.

    chats = ArtifactChats(services)
    chats.find(artifact_id, viewer)            # {chat_id: the conversation id or None, artifact_id}
    chats.open(artifact_id, viewer)            # {chat_id, created}: the conversation, made now when there is none
                                               # (or when the linked one was deleted / is not the caller's)

Who: the owner and every account the artifact is shared with (any role: a viewer asks questions, only an editor's
turns publish, chat_turn.py). The conversation belongs to the caller, like any chat of his, and every message of the
pane carries the artifact's id, so the engine shows the model its CURRENT version (chat_turn.py). These chats are left
out of the sidebar's list (conversation_store.list_conversations): they are reached from their artifact; a deleted
artifact drops the link (ON DELETE CASCADE) and its chat shows up in the sidebar again, nothing lost.

Its turns run with the persona's self OFF, for that request only (the owner, 2026-11-16; is_artifact_chat, read by
turn_phases/prepare.py as editor clients do with self_note=false): the pane is a work tool, the global self stays on.
"""

from __future__ import annotations

from typing import Any

from engine.assistant.artifacts.members import VIEWER
from engine.assistant.artifacts.service import Viewer, artifact_service, as_viewer
from engine.core.ids import utc_now_iso
from engine.core.service_views import ConversationStorage

MAX_TITLE = 120


class ArtifactChats:
    def __init__(self, services: ConversationStorage):
        self.services = services
        self.service = artifact_service(services)
        self._db = self.service.store._db

    @staticmethod
    def _user_key(viewer: Viewer) -> str:
        return viewer.user_id or ""

    def _linked(self, artifact_id: str, viewer: Viewer) -> str | None:
        rows = self._db.query("SELECT conversation_id FROM artifact_chats WHERE artifact_id = ? AND user_id = ?",
                              (artifact_id, self._user_key(viewer)))
        if not rows:
            return None
        chat_id = rows[0]["conversation_id"]
        conversation = self.services.conversations.get_conversation(chat_id)
        return chat_id if conversation is not None and conversation.get("user_id") == viewer.user_id else None

    def find(self, artifact_id: str, user: Any) -> dict[str, Any]:
        viewer = as_viewer(user)
        record = self.service.get_as(artifact_id, viewer, VIEWER)
        return {"artifact_id": record["id"], "chat_id": self._linked(record["id"], viewer), "created": False}

    def open(self, artifact_id: str, user: Any, model: str | None = None) -> dict[str, Any]:
        viewer = as_viewer(user)
        record = self.service.get_as(artifact_id, viewer, VIEWER)
        found = self._linked(record["id"], viewer)
        if found is not None:
            return {"artifact_id": record["id"], "chat_id": found, "created": False}
        title = (record.get("title") or "Artifact")[:MAX_TITLE]
        conversation = self.services.conversations.create_conversation(model=model, title=title,
                                                                       user_id=viewer.user_id)
        with self._db.transaction() as conn:
            conn.execute("INSERT OR REPLACE INTO artifact_chats (artifact_id, user_id, conversation_id, created_at) "
                         "VALUES (?, ?, ?, ?)", (record["id"], self._user_key(viewer), conversation["id"], utc_now_iso()))
        return {"artifact_id": record["id"], "chat_id": conversation["id"], "created": True}


def is_artifact_chat(services: ConversationStorage, conversation_id: str | None) -> bool:
    """True when the conversation is an artifact's own chat (its pane)."""
    if not conversation_id:
        return False
    try:
        rows = artifact_service(services).store._db.query(
            "SELECT 1 FROM artifact_chats WHERE conversation_id = ? LIMIT 1", (conversation_id,))
    except Exception:                                  # noqa: BLE001 - no artifacts store (a reduced profile): no
        return False
    return bool(rows)
