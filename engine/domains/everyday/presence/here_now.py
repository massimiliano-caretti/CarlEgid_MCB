"""
"Here and now": a short note of the moment, built WITHOUT the model from CarlEgid's own data.

build(services, user_id, ...) collects, each from a provider that never contacts the network and never fails the
turn (a provider error is logged and skipped):
  - the part of the day ("Saturday evening"; the time itself is already in the time orientation of every turn);
  - the commitments of the next presence.lookahead_hours from the local calendar (CalDAV is NOT called here: the
    note is built before the first request and must not wait on a server);
  - the reminders due in that window (scheduled tasks of kind "reminder");
  - the work running for the user (batch jobs);
  - today's talk from the diary (presence.diary): exchanges, people named, promises CarlEgid made;
  - the camera watches running (presence.camera_watch_note, off by default): cameras, end time, motion snapshots;
  - the home as last read from Home Assistant (presence.home_state_note, off by default; home_state.py): only with a
    model that runs here or on the home network, never a new read;
  - extra providers registered by other features (register_provider: who is speaking, what the camera sees) when
    they hold a CACHED state; none is registered by default.

note(...) adds the understanding cues of the message (pragmatics.py, presence.understanding_cues), the reflection
wording (reflection.py), the style cues (tone.py, presence.tone_from_text, opt-in) and, in voice turns, the rhythm of
spoken conversation. The chat runner puts the note in the TURN NOTE (never the stable prompt), computed once before
the first request: byte-identical for every request of the turn. presence.here_and_now "off" (default) = no note.
"""

from __future__ import annotations

import logging
import sys
import time
from datetime import datetime, timedelta
from typing import Any, Callable

from engine.core.awareness.calendar_names import weekday_name
from engine.core.awareness.time_awareness import local_now, parse_iso_to_local, part_of_day
from engine.core.service_views import Presence, Scheduling, SettingsView

logger = logging.getLogger(__name__)

TITLE = "## Here and now (from CarlEgid's own data, no model)"
MAX_ITEMS = 5
OFF, VOICE, CONVERSATION = "off", "voice", "conversation"
VOICE_RHYTHM = ("- Spoken conversation: answer in one to three short sentences, the essential first; a short "
                "acknowledgement (\"mm, got it\") is fine; no lists or tables; the user can interrupt at any time.")
HONESTY = "- You are an AI: never claim feelings or a body; be warm without pretending."

# Extra providers: (services, user_id, now) -> lines; registered by features that keep a cached state
Provider = Callable[[Any, "str | None", datetime], list[str]]
_providers: dict[str, Provider] = {}


def register_provider(name: str, provider: Provider) -> None:
    _providers[name] = provider


def unregister_provider(name: str) -> None:
    _providers.pop(name, None)


def settings_of(services: SettingsView):
    from engine.core.settings import PresenceSettings

    return getattr(getattr(services, "settings", None), "presence", None) or PresenceSettings()


def mode(services: SettingsView) -> str:
    value = str(getattr(settings_of(services), "here_and_now", OFF) or OFF).strip().lower()
    return value if value in (VOICE, CONVERSATION) else OFF


def applies(services: SettingsView, coding: bool, voice: bool, restricted: bool, plan: bool = False) -> bool:
    """The note joins this turn: on, an owner turn, not coding / planning, and a voice turn in "voice" mode."""
    chosen = mode(services)
    if chosen == OFF or coding or restricted or plan:
        return False
    return chosen == CONVERSATION or bool(voice)


