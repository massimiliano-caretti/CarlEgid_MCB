from __future__ import annotations

from notesapi.serializers import note_to_json
from notesapi.storage import NoteStorage

storage = NoteStorage()

DEFAULT_PER_PAGE = 20
MAX_PER_PAGE = 100


def _positive_int(query: dict[str, str], name: str, default: int, maximum: int | None = None) -> int:
    raw = query.get(name)
    if raw is None or raw == "":
        return default
    if not str(raw).isdigit() or int(raw) < 1:
        raise ValueError(f"{name} must be a positive integer")
    value = int(raw)
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be at most {maximum}")
    return value


def handle_list(query: dict[str, str]) -> tuple[int, dict]:
    try:
        page = _positive_int(query, "page", 1)
        per_page = _positive_int(query, "per_page", DEFAULT_PER_PAGE, MAX_PER_PAGE)
    except ValueError as exc:
        return 400, {"error": str(exc)}
    notes = storage.all()
    tag = query.get("tag")
    if tag:
        notes = [n for n in notes if tag in n.tags]
    total = len(notes)
    start = (page - 1) * per_page
    return 200, {"items": [note_to_json(n) for n in notes[start:start + per_page]], "page": page,
                 "per_page": per_page, "total": total, "pages": -(-total // per_page)}


def handle_create(body: dict) -> tuple[int, dict]:
    title = str(body.get("title") or "").strip()
    if not title:
        return 400, {"error": "title is required"}
    tags = body.get("tags") or []
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        return 400, {"error": "tags must be a list of strings"}
    note = storage.create(title, str(body.get("body") or ""), tags)
    return 201, note_to_json(note)
