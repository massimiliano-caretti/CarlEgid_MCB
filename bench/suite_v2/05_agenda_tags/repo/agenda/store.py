from __future__ import annotations

from datetime import datetime

from agenda.models import Event


class EventStore:
    def __init__(self) -> None:
        self._events: dict[int, Event] = {}
        self._next = 1

    def add(self, title: str, start: datetime, duration_min: int = 60) -> Event:
        if not title.strip():
            raise ValueError("title required")
        event = Event(self._next, title.strip(), start, duration_min)
        self._events[event.id] = event
        self._next += 1
        return event

    def remove(self, event_id: int) -> None:
        del self._events[event_id]

    def all(self) -> list[Event]:
        return sorted(self._events.values(), key=lambda e: (e.start, e.id))