def _in(moment: datetime, now: datetime) -> str:
    minutes = int((moment - now).total_seconds() // 60)
    if minutes < 0:
        return "now"
    if minutes < 60:
        return f"in {minutes} min"
    return f"in {minutes // 60} h {minutes % 60:02d} min" if minutes % 60 else f"in {minutes // 60} h"


def _calendar(services: Scheduling, user_id: str | None, now: datetime, until: datetime) -> list[str]:
    from engine.assistant.scheduler.schedule_rules import parse_local_datetime

    calendar = getattr(services, "calendar", None)
    if calendar is None:
        return []
    items = []
    for event in calendar.list_events(user_id, now, until)[:MAX_ITEMS]:
        start = parse_local_datetime(event["start_at"])
        where = f", {event['location']}" if event.get("location") else ""
        items.append(f"{start:%H:%M} {event['title']}{where} ({_in(start, now)})")
    return [f"- Next commitments: {'; '.join(items)}"] if items else []


def _reminders(services: Scheduling, user_id: str | None, now: datetime, until: datetime) -> list[str]:
    scheduler = getattr(services, "scheduler", None)
    tasks = getattr(scheduler, "tasks", None)
    if tasks is None:
        return []
    items = []
    for task in tasks.list(user_id):
        moment = parse_iso_to_local(task.get("next_run_at"))
        if task.get("kind") == "reminder" and task.get("enabled") and moment is not None and now <= moment <= until:
            items.append((moment, f"{moment:%H:%M} {task['title']} ({_in(moment, now)})"))
    items.sort()
    return [f"- Reminders due: {'; '.join(text for _, text in items[:MAX_ITEMS])}"] if items else []


def _running(services: Presence, user_id: str | None, now: datetime, until: datetime) -> list[str]:
    jobs = getattr(getattr(services, "batch_jobs", None), "store", None)
    if jobs is None:
        return []
    running = [job for job in jobs.list(user_id) if job.get("status") in ("waiting", "running")]
    if not running:
        return []
    names = [f"{job.get('title') or job.get('preset') or 'batch job'} ({job.get('status')})" for job in running]
    return [f"- Work running for the user: {'; '.join(names[:MAX_ITEMS])}"]


def _today(services: Presence, user_id: str | None, now: datetime, until: datetime) -> list[str]:
    from engine.domains.everyday.presence.diary import diary_store

    if not getattr(settings_of(services), "diary", False):
        return []
    summary = diary_store(services).summary(user_id, now.date())
    if not summary["exchanges"]:
        return []
    parts = [f"{summary['exchanges']} exchanges since {summary['first'][11:16]}"]
    if summary["people"]:
        parts.append("people named: " + ", ".join(summary["people"][:6]))
    lines = [f"- Today so far: {'; '.join(parts)}"]
    promised = [p["text"] for p in summary["promises"] if p.get("who") == "assistant"][-3:]
    if promised:
        lines.append("- You promised today: " + " | ".join(promised))
    return lines


WATCH_MODULE = "engine.domains.everyday.cameras.watch"


def _camera_watch(services: Presence, user_id: str | None, now: datetime, until: datetime) -> list[str]:
    """
    The camera watches running now (presence.camera_watch_note, owner only): their cameras, end time, motion snapshots
    and how long ago the last one was. Read from the watches CarlEgid keeps in memory (cameras/watch.py): no camera is
    contacted, and nothing is imported when no watch ever ran in this process.
    """
    if user_id is not None or not getattr(settings_of(services), "camera_watch_note", False):
        return []
    watch_module = sys.modules.get(WATCH_MODULE)
    if watch_module is None:
        return []
    lines, clock = [], time.monotonic()
    for watch in list(watch_module.WATCHES.values()):
        if watch.stopped or watch.task is None or watch.task.done():
            continue
        cameras = ", ".join(watch.names.get(c, c) for c in watch.cameras if c not in watch.dropped) or "none left"
        line = f"- Camera watch running: {cameras} until {watch.until.astimezone(now.tzinfo):%H:%M}; " \
               f"{watch.captures} motion snapshot{'' if watch.captures == 1 else 's'} so far"
        latest = max((t for times in watch.recent.values() for t in times), default=None)
        if latest is not None:
            line += f", the last {int((clock - latest) // 60)} min ago"
        lines.append(line + " (camera_analyze describes them when asked)")
    return lines[:MAX_ITEMS]


BUILT_IN: tuple[tuple[str, Callable], ...] = (("calendar", _calendar), ("reminders", _reminders),
                                              ("running", _running), ("today", _today),
                                              ("camera_watch", _camera_watch))


def situation(services: Presence, user_id: str | None, now: datetime | None = None, model: Any = None) -> list[str]:
    """The lines of the moment (each provider skipped on error); `model`: the turn's model (its name or info)."""
    now = now or local_now()
    hours = float(getattr(settings_of(services), "lookahead_hours", 12) or 12)
    until = now + timedelta(hours=max(hours, 0.5))
    lines = [f"- Moment: {weekday_name(now)} {part_of_day(now)}"]       # the weekday in the turn's language
    for name, provider in BUILT_IN:
        try:
            lines += provider(services, user_id, now, until)
        except Exception as exc:                       # a help: never a reason to fail the turn
            logger.info("Here-and-now provider %s skipped: %s", name, exc)
    try:
        from engine.domains.everyday.presence import home_state

        lines += home_state.lines(services, settings_of(services), user_id, model)
    except Exception as exc:
        logger.info("Here-and-now provider home_state skipped: %s", exc)
    for name, provider in list(_providers.items()):
        try:
            lines += [line if line.startswith("- ") else f"- {line}" for line in provider(services, user_id, now)]
        except Exception as exc:
            logger.info("Here-and-now provider %s skipped: %s", name, exc)
    return lines


def note(services: Presence, user_id: str | None, user_text: str = "", voice: bool = False,
         now: datetime | None = None, self_active: bool = False, conversation: str | None = None,
         model: Any = None) -> str:
    """
    The whole "here and now" section of a turn (see the module docstring). With `self_active` (the turn's self_note
    flag) the HONESTY line is left out. R29.1-R29.4
    (presence.irony_context, off: as before): the fixed irony cue becomes one reading from its context.
    """
    from engine.domains.everyday.presence import irony_context, pragmatics, reflection, tone
    from engine.domains.everyday.presence.diary import diary_store

    now = now or local_now()
    settings = settings_of(services)
    lines = situation(services, user_id, now, model)
    if getattr(settings, "understanding_cues", True) and user_text.strip():
        topics = diary_store(services).recent_topics(user_id, now.date()) if getattr(settings, "diary", False) else []
        analysis = irony_context.revised(services, pragmatics.analyse(user_text, topics), user_id, conversation,
                                         user_text, now)
        cue_lines = pragmatics.note_lines(analysis)
        if cue_lines:
            lines.append("- How to read this message (rules, not certain):")
            lines += [f"  {line}" for line in cue_lines]
        lines.append(f"- Before answering: {reflection.pre_answer(analysis).wording}")
    if getattr(settings, "tone_from_text", False) and user_text.strip():
        lines += tone.note_lines(tone.text_cues(user_text, now))
    if voice:
        lines.append(VOICE_RHYTHM)
    if not self_active:
        lines.append(HONESTY)
    return TITLE + "\n" + "\n".join(lines)


def for_turn(services: Presence, request: Any, user_text: str, coding: bool, plan: bool, self_active: bool = False,
             model: Any = None) -> str:
    """The note of a turn, or "" (off, coding, planning, a network user, or "voice" mode in a typed turn); `model`:
    the turn's model info (the home's state is named only to a model that runs here)."""
    voice = bool(getattr(request, "voice_mode", False))
    if not applies(services, coding, voice, bool(getattr(request, "restricted", False)), plan):
        return ""
    try:
        return note(services, getattr(request, "user_id", None), user_text, voice, self_active=self_active,
                    conversation=getattr(request, "conversation_id", None), model=model)
    except Exception as exc:                           # the note is a help: never a reason to fail the turn
        logger.warning("Here-and-now note not built: %s", exc)
        return ""


# --------------------------------------------------------------------------- #
# Files: calendar .ics and contacts .vcf (the existing readers of engine/formats/pim)
# --------------------------------------------------------------------------- #

def _local(value: Any) -> datetime | None:
    from datetime import date

    if isinstance(value, datetime):
        return value.astimezone()                       # a naive time is local time
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day).astimezone()
    return None


