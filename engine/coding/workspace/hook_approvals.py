"""
The owner's decisions on a hook set (engine/coding/workspace/project_hooks.py authorizes with them): approved
"always" for a project folder, allowed or denied for one chat. Both kept in the database (schema.py).
"""

from __future__ import annotations

import time
from pathlib import Path

from engine.core.ids import utc_now_iso
from engine.core.service_views import ConversationStorage

CHAT_DECISION_DAYS = 90                               # a chat's own hook decisions are kept this long


class HookApprovals:
    """
    Hook sets approved "always" for a project folder, and allowed or denied for one chat: both in the database, so a
    restart of the engine asks nothing again (a known limitation until 2026-11-14: the chat's were in memory only).
    """

    def __init__(self, database):
        self._db = database
        self._forgot_old = False

    def _decision(self, conversation_id: str, signature: str) -> str:
        if not self._forgot_old:
            self._forgot_old = True
            with self._db.transaction() as conn:
                conn.execute("DELETE FROM project_hook_chat_decisions WHERE decided_at < ?",
                             (time.time() - CHAT_DECISION_DAYS * 86400,))
        rows = self._db.query("SELECT decision FROM project_hook_chat_decisions WHERE conversation_id = ? AND "
                              "signature = ?", (conversation_id, signature))
        return rows[0]["decision"] if rows else ""

    def _decide(self, conversation_id: str, signature: str, decision: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("INSERT OR REPLACE INTO project_hook_chat_decisions (conversation_id, signature, decision, "
                         "decided_at) VALUES (?, ?, ?, ?)", (conversation_id, signature, decision, time.time()))

    def is_denied(self, conversation_id: str, signature: str) -> bool:
        return self._decision(conversation_id, signature) == "deny"

    def deny_for_chat(self, conversation_id: str, signature: str) -> None:
        self._decide(conversation_id, signature, "deny")

    def is_approved(self, root: Path, signature: str, conversation_id: str) -> bool:
        if self._decision(conversation_id, signature) == "allow":
            return True
        rows = self._db.query("SELECT 1 FROM project_hook_approvals WHERE root = ? AND signature = ?", (str(root), signature))
        return bool(rows)

    def approve_for_chat(self, conversation_id: str, signature: str) -> None:
        self._decide(conversation_id, signature, "allow")

    def approve_for_project(self, root: Path, signature: str, user_id: str | None) -> None:
        with self._db.transaction() as conn:
            conn.execute("INSERT OR REPLACE INTO project_hook_approvals (root, signature, user_id, approved_at) "
                         "VALUES (?, ?, ?, ?)", (str(root), signature, user_id, utc_now_iso()))


def approvals_for(services: ConversationStorage) -> HookApprovals:
    """One store per engine (kept on the services object)."""
    store = getattr(services, "_project_hook_approvals", None)
    if store is None:
        store = HookApprovals(services.database)
        setattr(services, "_project_hook_approvals", store)
    return store
