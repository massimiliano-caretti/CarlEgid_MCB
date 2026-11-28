"""
The kept versions of the edited skills (table skill_versions, main migration step 23): before a save or a restore
changes a skill, the state it replaces is stored here, so no edit is ever lost. One key per skill:
"learned:<skill id>" or "file:<resolved SKILL.md path>". A learned skill's row keeps its fields; a file's row keeps
its whole text too (what a restore writes back). Rows are never deleted by the editor.
"""

from __future__ import annotations

from typing import Any

from engine.core.ids import new_id, utc_now_iso

KIND_LEARNED, KIND_FILE = "learned", "file"
REASON_EDIT, REASON_RESTORE = "edit", "restore"
COLUMNS = ("id", "skill_key", "user_id", "kind", "path", "name", "description", "when_to_use", "body", "language",
           "text", "reason", "actor", "replaced_at")


def learned_key(skill_id: str) -> str:
    return f"{KIND_LEARNED}:{skill_id}"


def file_key(path: str) -> str:
    return f"{KIND_FILE}:{path}"


def _public(row: Any) -> dict[str, Any]:
    data = {key: row[key] for key in COLUMNS}
    data["trigger"] = data.pop("when_to_use")
    return data


class SkillVersions:
    """The versions of the edited skills, over the main database (stateless: made per request)."""

    def __init__(self, database):
        self._db = database

    def record(self, key: str, state: dict[str, Any], *, user_id: str | None, reason: str, actor: str = "") -> bool:
        """Keeps `state` (the skill as it is before the change); a state equal to the last kept one is not kept twice."""
        fields = (state.get("name") or "", state.get("description") or "", state.get("trigger") or "",
                  state.get("body") or "", state.get("text") or "")
        last = self._db.query("SELECT name, description, when_to_use, body, text FROM skill_versions WHERE skill_key = ? "
                              "ORDER BY replaced_at DESC, rowid DESC LIMIT 1", (key,))
        if last and tuple(last[0]) == fields:
            return False
        kind = key.partition(":")[0]
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO skill_versions (id, skill_key, user_id, kind, path, name, description, when_to_use, "
                         "body, language, text, reason, actor, replaced_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (new_id(), key, user_id, kind, state.get("path") or "", *fields[:4],
                          state.get("language") or "", fields[4], reason, actor, utc_now_iso()))
        return True

    def list(self, key: str) -> list[dict[str, Any]]:
        """Every kept version of the skill, newest first (the caller checked whose skill it is)."""
        rows = self._db.query("SELECT * FROM skill_versions WHERE skill_key = ? ORDER BY replaced_at DESC, rowid DESC",
                              (key,))
        return [_public(row) for row in rows]

    def get(self, key: str, version_id: str) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM skill_versions WHERE skill_key = ? AND id = ?", (key, version_id))
        return _public(rows[0]) if rows else None
