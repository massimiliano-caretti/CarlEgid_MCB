"""
An artifact shared with given accounts of this CarlEgid (docs/ARTIFACTS.md §1 "members", migration step 17), each with
a role: what the owner picks in the share dialog, besides (or instead of) the link.

  viewer     opens the page, its versions and source; saves a copy of his own
  commenter  the viewer's rights, and writes comments (the `comments` capability)
  editor     the commenter's rights, and publishes new versions (the panel, the page's own Save, a restore)

Only the owner shares, renames, moves to a folder, sets the link and embedding, deletes. A member opens the page by his
own key (store.view_key(record, member=id): bound to the artifact, his account and an expiry, and checked against this
table at every request, so removing him closes the page at once). Revoking is a delete of the row; the artifact itself
is never touched.

    members = ArtifactMembers(store)
    members.role(artifact_id, user_id)        # "viewer" | "commenter" | "editor" | None
    members.set(artifact_id, user_id, role, by)
    members.remove(artifact_id, user_id)
    members.listing(artifact_id)              # [{user_id, display_name, role, added_at}]
    members.candidates(owner_id)              # the accounts he already knows, by display name (never an e-mail)
    members.find(owner_id, name)              # any other account, by its exact name or username only
    members.shared_with(user_id, kind, query, folder)   # the artifacts shared with him (the "Shared with you" tab)
"""

from __future__ import annotations

import re
from typing import Any

from engine.assistant.artifacts import serving
from engine.assistant.artifacts.store import ArtifactError, ArtifactInvalid, ArtifactStore, clean_kind
from engine.assistant.artifacts.runtime.viewer import safe_name
from engine.core.i18n import msg
from engine.core.ids import is_valid_id, utc_now_iso

VIEWER, COMMENTER, EDITOR, OWNER = "viewer", "commenter", "editor", "owner"
ROLES = (VIEWER, COMMENTER, EDITOR)
RANK = {VIEWER: 1, COMMENTER: 2, EDITOR: 3, OWNER: 4}
MAX_MEMBERS = 100
MAX_LISTED = 200


class ArtifactForbidden(ArtifactError):
    """The caller may open the artifact but not do this (a viewer publishing, an editor sharing)."""
    status = 403


def at_least(role: str | None, needed: str) -> bool:
    return RANK.get(str(role or ""), 0) >= RANK[needed]


def clean_role(role: Any) -> str:
    value = str(role or "").strip().lower()
    if value not in ROLES:
        raise ArtifactInvalid(msg("Unknown role: {role}", role=value[:20]))
    return value


def _pattern(query: str) -> str:
    return "%" + re.sub(r"([\\%_])", r"\\\1", str(query).strip()[:100]) + "%"


