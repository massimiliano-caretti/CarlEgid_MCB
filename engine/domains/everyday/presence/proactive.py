"""
The light background side of Presence (no model): the diary after each turn, speaking up at the right moment, and
the consolidation of past days while the computer is idle.

after_turn(services, request, ...) (called by the chat runner after the answer of an owner's non-coding turn):
  records the exchange in the diary (presence.diary) with the people, promises and stated preferences found by rules,
  and the time of the user's last activity (the "pause" of proactive messages).

tick(services) (a system job of the scheduler, every TICK_S; returns at once when both features are off):
  - proactive messages (presence.proactive): a calendar event starting within presence.proactive_lead_minutes that
    has no reminder of its own -> one notification ("Dentist in 10 minutes"), only in a PAUSE (no turn running for
    that user and no message for presence.proactive_quiet_s), at most one per presence.proactive_min_gap_minutes,
    each event announced once. The existing reminders, to-do reminders and briefing cards keep doing their own job.
  - consolidation (presence.diary + presence.consolidate): when NO turn is running at all, each past day not yet
    consolidated turns the preferences / corrections the user stated into PROPOSALS (Save / Edit / Dismiss in the
    memory panel, engine/memory/proposals.py): an inferred fact becomes a memory only after the user's OK.

State (announced events, last message, last activity) in <data_dir>/presence/state.json.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.core.awareness.time_awareness import local_now
from engine.core.service_views import Presence, PresenceMemory, Scheduling, SettingsView

logger = logging.getLogger(__name__)

TICK_S = 60
MAX_ANNOUNCED = 200
PROPOSAL_SECTION = "presence"
PROACTIVE_USERS: tuple = (None,)        # the person at this computer (user_id None)


class PresenceState:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def user(self, key: str) -> dict:
        return dict(self._read().get(key) or {})

    def change(self, key: str, **fields: Any) -> dict:
        with self._lock:
            data = self._read()
            entry = {**(data.get(key) or {}), **fields}
            if "announced" in entry:
                entry["announced"] = list(entry["announced"])[-MAX_ANNOUNCED:]
            data[key] = entry
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(data, indent=1), encoding="utf-8")
            temporary.replace(self.path)
            return entry


def presence_state(services: Presence) -> PresenceState:
    state = getattr(services, "presence_state", None)
    if state is None:
        state = PresenceState(Path(services.settings.paths.data_dir) / "presence" / "state.json")
        try:
            services.presence_state = state
        except AttributeError:
            pass
    return state


def _settings(services: SettingsView):
    from engine.domains.everyday.presence.here_now import settings_of

    return settings_of(services)


def _contacts(services: Scheduling, user_id: str | None) -> list[str]:
    calendar = getattr(services, "calendar", None)
    try:
        return [c["name"] for c in calendar.find_contacts(user_id, "")][:500] if calendar is not None else []
    except Exception:
        return []


# --------------------------------------------------------------------------- #
# After a turn
# --------------------------------------------------------------------------- #

def after_turn(services: Presence, user_id: str | None, conversation_id: str | None, user_text: str, answer: str,
               now: datetime | None = None) -> dict | None:
    """Diary entry + last activity (each only when its setting is on). Never raises."""
    from engine.domains.everyday.presence import reflection
    from engine.domains.everyday.presence.diary import diary_store, user_key

    settings = _settings(services)
    if not (settings.diary or settings.proactive):
        return None
    now = now or local_now()
    entry = None
    try:
        presence_state(services).change(user_key(user_id), last_activity_at=time.time())
        if settings.diary and str(user_text or "").strip():
            entry = diary_store(services).add(user_id, now, conversation_id, user_text, answer,
                                              _contacts(services, user_id), reflection.after_turn(user_text))
    except Exception as exc:                          # the diary is a help: never a reason to fail the turn
        logger.warning("Diary entry not written: %s", exc)
    return entry


# --------------------------------------------------------------------------- #
# Proactive messages
# --------------------------------------------------------------------------- #

@dataclass
class Nudge:
    key: str                                  # announced once
    title: str
    body: str
    conversation_id: str | None = None
    also: tuple[str, ...] = ()                # the keys of the nudges merged into this one (announced with it)

    def to_dict(self) -> dict:
        return {"key": self.key, "title": self.title, "body": self.body}


def _reminder_titles(services: Scheduling, user_id: str | None) -> set[str]:
    tasks = getattr(getattr(services, "scheduler", None), "tasks", None)
    if tasks is None:
        return set()
    return {str(t.get("title") or "").strip().lower() for t in tasks.list(user_id)
            if t.get("kind") == "reminder" and t.get("enabled")}


def candidates(services: Scheduling, user_id: str | None, now: datetime | None = None) -> list[Nudge]:
    """What could be said now (no rate limit, no pause check): events about to start without their own reminder."""
    from engine.assistant.scheduler.schedule_rules import parse_local_datetime

    now = now or local_now()
    calendar = getattr(services, "calendar", None)
    if calendar is None:
        return []
    lead = timedelta(minutes=float(_settings(services).proactive_lead_minutes or 10))
    reminders = _reminder_titles(services, user_id)
    found = []
    for event in calendar.list_events(user_id, now, now + lead):
        start = parse_local_datetime(event["start_at"])
        if start < now or str(event.get("title") or "").strip().lower() in reminders:
            continue
        minutes = max(int((start - now).total_seconds() // 60), 0)
        where = f" ({event['location']})" if event.get("location") else ""
        found.append(Nudge(f"event:{event['id']}:{event['start_at']}", f"{event['title']}",
                           msg("{event}: in {minutes} min, at {time}", event=f"{event['title']}{where}",
                               minutes=minutes, time=f"{start:%H:%M}")))
    return found


def in_pause(services: SettingsView, user_id: str | None, state: dict, now_ts: float, runner: Any = None) -> bool:
    """No turn running for the user and no message for presence.proactive_quiet_s."""
    quiet = float(_settings(services).proactive_quiet_s or 0)
    if now_ts - float(state.get("last_activity_at") or 0) < quiet:
        return False
    if runner is not None and hasattr(runner, "active_conversations"):
        return not runner.active_conversations(user_id=user_id, all_users=False)
    return True


def due(services: Presence, user_id: str | None, now: datetime | None = None, runner: Any = None,
        now_ts: float | None = None) -> list[Nudge]:
    """The nudges to send now: in a pause, outside the minimum gap, never announced before (at most one)."""
    from engine.domains.everyday.presence.diary import user_key

    now_ts = time.time() if now_ts is None else now_ts
    state = presence_state(services).user(user_key(user_id))
    gap = float(_settings(services).proactive_min_gap_minutes or 0) * 60
    if now_ts - float(state.get("last_nudge_at") or 0) < gap or not in_pause(services, user_id, state, now_ts, runner):
        return []
    announced = set(state.get("announced") or [])
    fresh = [nudge for nudge in candidates(services, user_id, now) if nudge.key not in announced]
    if len(fresh) > 1:          # events close together: one notification for all (the next gap may come too late)
        first = fresh[0]
        return [Nudge(first.key, first.title, "\n".join(n.body for n in fresh), first.conversation_id,
                      tuple(n.key for n in fresh[1:]))]
    return fresh[:1]


def send(services: Presence, user_id: str | None, nudges: list[Nudge], now_ts: float | None = None) -> int:
    from engine.domains.everyday.presence.diary import user_key

    tasks = getattr(getattr(services, "scheduler", None), "tasks", None)
    if not nudges or tasks is None:
        return 0
    key = user_key(user_id)
    state = presence_state(services)
    announced = list(state.user(key).get("announced") or [])
    for nudge in nudges:
        tasks.notify(user_id, nudge.title, nudge.body, nudge.conversation_id)
        announced.extend([nudge.key, *nudge.also])
    state.change(key, announced=announced, last_nudge_at=time.time() if now_ts is None else now_ts)
    return len(nudges)


# --------------------------------------------------------------------------- #
# Consolidation
# --------------------------------------------------------------------------- #

def consolidate(services: PresenceMemory, user_id: str | None, day: str, conversation_id: str | None = None) -> list[dict]:
    """The stated preferences of a day -> pending proposals (no duplicates); the day is marked consolidated."""
    from engine.memory.proposals import KIND_RULE, proposal_store
    from engine.domains.everyday.presence.diary import diary_store

    diary = diary_store(services)
    store = proposal_store(services)
    created = []
    for entry in diary.entries(user_id, day):
        for item in entry.get("learned") or []:
            text = str(item.get("text") or "").strip()
            if not text or store.find_pending(user_id, KIND_RULE, text):
                continue
            created.append(store.create(KIND_RULE, user_id, conversation_id or entry.get("conversation_id"), text,
                                        why=f'Said on {day}: "{item.get("span", "")}"',
                                        how="Use it when it is relevant; it was inferred, so it waits for your OK.",
                                        section=PROPOSAL_SECTION))
    diary.mark_consolidated(user_id, day)
    return created


def _users(services: Presence) -> list[str | None]:
    from engine.domains.everyday.presence.diary import OWNER_KEY, diary_store

    return [None if key == OWNER_KEY else key for key in diary_store(services).users()]


def consolidate_past_days(services: PresenceMemory, today: str) -> int:
    from engine.domains.everyday.presence.diary import diary_store

    diary = diary_store(services)
    count = 0
    for user_id in _users(services):
        for day in diary.days(user_id):
            if day < today and not diary.is_consolidated(user_id, day):
                count += len(consolidate(services, user_id, day))
    return count


async def tick(services: PresenceMemory, now: datetime | None = None) -> int:
    """The system job (see the module docstring). Returns the notifications sent + proposals created."""
    settings = _settings(services)
    if not (settings.proactive or (settings.diary and settings.consolidate)):
        return 0
    now = now or local_now()
    scheduler = getattr(services, "scheduler", None)
    runner = getattr(scheduler, "_runner", None)
    done = 0
    try:
        if settings.proactive:
            for user_id in PROACTIVE_USERS:          # the owner (the agent is owner only)
                done += send(services, user_id, due(services, user_id, now, runner))
        idle = runner is None or not runner.active_conversations()
        if settings.diary and settings.consolidate and idle:
            done += consolidate_past_days(services, now.date().isoformat())
    except Exception as exc:                          # a background help: logged, never raised
        logger.warning("Presence job skipped: %s", exc)
    return done
