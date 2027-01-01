"""Note storage (shared with the sync service: do not change its interface)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Note:
    id: int
    title: str
    body: str = ""
    tags: list[str] = field(default_factory=list)


class NoteStorage:
    def __init__(self) -> None:
        self._notes: dict[int, Note] = {}
        self._next_id = 1

    def create(self, title: str, body: str = "", tags: list[str] | None = None) -> Note:
        note = Note(self._next_id, title, body, list(tags or []))
        self._notes[note.id] = note
        self._next_id += 1
        return note

    def all(self) -> list[Note]:
        return [self._notes[key] for key in sorted(self._notes)]
