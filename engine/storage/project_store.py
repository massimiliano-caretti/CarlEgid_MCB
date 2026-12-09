"""
Projects (like Claude's Projects): folders of chats with their own instructions and,
optionally, an associated indexed documents folder.
"""

from __future__ import annotations

from typing import Any

from engine.core.i18n import msg
from engine.core.ids import new_id, utc_now_iso
from engine.storage.database import Database


class ProjectStore:
    def __init__(self, database: Database):
        self._db = database

    def create(self, user_id: str | None, name: str, instructions: str = "") -> dict[str, Any]:
        if not name.strip():
            raise ValueError(msg("The project must have a name"))
        project_id, now = new_id(), utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO projects (id, user_id, name, instructions, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                         (project_id, user_id, name.strip()[:80], instructions, now, now))
        return self.get(project_id)

    def get(self, project_id: str | None) -> dict[str, Any] | None:
        if not project_id:
            return None
        rows = self._db.query("SELECT * FROM projects WHERE id = ?", (project_id,))
        return dict(rows[0]) if rows else None

    def list(self, user_id: str | None) -> list[dict[str, Any]]:
        """Projects of the user plus the ones shared with them (marked shared=True, with the owner's name)."""
        rows = self._db.query(
            """SELECT p.*, (SELECT COUNT(*) FROM conversations c WHERE c.project_id = p.id) AS chat_count,
                      (SELECT COUNT(*) FROM project_members m WHERE m.project_id = p.id) AS member_count,
                      0 AS shared, NULL AS owner_name
               FROM projects p WHERE p.user_id IS ?
               UNION ALL
               SELECT p.*, (SELECT COUNT(*) FROM conversations c WHERE c.project_id = p.id) AS chat_count,
                      (SELECT COUNT(*) FROM project_members m WHERE m.project_id = p.id) AS member_count,
                      1 AS shared, u.display_name AS owner_name
               FROM projects p JOIN project_members pm ON pm.project_id = p.id LEFT JOIN users u ON u.id = p.user_id
               WHERE pm.user_id = ?
               ORDER BY updated_at DESC""", (user_id, user_id))
        return [{**dict(r), "shared": bool(r["shared"])} for r in rows]

    # ------------------------------------------------------------------ #
    # Sharing with other users
    # ------------------------------------------------------------------ #

    def members(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._db.query(
            """SELECT u.id, u.username, u.display_name, m.added_at FROM project_members m JOIN users u ON u.id = m.user_id
               WHERE m.project_id = ? ORDER BY u.username""", (project_id,))
        return [dict(r) for r in rows]

    def add_member(self, project_id: str, user_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO project_members (project_id, user_id, added_at) VALUES (?, ?, ?)",
                         (project_id, user_id, utc_now_iso()))

    def remove_member(self, project_id: str, user_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM project_members WHERE project_id = ? AND user_id = ?", (project_id, user_id))

    def is_member(self, project_id: str | None, user_id: str | None) -> bool:
        if not project_id or not user_id:
            return False
        return bool(self._db.query("SELECT 1 FROM project_members WHERE project_id = ? AND user_id = ?", (project_id, user_id)))

    def can_use(self, project: dict[str, Any] | None, user_id: str | None) -> bool:
        """The owner and the members can open the project and create chats in it."""
        return bool(project) and (project["user_id"] == user_id or self.is_member(project["id"], user_id))

    def update(self, project_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {k: v for k, v in fields.items() if k in {"name", "instructions", "knowledge_source_id", "folder", "hooks",
                                                                 "verification_level", "tool_preset", "toolbox",
                                                                 "never_leaves"}
                   and v is not None}
        if "never_leaves" in allowed:
            allowed["never_leaves"] = int(bool(allowed["never_leaves"]))   # "never leaves this computer" (PC-2.1)
        for key in ("folder", "tool_preset", "toolbox"):
            if allowed.get(key) == "":
                allowed[key] = None                        # "" = none (no code folder, no preset, no toolbox)
        if allowed:
            assignments = ", ".join(f"{k} = ?" for k in allowed)
            with self._db.transaction() as conn:
                conn.execute(f"UPDATE projects SET {assignments}, updated_at = ? WHERE id = ?", (*allowed.values(), utc_now_iso(), project_id))
        return self.get(project_id)

    def delete(self, project_id: str) -> None:
        """Deletes the project; its chats remain and go back to the normal history."""
        with self._db.transaction() as conn:
            conn.execute("UPDATE conversations SET project_id = NULL WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
