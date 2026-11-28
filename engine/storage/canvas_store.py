"""
Canvas documents: texts that the user and CarlEgid write and refine together.

A canvas document belongs to a conversation and keeps every saved version
(who wrote it, an optional note), so any earlier version can be read, compared
or restored. Deleting the conversation deletes its documents.
"""

from __future__ import annotations

from typing import Any

from engine.core.ids import new_id, utc_now_iso
from engine.storage.database import Database

AUTHOR_ASSISTANT = "assistant"
AUTHOR_USER = "user"
MAX_VERSIONS = 60
MAX_TITLE_CHARS = 120


class CanvasStore:
    def __init__(self, database: Database):
        self._db = database

    def create(self, conversation_id: str, user_id: str | None, title: str, content: str, author: str = AUTHOR_ASSISTANT) -> dict[str, Any]:
        document_id, now = new_id(), utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO canvas_documents (id, conversation_id, user_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                         (document_id, conversation_id, user_id, (title.strip() or "Document")[:MAX_TITLE_CHARS], now, now))
            conn.execute("INSERT INTO canvas_versions (id, document_id, number, content, author, note, created_at) VALUES (?, ?, 1, ?, ?, '', ?)",
                         (new_id(), document_id, content, author, now))
        return self.get(document_id)

    def get(self, document_id: str) -> dict[str, Any] | None:
        """The document with its current (latest) content and the list of versions."""
        rows = self._db.query("SELECT * FROM canvas_documents WHERE id = ?", (document_id,))
        if not rows:
            return None
        versions = self.versions(document_id)
        latest = self._db.query("SELECT content FROM canvas_versions WHERE document_id = ? ORDER BY number DESC LIMIT 1", (document_id,))
        return {**dict(rows[0]), "content": latest[0]["content"] if latest else "", "version": versions[0]["number"] if versions else 0,
                "versions": versions}

    def versions(self, document_id: str) -> list[dict[str, Any]]:
        rows = self._db.query(
            "SELECT number, author, note, created_at, LENGTH(content) AS size FROM canvas_versions WHERE document_id = ? ORDER BY number DESC",
            (document_id,))
        return [dict(row) for row in rows]

    def version_content(self, document_id: str, number: int) -> str | None:
        rows = self._db.query("SELECT content FROM canvas_versions WHERE document_id = ? AND number = ?", (document_id, number))
        return rows[0]["content"] if rows else None

    def save(self, document_id: str, content: str, author: str, note: str = "", title: str | None = None) -> dict[str, Any] | None:
        """Stores a new version (nothing happens when the content did not change); old versions beyond the limit are dropped."""
        now = utc_now_iso()
        # The latest version is read inside the write transaction (the database lock is held): two saves at the same
        # moment get consecutive numbers instead of the same one (UNIQUE (document_id, number) would fail)
        with self._db.transaction() as conn:
            if not conn.execute("SELECT 1 FROM canvas_documents WHERE id = ?", (document_id,)).fetchone():
                return None
            latest = conn.execute("SELECT number, content FROM canvas_versions WHERE document_id = ? ORDER BY number DESC "
                                  "LIMIT 1", (document_id,)).fetchone()
            version, current = (latest["number"], latest["content"]) if latest else (0, "")
            if title and title.strip():
                conn.execute("UPDATE canvas_documents SET title = ?, updated_at = ? WHERE id = ?", (title.strip()[:MAX_TITLE_CHARS], now, document_id))
            if content != current:
                conn.execute("INSERT INTO canvas_versions (id, document_id, number, content, author, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (new_id(), document_id, version + 1, content, author, note[:200], now))
                conn.execute("UPDATE canvas_documents SET updated_at = ? WHERE id = ?", (now, document_id))
                conn.execute("DELETE FROM canvas_versions WHERE document_id = ? AND number <= ?",
                             (document_id, version + 1 - MAX_VERSIONS))
        return self.get(document_id)

    def restore(self, document_id: str, number: int, author: str = AUTHOR_USER) -> dict[str, Any] | None:
        content = self.version_content(document_id, number)
        if content is None:
            return None
        return self.save(document_id, content, author, f"restored version {number}")

    def list_for_conversation(self, conversation_id: str) -> list[dict[str, Any]]:
        rows = self._db.query(
            """SELECT d.id, d.title, d.updated_at, (SELECT MAX(number) FROM canvas_versions v WHERE v.document_id = d.id) AS version,
                      (SELECT LENGTH(content) FROM canvas_versions v WHERE v.document_id = d.id ORDER BY number DESC LIMIT 1) AS size
               FROM canvas_documents d WHERE d.conversation_id = ? ORDER BY d.updated_at DESC""", (conversation_id,))
        return [dict(row) for row in rows]
