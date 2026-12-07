"""
Whose a chat is, for media_home when only its id is known (a route, a job, a deletion): the legacy profile of its
account (persons.speaker_of: the account's own, else the reference profile), as its turns are. None when the chat is not
found (the work running now decides).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from engine.core import persons


def lookup(database: Any, data_dir: Path) -> Callable[[str], str | None]:
    def owner(conversation_id: str) -> str | None:
        rows = database.query("SELECT user_id FROM conversations WHERE id = ?", (conversation_id,))
        return persons.speaker_of(Path(data_dir), rows[0]["user_id"]) if rows else None
    return owner


__all__ = ["lookup"]
