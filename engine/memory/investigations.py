"""
The investigation notebooks, one per chat (agent.investigation; engine/agents/modes/investigation.py is the record).

Not in the working memory: that one goes stale after three messages of the person and is rewritten by the model. Here
a row outlives both, and only the investigation tool and the /investigate command write it. `suggested` remembers that
the chat was offered the mode once, with or without a notebook (no notebook: an empty one).
"""

from __future__ import annotations

from engine.agents.modes.investigation import Notebook
from engine.core.ids import utc_now_iso
from engine.storage.database import Database


class Investigations:
    def __init__(self, database: Database):
        self._db = database

    def get(self, conversation_id: str) -> Notebook | None:
        rows = self._db.query("SELECT notebook FROM investigations WHERE conversation_id = ?", (conversation_id,))
        return Notebook.from_json(rows[0]["notebook"]) if rows and rows[0]["notebook"] else None

    def save(self, conversation_id: str, notebook: Notebook) -> None:
        with self._db.transaction() as connection:
            connection.execute(
                "INSERT INTO investigations (conversation_id, notebook, updated_at) VALUES (?, ?, ?) ON CONFLICT"
                "(conversation_id) DO UPDATE SET notebook = excluded.notebook, updated_at = excluded.updated_at",
                (conversation_id, notebook.to_json(), utc_now_iso()))

    def suggest_once(self, conversation_id: str) -> bool:
        """True the first time only: the caller shows the suggestion."""
        rows = self._db.query("SELECT suggested FROM investigations WHERE conversation_id = ?", (conversation_id,))
        if rows and rows[0]["suggested"]:
            return False
        with self._db.transaction() as connection:
            connection.execute(
                "INSERT INTO investigations (conversation_id, notebook, suggested, updated_at) VALUES (?, '', 1, ?) "
                "ON CONFLICT(conversation_id) DO UPDATE SET suggested = 1", (conversation_id, utc_now_iso()))
        return True
