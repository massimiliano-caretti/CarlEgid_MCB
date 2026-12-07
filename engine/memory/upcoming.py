"""
The "Upcoming" line of the time orientation (memory.upcoming_line): CarlEgid knows what is coming without being asked.

Audit 2026-10-30: the owner left for Italy on the 31st, the plan was in the memories and in a stale notepad, and the
assistant did not know it; calendar_events and scheduled_tasks were empty. Computed by code each turn, from the project
and user memories that write a date in the next UPCOMING_DAYS days and from the local calendar (CalDAV is a network
call, not made on every turn). Never in the stable prompt; absent when nothing is coming.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta

from engine.core.awareness.time_awareness import MONTHS, WEEKDAYS
from engine.memory.date_words import written_dates
from engine.memory.name_corrections import corrected, corrections_in
from engine.memory.turn_recall import written_anchor
from engine.core.service_views import ChatAgenda

logger = logging.getLogger(__name__)

UPCOMING_DAYS = 7
MAX_ITEMS = 5
MAX_PER_DAY = 2
MAX_ITEM_CHARS = 110
MAX_LINE_CHARS = 420
_WHY = re.compile(r"\b(?:Why|How to apply):.*", re.DOTALL)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")
_NAME = re.compile(r"\b[A-Z][^\W\d_]{3,}")
_CALENDAR_WORDS = set(MONTHS) | set(WEEKDAYS) | {"User"}


def _sentence_at(text: str, position: int) -> str:
    start = 0
    for mark in _SENTENCE_END.finditer(text):
        if mark.end() > position:
            return text[start:mark.start()]
        start = mark.end()
    return text[start:]


def _clipped(text: str) -> str:
    text = " ".join(text.split()).rstrip(" .;,")
    return text if len(text) <= MAX_ITEM_CHARS else f"{text[:MAX_ITEM_CHARS - 3].rstrip()}..."


def memory_items(memories: list[dict], today: date, days: int = UPCOMING_DAYS) -> list[tuple[date, str]]:
    """
    (day, what) of the memories that date something in the window, confirmed then newest first. Only a date after the
    memory was written is a plan: "ate humus on 2026-10-13", written that day, is a record of what happened.
    """
    last = today + timedelta(days=days)
    items = []
    ranked = sorted(memories, key=lambda m: (bool(m.get("confirmed", 1)), str(m.get("updated_at") or "")), reverse=True)
    for memory in ranked:
        if memory.get("type") not in ("project", "user"):
            continue
        anchor = written_anchor(memory)
        content = _WHY.sub("", str(memory.get("content") or "")).strip()
        description = str(memory.get("description") or "")
        dates = [(when, _sentence_at(content, at)) for when, at in written_dates(content, anchor)]
        dates += [(when, description) for when, _ in written_dates(description, anchor)]
        day_seen = set()
        for when, sentence in dates:
            if today <= when <= last and when > anchor and when not in day_seen:
                day_seen.add(when)
                label = "" if memory.get("confirmed", 1) else " (unconfirmed)"
                items.append((when, f"{_clipped(sentence)}{label}"))
    return items


def event_items(events: list[dict], today: date, days: int = UPCOMING_DAYS) -> list[tuple[date, str]]:
    from engine.assistant.scheduler.schedule_rules import parse_local_datetime

    items = []
    for event in events:
        start = parse_local_datetime(str(event.get("start_at") or ""))
        place = f" @ {event['location']}" if event.get("location") else ""
        if today <= start.date() <= today + timedelta(days=days):
            hour = f"{start:%H:%M} " if (start.hour or start.minute) else ""
            items.append((start.date(), _clipped(f"{hour}{event.get('title')}{place}")))
    return items


def _day(day: date, today: date) -> str:
    """"Mon 23 Nov" -- "lun 23 nov" in an Italian turn (calendar_names.dates_in: the turn note's line in its language)."""
    from engine.core.awareness.calendar_names import month_name, weekday_short

    name = f"{weekday_short(day)} {day.day} {month_name(day)[:3]}"
    return f"{name} (today)" if day == today else f"{name} (tomorrow)" if day == today + timedelta(days=1) else name


def _names(text: str) -> set[str]:
    return set(_NAME.findall(text)) - _CALENDAR_WORDS


def _same_plan(one: str, other: str) -> bool:
    """Two memories of one trip, maybe in two languages: they name the same places."""
    return len(_names(one) & _names(other)) >= 2


def upcoming_line(events: list[tuple[date, str]], memories: list[tuple[date, str]], today: date) -> str:
    """One line, soonest first, the calendar before the memories of a day ("" when nothing is coming)."""
    per_day: dict[date, int] = {}
    chosen = []
    for when, what in events + memories:
        if per_day.get(when, 0) < MAX_PER_DAY and not any(day == when and _same_plan(what, other)
                                                          for day, other in chosen):
            per_day[when] = per_day.get(when, 0) + 1
            chosen.append((when, what))
    if not chosen:
        return ""
    order = sorted(enumerate(chosen), key=lambda item: (item[1][0], item[0]))[:MAX_ITEMS]
    line = f"- Upcoming (next {UPCOMING_DAYS} days): "
    parts = [f"{_day(when, today)}: {what}" for _, (when, what) in order]
    return f"{line}{' | '.join(parts)}"[:MAX_LINE_CHARS].rstrip()


def for_turn(services: ChatAgenda, request, now: datetime | None = None) -> str:
    """The line of this turn ("" when off, without memory, or nothing is coming). Never raises."""
    settings = services.settings.memory
    if not getattr(settings, "upcoming_line", True) or not request.use_memory or request.freeze_memory:
        return ""
    try:
        moment = now or datetime.now().astimezone()
        today = moment.date()
        stored = services.long_term_memory.dated_memories(request.user_id)
        last = moment.replace(hour=23, minute=59) + timedelta(days=UPCOMING_DAYS)
        first = moment.replace(hour=0, minute=0)
        line = upcoming_line(event_items(services.calendar.list_events(request.user_id, first, last), today),
                             memory_items(stored, today), today)
        names = corrections_in(stored) if getattr(settings, "name_corrections", True) else {}
        return corrected(line, names)
    except Exception as exc:              # a help: the turn goes on without it
        logger.warning("Upcoming line skipped: %s", exc)
        return ""


__all__ = ["event_items", "for_turn", "memory_items", "upcoming_line"]
