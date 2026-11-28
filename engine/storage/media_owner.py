"""
Whose a chat is, for media_home when only its id is known (a route, a job, a deletion): CarlEgid's for a chat of its
own chat space, the person's for a chat of hers; a chat of the default space (every chat of before the chat spaces)
is the person of its account (persons.speaker_of: her account's own, else the reference person), as its turns are.
None when the chat is not found (the work running now decides).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from engine.core import persons
from engine.storage import media_home, space_ids, space_routing


def lookup(database: Any, data_dir: Path) -> Callable[[str], str | None]:
    def owner(conversation_id: str) -> str | None:
        space = space_routing.space_of_chat(database, conversation_id)
        if space:
            kind, key = space_ids.parse(space)
            return media_home.SYSTEM if kind == space_ids.SYSTEM else key
        default = database.default if space_routing.routed(database) else database
        rows = default.query("SELECT user_id FROM conversations WHERE id = ?", (conversation_id,))
        return persons.speaker_of(Path(data_dir), rows[0]["user_id"]) if rows else None
    return owner


__all__ = ["lookup"]
