from __future__ import annotations

from notesapi.storage import Note


def note_to_json(note: Note) -> dict:
    return {"id": note.id, "title": note.title, "body": note.body, "tags": list(note.tags)}
