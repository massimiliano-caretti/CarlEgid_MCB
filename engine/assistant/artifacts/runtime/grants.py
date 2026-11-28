"""
"Always allow" per artifact (the owner, 2026-11-16; Settings > Artifacts): the capabilities a page asks for that the
viewer allows for good, listed in Settings and revocable there.

A page whose code is not CarlEgid's own (the kinds in ASKING: a page or a React app, written by a model or pasted by
someone) asks its viewer before its first use of a GATED capability in each opening: "Allow" (this time), "Always
allow" (kept here, per artifact and account) or no (the call is refused). CarlEgid's own kinds (a deck's image
uploads, a dashboard's data, a voice's speech) never ask: their page code is CarlEgid's. The question is the
interface's (artifact_consent.js); the engine keeps the grants and still checks every call against the declaration
and the viewer's access (access.py), whatever was allowed. ask and connectors keep the owner's own decision
(ask.py, connectors.py), shown in the same Settings list.

    grants = Grants(database)
    grants.always(artifact_id, user_id)            # {"db", "files"}
    grants.set(artifact_id, user_id, "db", True)   # always allow / False: revoke
    grants.listing(user_id)                        # [{artifact_id, title, kind, capability, granted_at}]
    asking(opened, always)                         # the declared gated capabilities still asked for
"""

from __future__ import annotations

from typing import Any

from engine.assistant.artifacts.runtime import CHAT_FILES, COMMENTS, DB, FILES, SPEECH
from engine.assistant.artifacts.runtime.access import Opened, RuntimeRefused
from engine.core.i18n import msg
from engine.core.ids import utc_now_iso
from engine.storage.database import Database

GATED = (DB, COMMENTS, FILES, CHAT_FILES, SPEECH)
ASKING = frozenset({"page", "react"})
MAX_LISTED = 500


def _key(user_id: str | None) -> str:
    return user_id or ""


class Grants:
    def __init__(self, database: Database):
        self._db = database

    def always(self, artifact_id: str, user_id: str | None) -> set[str]:
        rows = self._db.query("SELECT capability FROM artifact_grants WHERE artifact_id = ? AND user_id = ?",
                              (artifact_id, _key(user_id)))
        return {row["capability"] for row in rows}

    def set(self, artifact_id: str, user_id: str | None, capability: str, allowed: bool) -> set[str]:
        if capability not in GATED:
            raise RuntimeRefused(400, msg("Unknown capability: {name}", name=str(capability)[:40]))
        with self._db.transaction() as connection:
            if allowed:
                connection.execute("INSERT OR REPLACE INTO artifact_grants (artifact_id, user_id, capability, granted_at) "
                                   "VALUES (?, ?, ?, ?)", (artifact_id, _key(user_id), capability, utc_now_iso()))
            else:
                connection.execute("DELETE FROM artifact_grants WHERE artifact_id = ? AND user_id = ? AND capability = ?",
                                   (artifact_id, _key(user_id), capability))
        return self.always(artifact_id, user_id)

    def listing(self, user_id: str | None) -> list[dict[str, Any]]:
        rows = self._db.query("SELECT g.artifact_id, g.capability, g.granted_at, a.title, a.kind FROM artifact_grants g "
                              "JOIN artifacts a ON a.id = g.artifact_id WHERE g.user_id = ? ORDER BY a.title COLLATE NOCASE, "
                              "g.capability LIMIT ?", (_key(user_id), MAX_LISTED))
        return [{"artifact_id": row["artifact_id"], "title": row["title"], "kind": row["kind"],
                 "capability": row["capability"], "granted_at": row["granted_at"]} for row in rows]


def asking(opened: Opened, always: set[str]) -> list[str]:
    """The declared gated capabilities the viewer is asked for before their first use (none for CarlEgid's kinds)."""
    if str(opened.artifact.get("kind") or "page") not in ASKING:
        return []
    return [name for name in GATED if name in opened.declared and name not in always]


__all__ = ["ASKING", "GATED", "Grants", "asking"]
