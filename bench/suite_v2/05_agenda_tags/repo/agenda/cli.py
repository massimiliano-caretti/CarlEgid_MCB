from __future__ import annotations

from typing import Iterable

from agenda.models import Event


def format_event(event: Event) -> str:
    return f"{event.start:%Y-%m-%d %H:%M}-{event.end:%H:%M}  {event.title}"


def format_events(events: Iterable[Event]) -> str:
    lines = [format_event(e) for e in events]
    return "\n".join(lines) if lines else "(nessun evento)"
