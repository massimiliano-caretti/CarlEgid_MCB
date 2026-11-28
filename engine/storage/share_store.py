"""
Read-only links to conversations.

The owner of a chat creates a link (a random token). Whoever opens it sees the
conversation as it is at that moment - questions, answers and their files -
without signing in and without being able to write. Revoking the link (or
deleting the chat) makes it stop working at once.

Options of a link (all optional; a link created without them, as every link made before they existed, stays
permanent and complete):
  expires_at            after this moment the link answers "expired" (UTC ISO; NULL = never)
  exclude_attachments   the files and images of the messages are not shown
  exclude_sources       the source documents of the answers (sources list, evidence card) are not shown
Every opening is counted (views, last_viewed_at); the owner sees the list of their links with one-click revoke.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any

from engine.core.ids import utc_now_iso
from engine.storage.database import Database

SHARED_ROLES = ("user", "assistant")
HIDDEN_KINDS = ("choices", "suggestions", "arena")          # interactive cards: never in a shared view
SOURCE_KINDS = ("sources", "evidence")                      # the source documents of an answer


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def normalize_expiry(value: str | None) -> str | None:
    """An expiry from the interface (ISO date-time with zone, or a date = the end of that day UTC) as UTC ISO."""
    if not value:
        return None
    text = str(value).strip()
    if len(text) == 10:                                     # YYYY-MM-DD
        text += "T23:59:59+00:00"
    moment = _parse_time(text)
    if moment is None:
        raise ValueError("invalid expiry")
    if moment <= datetime.now(timezone.utc):
        raise ValueError("the expiry is in the past")
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def _link(row) -> dict[str, Any]:
    keys = row.keys()
    expires_at = row["expires_at"] if "expires_at" in keys else None
    expiry = _parse_time(expires_at)
    return {
        "token": row["token"], "conversation_id": row["conversation_id"], "created_at": row["created_at"],
        "expires_at": expires_at, "expired": bool(expiry and expiry <= datetime.now(timezone.utc)),
        "exclude_attachments": bool(row["exclude_attachments"]) if "exclude_attachments" in keys else False,
        "exclude_sources": bool(row["exclude_sources"]) if "exclude_sources" in keys else False,
        "views": int(row["views"] or 0) if "views" in keys else 0,
        "last_viewed_at": row["last_viewed_at"] if "last_viewed_at" in keys else None,
        **({"title": row["title"]} if "title" in keys else {}),
    }


class ShareStore:
    def __init__(self, database: Database):
        self._db = database

    def token_for(self, conversation_id: str) -> str | None:
        rows = self._db.query("SELECT token FROM shared_links WHERE conversation_id = ?", (conversation_id,))
        return rows[0]["token"] if rows else None

    def link_for(self, conversation_id: str) -> dict[str, Any] | None:
        """The link of a chat with its options and views (also when expired: the owner can renew or revoke it)."""
        rows = self._db.query("SELECT * FROM shared_links WHERE conversation_id = ?", (conversation_id,))
        return _link(rows[0]) if rows else None

    def create(self, conversation_id: str, user_id: str | None, **options: Any) -> str:
        """The chat's link (one per chat): created when missing; options given -> they replace the current ones."""
        normalize_expiry(options.get("expires_at"))         # a wrong expiry fails before anything is written
        existing = self.token_for(conversation_id)
        if existing:
            if options:
                self.update_options(conversation_id, **options)
            return existing
        with self._db.transaction() as conn:
            # OR IGNORE: a link created by a concurrent request in the meantime is the chat's link (one per chat)
            conn.execute("INSERT OR IGNORE INTO shared_links (token, conversation_id, user_id, created_at) "
                         "VALUES (?, ?, ?, ?)", (secrets.token_urlsafe(18), conversation_id, user_id, utc_now_iso()))
            token = conn.execute("SELECT token FROM shared_links WHERE conversation_id = ?",
                                 (conversation_id,)).fetchone()["token"]
        if options:
            self.update_options(conversation_id, **options)
        return token

    def update_options(self, conversation_id: str, expires_at: str | None = None, exclude_attachments: bool = False,
                       exclude_sources: bool = False) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE shared_links SET expires_at = ?, exclude_attachments = ?, exclude_sources = ? "
                         "WHERE conversation_id = ?",
                         (normalize_expiry(expires_at), int(bool(exclude_attachments)), int(bool(exclude_sources)),
                          conversation_id))

    def revoke(self, conversation_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM shared_links WHERE conversation_id = ?", (conversation_id,))

    def find(self, token: str) -> dict[str, Any] | None:
        """The link of a token with its options (None when unknown); "expired" tells whether it may still be opened."""
        rows = self._db.query("SELECT * FROM shared_links WHERE token = ?", (token,))
        return _link(rows[0]) if rows else None

    def conversation_id(self, token: str) -> str | None:
        """The chat of a link that may be opened (None when unknown or expired)."""
        link = self.find(token)
        return link["conversation_id"] if link and not link["expired"] else None

    def record_view(self, token: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE shared_links SET views = views + 1, last_viewed_at = ? WHERE token = ?",
                         (utc_now_iso(), token))

    def list_for_user(self, user_id: str | None) -> list[dict[str, Any]]:
        """The user's links (the guest's for user_id None), newest first, with the chat title."""
        from engine.storage.space_routing import gather

        found = gather(self._db, lambda: self._db.query(        # every chat space (storage.chat_spaces)
            """SELECT s.*, c.title AS title FROM shared_links s JOIN conversations c ON c.id = s.conversation_id
               WHERE c.user_id IS ? ORDER BY s.created_at DESC""", (user_id,)))
        rows = found[0] if len(found) == 1 else sorted((row for part in found for row in part),
                                                       key=lambda row: row["created_at"], reverse=True)
        return [_link(row) for row in rows]


def public_view(conversation: dict[str, Any], messages: list[dict[str, Any]], owner_name: str,
                exclude_attachments: bool = False, exclude_sources: bool = False) -> dict[str, Any]:
    """
    What a visitor may see: title, questions and answers with their files. No reasoning, no tool details.
    exclude_attachments drops the files and images; exclude_sources drops the source documents (sources, evidence).
    """
    visible = []
    for message in messages:
        if message["role"] not in SHARED_ROLES:
            continue
        attachments = []
        for attachment in message.get("attachments") or []:
            kind = attachment.get("kind")
            if kind in HIDDEN_KINDS or (exclude_sources and kind in SOURCE_KINDS):
                continue
            if exclude_attachments and kind not in SOURCE_KINDS:
                continue
            attachments.append(attachment)
        if not (message.get("content") or "").strip() and not attachments:
            continue
        visible.append({"id": message["id"], "role": message["role"], "content": message.get("content") or "",
                        "attachments": attachments, "model": message.get("model"), "created_at": message.get("created_at"),
                        "seq": message.get("seq")})
    return {"title": conversation["title"], "shared_by": owner_name, "updated_at": conversation["updated_at"], "messages": visible}
