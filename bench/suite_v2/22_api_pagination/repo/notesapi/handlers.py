from __future__ import annotations

from notesapi.serializers import note_to_json
from notesapi.storage import NoteStorage

storage = NoteStorage()


def handle_list(query: dict[str, str]) -> tuple[int, dict]:
    notes = storage.all()
    tag = query.get("tag")
    if tag:
        notes = [n for n in notes if tag in n.tags]
    return 200, {"items": [note_to_json(n) for n in notes]}


def handle_create(body: dict) -> tuple[int, dict]:
    title = str(body.get("title") or "").strip()
    if not title:
        return 400, {"error": "title is required"}
    tags = body.get("tags") or []
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        return 400, {"error": "tags must be a list of strings"}
    note = storage.create(title, str(body.get("body") or ""), tags)
    return 201, note_to_json(note)