class ArtifactMembers:
    def __init__(self, store: ArtifactStore):
        self.store = store
        self._db = store._db

    def owner_name(self, user_id: str | None) -> str:
        rows = self._db.query("SELECT display_name, username FROM users WHERE id = ?", (user_id,)) if user_id else []
        return (safe_name(rows[0]["display_name"]) or safe_name(rows[0]["username"])) if rows else ""

    def role(self, artifact_id: str, user_id: str | None) -> str | None:
        if not user_id:
            return None
        rows = self._db.query("SELECT role FROM artifact_members WHERE artifact_id = ? AND user_id = ?",
                              (artifact_id, user_id))
        return str(rows[0]["role"]) if rows and rows[0]["role"] in ROLES else None

    def set(self, artifact_id: str, user_id: str, role: Any, by: str | None) -> dict[str, Any]:
        """Shares the artifact with an account (or changes his role). Never its owner, never an unknown account."""
        role = clean_role(role)
        record = self.store.get(artifact_id)
        if record is None:
            raise ArtifactInvalid(msg("Artifact not found"))
        user_id = str(user_id or "").strip()
        if not is_valid_id(user_id) or not self._db.query("SELECT 1 FROM users WHERE id = ?", (user_id,)):
            raise ArtifactInvalid(msg("This account does not exist"))
        if user_id == record.get("user_id"):
            raise ArtifactInvalid(msg("The owner of the artifact already has every right"))
        known = self._db.query("SELECT COUNT(*) AS n FROM artifact_members WHERE artifact_id = ?", (artifact_id,))[0]["n"]
        if known >= MAX_MEMBERS and self.role(artifact_id, user_id) is None:
            raise ArtifactInvalid(msg("An artifact is shared with at most {count} accounts", count=MAX_MEMBERS))
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO artifact_members (artifact_id, user_id, role, added_by, added_at) VALUES "
                         "(?, ?, ?, ?, ?) ON CONFLICT (artifact_id, user_id) DO UPDATE SET role = excluded.role",
                         (artifact_id, user_id, role, by, utc_now_iso()))
        return next(member for member in self.listing(artifact_id) if member["user_id"] == user_id)

    def remove(self, artifact_id: str, user_id: str) -> bool:
        with self._db.transaction() as conn:
            return conn.execute("DELETE FROM artifact_members WHERE artifact_id = ? AND user_id = ?",
                                (artifact_id, str(user_id or "")[:64])).rowcount > 0

    def listing(self, artifact_id: str) -> list[dict[str, Any]]:
        rows = self._db.query("SELECT m.user_id, m.role, m.added_at, u.display_name, u.username FROM artifact_members m "
                              "LEFT JOIN users u ON u.id = m.user_id WHERE m.artifact_id = ? ORDER BY m.added_at, "
                              "m.rowid", (artifact_id,))
        return [{"user_id": row["user_id"], "role": row["role"], "added_at": row["added_at"],
                 "display_name": safe_name(row["display_name"]) or safe_name(row["username"])} for row in rows]

    def candidates(self, owner_id: str | None) -> list[dict[str, Any]]:
        """The accounts the owner already knows (the owner, 2026-11-16: never the whole list of accounts): those he
        shared an artifact with, those who shared one with him, the members of his projects and of the projects he
        is in, those who commented on his artifacts or on whose artifacts he commented; by display name only."""
        rows = self._db.query(f"SELECT id, display_name, username FROM users WHERE id IS NOT ? AND id IN ({KNOWN}) "
                              "ORDER BY display_name COLLATE NOCASE LIMIT ?",
                              (owner_id, *([owner_id] * KNOWN.count("?")), MAX_LISTED))
        return [_person(row) for row in rows]

    def find(self, owner_id: str | None, name: Any) -> list[dict[str, Any]]:
        """The other accounts whose display name or username is EXACTLY `name` (case aside): nobody browses the list."""
        wanted = " ".join(str(name or "").split())[:100]
        if not wanted:
            return []
        rows = self._db.query("SELECT id, display_name, username FROM users WHERE id IS NOT ? AND (display_name = ? "
                              "COLLATE NOCASE OR username = ? COLLATE NOCASE) ORDER BY display_name COLLATE NOCASE "
                              "LIMIT 10", (owner_id, wanted, wanted))
        return [_person(row) for row in rows]

    def shared_with(self, user_id: str | None, kind: str | None = None, query: str | None = None,
                    limit: int = MAX_LISTED) -> list[dict[str, Any]]:
        """The artifacts other accounts shared with this one, the newest update first: each with his role, his own
        key as every address (never the owner's key or the share token)."""
        if not user_id:
            return []
        sql = ("SELECT a.id, m.role, m.added_at, u.display_name, u.username, p.pinned_at FROM artifact_members m "
               "JOIN artifacts a ON a.id = m.artifact_id LEFT JOIN users u ON u.id = a.user_id LEFT JOIN artifact_pins p "
               "ON p.artifact_id = a.id AND p.user_id = m.user_id WHERE m.user_id = ? AND a.user_id IS NOT ?")
        params: list[Any] = [user_id, user_id]
        if kind:
            sql, params = sql + " AND a.kind = ?", [*params, clean_kind(kind)]
        if query:
            sql += " AND (a.title LIKE ? ESCAPE '\\' OR a.description LIKE ? ESCAPE '\\')"
            params += [_pattern(query), _pattern(query)]
        sql += " ORDER BY a.updated_at DESC LIMIT ?"
        params.append(max(1, min(int(limit), MAX_LISTED)))
        found = []
        for row in self._db.query(sql, tuple(params)):
            record = self.store.get(row["id"])
            if record is None:
                continue
            owner = safe_name(row["display_name"]) or safe_name(row["username"])
            found.append({**member_item(self.store, record, user_id, row["role"], owner),
                          "seen_at": row["added_at"], "pinned": row["pinned_at"] is not None})
        return found


# The accounts an owner already knows (members.candidates): every "?" is the owner's id
KNOWN = " UNION ".join((
    "SELECT m.user_id FROM artifact_members m JOIN artifacts a ON a.id = m.artifact_id WHERE a.user_id IS ?",
    "SELECT a.user_id FROM artifacts a JOIN artifact_members m ON m.artifact_id = a.id WHERE m.user_id IS ?",
    "SELECT pm.user_id FROM project_members pm JOIN projects p ON p.id = pm.project_id WHERE p.user_id IS ?",
    "SELECT p.user_id FROM projects p JOIN project_members pm ON pm.project_id = p.id WHERE pm.user_id IS ?",
    "SELECT other.user_id FROM project_members mine JOIN project_members other ON other.project_id = mine.project_id "
    "WHERE mine.user_id IS ?",
    "SELECT c.author_id FROM artifact_comments c JOIN artifacts a ON a.id = c.artifact_id WHERE a.user_id IS ?",
    "SELECT a.user_id FROM artifacts a JOIN artifact_comments c ON c.artifact_id = a.id WHERE c.author_id IS ?"))


def _person(row: Any) -> dict[str, Any]:
    return {"user_id": row["id"], "display_name": safe_name(row["display_name"]) or safe_name(row["username"])}


def member_item(store: ArtifactStore, record: dict, user_id: str, role: str, owner_name: str) -> dict[str, Any]:
    """A row of the list for a member: his own key in every address."""
    link = serving.page_prefix(record["id"], store.view_key(record, member=user_id))
    return {"id": record["id"], "title": record["title"], "description": record["description"], "icon": record["icon"],
            "kind": record["kind"], "visibility": record["visibility"], "current_version": record["current_version"],
            "created_at": record["created_at"], "updated_at": record["updated_at"], "pinned": False,
            "url": link, "view_url": link, "frame_url": link, "share_url": "", "conversation_id": None,
            "capabilities": dict(record.get("capabilities") or {}), "owner_name": owner_name or "",
            "is_owner": False, "shared_with_me": True, "role": role, "folder": ""}
