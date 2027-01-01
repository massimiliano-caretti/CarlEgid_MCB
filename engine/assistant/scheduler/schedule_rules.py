"""
Scheduling rules: when a task must start.

Supported types (field `schedule`, in local time):
  once      {"at": "2026-10-06T09:00"}                    only once
  interval  {"every_minutes": 60}                          every N minutes
  daily     {"time": "08:30"}                              every day at that time
  weekly    {"time": "09:00", "weekdays": [0, 2, 4]}       days of the week (0 = Monday)
  loop      {"every_seconds": 120 | None, "until": "..."}  a loop (engine/assistant/scheduler/loops.py): not offered to the
                                                           model's schedule_task, created only by the loop route

`next_run_after` computes the next run after a given moment.

ScheduleError texts reach the user (HTTP errors): they are created with msg() so the interface can translate them.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from engine.core.i18n import msg

SCHEDULE_TYPES = ("once", "interval", "daily", "weekly", "event")
# Automations that run only when the user asks ("Run now"): never due, so not offered to the model's schedule_task
MANUAL_SCHEDULE = "manual"
MIN_INTERVAL_MINUTES = 5
# Loops (engine/assistant/scheduler/loops.py): their floors depend on the user and are checked by loops.py; the loop itself
# decides each next run (TaskStore.reschedule); this first run / resume comes right away (the next scheduler tick)
LOOP_SCHEDULE = "loop"
LOOP_FIRST_RUN_SECONDS = 1


class ScheduleError(ValueError):
    """Invalid schedule."""


def parse_local_datetime(value: str) -> datetime:
    """ISO date/time in local time (an explicit time zone is accepted too)."""
    try:
        moment = datetime.fromisoformat(value.strip())
    except (AttributeError, ValueError) as exc:
        raise ScheduleError(msg("Invalid date/time: {value} (expected format YYYY-MM-DDTHH:MM)", value=repr(value))) from exc
    # A naive time gets the offset in force ON THAT DATE (astimezone() of a naive datetime reads it as local time),
    # not today's: across a daylight saving change the two differ by an hour
    return moment.astimezone()


def parse_time_of_day(value: str) -> tuple[int, int]:
    try:
        hours, minutes = (int(part) for part in value.strip().split(":")[:2])
    except (AttributeError, ValueError) as exc:
        raise ScheduleError(msg("Invalid time: {value} (format HH:MM)", value=repr(value))) from exc
    if not (0 <= hours < 24 and 0 <= minutes < 60):
        raise ScheduleError(msg("Invalid time: {value}", value=repr(value)))
    return hours, minutes


def validate_schedule(schedule_type: str, schedule: dict) -> dict:
    """Checks and normalises the schedule; raises ScheduleError if it is not valid."""
    if schedule_type == MANUAL_SCHEDULE:
        return {}
    if schedule_type == LOOP_SCHEDULE:
        from engine.assistant.scheduler.loops import validate_loop_schedule
        return validate_loop_schedule(schedule)
    if schedule_type not in SCHEDULE_TYPES:
        raise ScheduleError(msg("Invalid schedule type: {schedule_type} (allowed: {allowed})",
                                schedule_type=schedule_type, allowed=", ".join(SCHEDULE_TYPES)))
    if schedule_type == "event":
        # The task fires when something happens (new file, changed page, new email): see event_triggers.py
        from engine.assistant.scheduler.event_triggers import EventConfigError, validate_event
        try:
            return validate_event(schedule)
        except EventConfigError as exc:
            raise ScheduleError(exc.args[0]) from exc          # args[0] keeps the translation data of msg()
    if schedule_type == "once":
        parse_local_datetime(schedule.get("at", ""))
        return {"at": schedule["at"]}
    if schedule_type == "interval":
        minutes = int(schedule.get("every_minutes") or 0)
        if minutes < MIN_INTERVAL_MINUTES:
            raise ScheduleError(msg("Minimum interval: {minutes} minutes", minutes=MIN_INTERVAL_MINUTES))
        return {"every_minutes": minutes}
    parse_time_of_day(schedule.get("time", ""))
    if schedule_type == "daily":
        return {"time": schedule["time"]}
    weekdays = sorted({int(d) for d in schedule.get("weekdays") or [] if 0 <= int(d) <= 6})
    if not weekdays:
        raise ScheduleError(msg("Specify at least one day of the week (0 = Monday ... 6 = Sunday)"))
    return {"time": schedule["time"], "weekdays": weekdays}


def next_run_after(schedule_type: str, schedule: dict, after: datetime) -> datetime | None:
    """Next run (local time) strictly after `after`; None if there are no more."""
    after = after.astimezone()
    if schedule_type == MANUAL_SCHEDULE:
        return None
    if schedule_type == LOOP_SCHEDULE:
        return after + timedelta(seconds=LOOP_FIRST_RUN_SECONDS)
    if schedule_type == "once":
        moment = parse_local_datetime(schedule["at"])
        return moment if moment > after else None
    if schedule_type == "interval":
        return after + timedelta(minutes=int(schedule["every_minutes"]))
    if schedule_type == "event":
        return after + timedelta(minutes=int(schedule.get("check_minutes") or 10))      # next check of the event
    hours, minutes = parse_time_of_day(schedule["time"])
    # Wall-clock candidates (naive local), each converted with the offset of its own date: a fixed offset would
    # run the task an hour early (or twice) after a daylight saving change
    day = after.replace(tzinfo=None).replace(hour=hours, minute=minutes, second=0, microsecond=0)
    allowed_days = set(schedule.get("weekdays") or range(7)) if schedule_type == "weekly" else set(range(7))
    for _ in range(8):
        candidate = day.astimezone()
        if candidate > after and day.weekday() in allowed_days:
            return candidate
        day += timedelta(days=1)
    return None


def describe_schedule(schedule_type: str, schedule: dict) -> str:
    """English description (also read by the model); the interface builds its own translated one from the schedule."""
    days = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    if schedule_type == "event":
        from engine.assistant.scheduler.event_triggers import describe_event
        return describe_event(schedule)
    if schedule_type == MANUAL_SCHEDULE:
        return "manual only (runs when the user asks)"
    if schedule_type == LOOP_SCHEDULE:
        from engine.assistant.scheduler.loops import describe_loop
        return describe_loop(schedule)
    if schedule_type == "once":
        return f"once, {parse_local_datetime(schedule['at']):%d/%m/%Y %H:%M}"
    if schedule_type == "interval":
        return f"every {schedule['every_minutes']} minutes"
    if schedule_type == "daily":
        return f"every day at {schedule['time']}"
    return f"every {', '.join(days[d] for d in schedule['weekdays'])} at {schedule['time']}"