def ics_upcoming(path: Any, now: datetime, until: datetime, limit: int = MAX_ITEMS * 4) -> list[dict]:
    """Events of an .ics file starting in [now, until], recurring ones through their rule (dateutil, bounded)."""
    from engine.formats.pim.ics import read_calendar

    items, _info = read_calendar(path)
    found = []
    for item in items:
        if item.kind != "event":
            continue
        start = _local(item.start)
        if start is None:
            continue
        if item.rrule:
            try:
                from dateutil.rrule import rrulestr
                from icalendar import vRecur

                base = item.start if isinstance(item.start, datetime) else start.replace(tzinfo=None)
                rule = rrulestr(vRecur(item.rrule).to_ical().decode(), dtstart=base)
                probe = now if base.tzinfo else now.replace(tzinfo=None)
                following = rule.after(probe, inc=True)
                start = _local(following) if following is not None else None
            except (ImportError, ValueError, TypeError):
                start = None
        if start is not None and now <= start <= until:
            found.append({"start": start.isoformat(timespec="minutes"), "title": item.summary,
                          "location": item.location, "all_day": item.all_day, "in": _in(start, now)})
    return sorted(found, key=lambda event: event["start"])[:limit]


def vcf_names(path: Any) -> list[str]:
    from engine.formats.pim.vcard import read_vcards

    return [name for name in (contact.name for contact in read_vcards(path)) if name][:2000]
