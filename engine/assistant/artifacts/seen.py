"""
"Shared with you" (docs/ARTIFACTS.md §7): the artifacts other accounts shared, which a signed-in user opened by their
link. A page request carries no session (the frame loads the address alone), so the interface records the opening
through POST /api/artifacts/shared {link} (engine/api/routes/files/artifacts.py), which checks the link here first.

    shared = SharedWithMe(store)
    shared.open(user_id, link)          # the link's artifact, checked (shared, its current token), recorded as seen
    shared.list(user_id, kind, query)   # those still shared with the token he opened them with, the newest first
    shared.forget(user_id, artifact_id) # out of his list (the owner's artifact is untouched)

An artifact drops out of the list as soon as its owner makes it private or rotates its link: the row keeps the token
the user opened it with, and only a token that still opens the page lists it. A row never gives the token to anybody
else: the item's addresses are the share link the user already had. Guests have no list (nothing to key it by), and
the owner's own artifact opened by its link is never recorded.
"""

from __future__ import annotations

import hmac
import re
from typing import Any
from urllib.parse import urlsplit

from engine.assistant.artifacts import serving
from engine.assistant.artifacts.store import SHARED, ArtifactInvalid, ArtifactStore, clean_kind, not_found
from engine.core.i18n import msg
from engine.core.ids import is_valid_id, utc_now_iso

MAX_LINK_CHARS = 2000
MAX_SHARED_LISTED = 200
# /a/<id>/@<token>/... (the share link) or /a/<id>/?view=<token>
LINK_PATH = re.compile(r"^/a/([A-Za-z0-9_-]{1,64})/@([A-Za-z0-9_-]{16,200})(?:/|$)")
TOKEN = re.compile(r"^[A-Za-z0-9_-]{16,200}$")


def parse_link(link: Any) -> tuple[str, str] | None:
    """(artifact id, token) of a share link (full address or path), None when it is not one."""
    text = str(link or "").strip()[:MAX_LINK_CHARS]
    if not text:
        return None
    parts = urlsplit(text)
    found = LINK_PATH.match(parts.path or "")
    if found:
        return found.group(1), found.group(2)
    view = re.search(r"(?:^|&)view=([^&]+)", parts.query or "")
    plain = re.match(r"^/a/([A-Za-z0-9_-]{1,64})/?$", parts.path or "")
    if plain and view and TOKEN.match(view.group(1)):
        return plain.group(1), view.group(1)
    return None


def _item(record: dict, owner_name: str, seen_at: str) -> dict[str, Any]:
    """A row of the list for the user it was shared with: the share link as every address, never the owner's key."""
    link = serving.page_prefix(record["id"], record["share_token"])
    return {"id": record["id"], "title": record["title"], "description": record["description"], "icon": record["icon"],
            "kind": record["kind"], "visibility": record["visibility"], "current_version": record["current_version"],
            "created_at": record["created_at"], "updated_at": record["updated_at"], "pinned": False,
            "url": link, "view_url": link, "frame_url": link, "share_url": link, "conversation_id": None,
            "capabilities": dict(record.get("capabilities") or {}), "owner_name": owner_name or "",
            "is_owner": False, "shared_with_me": True, "seen_at": seen_at}


class SharedWithMe:
    def __init__(self, store: ArtifactStore):
        self.store = store
        self._db = store._db

    def _owner_name(self, user_id: str | None) -> str:
        if not user_id:
            return ""
        rows = self._db.query("SELECT display_name FROM users WHERE id = ?", (user_id,))
        return str(rows[0]["display_name"]) if rows else ""

    def open(self, user_id: str | None, link: Any) -> dict[str, Any]:
        """The artifact of the link when it opens it (shared, the current token): recorded for a signed-in user who
        is not its owner. Anything else: ArtifactNotFound (nothing says whether the artifact exists)."""
        parsed = parse_link(link)
        if parsed is None:
            raise ArtifactInvalid(msg("This is not the link of a shared artifact"))
        artifact_id, token = parsed
        record = self.store.get(artifact_id) if is_valid_id(artifact_id) else None
        if (record is None or record.get("visibility") != SHARED or not record.get("share_token")
                or not hmac.compare_digest(token.encode(), str(record["share_token"]).encode())):
            raise not_found()
        now = utc_now_iso()
        own = user_id is not None and record.get("user_id") == user_id
        if user_id is not None and not own:
            with self._db.transaction() as conn:
                conn.execute("INSERT INTO artifact_seen (user_id, artifact_id, share_token, seen_at) VALUES (?, ?, ?, ?) "
                             "ON CONFLICT (user_id, artifact_id) DO UPDATE SET share_token = excluded.share_token, "
                             "seen_at = excluded.seen_at", (user_id, record["id"], token, now))
        return {**_item(record, self._owner_name(record.get("user_id")), now), "is_owner": own, "shared_with_me": not own}

    def list(self, user_id: str | None, kind: str | None = None, query: str | None = None,
             limit: int = MAX_SHARED_LISTED) -> list[dict[str, Any]]:
        """The artifacts shared with the user that he opened, still shared with that token; the newest update first."""
        if not user_id:
            return []
        sql = ("SELECT a.id, s.seen_at, u.display_name FROM artifact_seen s JOIN artifacts a ON a.id = s.artifact_id "
               "LEFT JOIN users u ON u.id = a.user_id WHERE s.user_id = ? AND a.visibility = 'shared' AND "
               "a.share_token = s.share_token AND a.user_id IS NOT ?")
        params: list[Any] = [user_id, user_id]
        if kind:
            sql, params = sql + " AND a.kind = ?", [*params, clean_kind(kind)]
        if query:
            pattern = "%" + re.sub(r"([\\%_])", r"\\\1", str(query).strip()[:100]) + "%"
            sql += " AND (a.title LIKE ? ESCAPE '\\' OR a.description LIKE ? ESCAPE '\\')"
            params += [pattern, pattern]
        sql += " ORDER BY a.updated_at DESC LIMIT ?"
        params.append(max(1, min(int(limit), MAX_SHARED_LISTED)))
        found = []
        for row in self._db.query(sql, tuple(params)):
            record = self.store.get(row["id"])
            if record is not None:
                found.append(_item(record, row["display_name"] or "", row["seen_at"]))
        return found

    def forget(self, user_id: str | None, artifact_id: str) -> bool:
        if not user_id:
            return False
        with self._db.transaction() as conn:
            return conn.execute("DELETE FROM artifact_seen WHERE user_id = ? AND artifact_id = ?",
                                (user_id, str(artifact_id)[:64])).rowcount > 0
