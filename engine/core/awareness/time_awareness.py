"""
Time orientation of CarlEgid.

Gives the agent awareness of time:
  - local date/time described in English (independent of the system locale)
  - part of the day (morning, afternoon, ...)
  - readable durations ("3 days ago", "in 2 hours")
  - compact timestamps for the messages of the history
  - a time summary of the conversation (start, last interaction, pauses)
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from engine.core.awareness.calendar_names import calendar_line, spoken_date, weekday_short

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
WEEKDAYS_SHORT = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]

# A pause longer than this is pointed out explicitly to the agent
NOTABLE_GAP = timedelta(hours=1)


# ---------------------------------------------------------------------------
# Conversions
# ---------------------------------------------------------------------------

def local_now() -> datetime:
    return datetime.now().astimezone()


def parse_iso_to_local(value: str | None) -> datetime | None:
    """Converts an ISO timestamp (saved in UTC) to local time."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone()


# ---------------------------------------------------------------------------
# Descriptions in English (text for the model)
# ---------------------------------------------------------------------------

def part_of_day(moment: datetime) -> str:
    hour = moment.hour
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 14:
        return "lunchtime"
    if 14 <= hour < 18:
        return "afternoon"
    if 18 <= hour < 22:
        return "evening"
    return "night"


def describe_datetime(moment: datetime, language: str | None = None) -> str:
    """E.g.: 'Sunday 4 October 2026, 23:15 (night)'; the weekday and the month in `language`, else in the turn's
    (calendar_names.dates_in: "domenica 4 ottobre 2026" in an Italian turn), else in English."""
    return f"{spoken_date(moment, language, year=True)}, {moment:%H:%M} ({part_of_day(moment)})"


def compact_timestamp(moment: datetime, language: str = "en") -> str:
    """Short timestamp for the messages, e.g.: 'Sun 04/10/2026 23:15'. English unless asked: the history's stamps are
    a format that never changes with the turn's language (a turn in another language would rewrite every earlier
    stamp and the backend's prefix cache would be lost: test_stable_prompt)."""
    return f"{weekday_short(moment, language)} {moment:%d/%m/%Y %H:%M}"


def humanize_delta(delta: timedelta) -> str:
    """Readable duration: 'a few seconds', '5 minutes', '3 days', '2 months'."""
    seconds = abs(int(delta.total_seconds()))
    units = [(365 * 86400, "year", "years"), (30 * 86400, "month", "months"), (7 * 86400, "week", "weeks"),
             (86400, "day", "days"), (3600, "hour", "hours"), (60, "minute", "minutes")]
    for size, singular, plural in units:
        if seconds >= size:
            value = seconds // size
            return f"{value} {singular if value == 1 else plural}"
    return "a few seconds"


def time_ago(value: str | None, now: datetime | None = None) -> str:
    moment = parse_iso_to_local(value)
    if not moment:
        return "unknown date"
    return f"{humanize_delta((now or local_now()) - moment)} ago"


def brief_orientation(location: str | None = None, now: datetime | None = None, language: str | None = None) -> str:
    """The two lines of time and place for a prompt that has no orientation section of its own (a specialist, a side
    question: the owner, 2026-11-04, "always oriented in time and space at every start, otherwise she gets everything
    wrong"). location: the place's summary, else the one the running CarlEgid knows."""
    from engine.core.awareness.location_awareness import latest_short

    now = now or local_now()
    offset = now.strftime("%z")
    place = latest_short() if location is None else location
    return (f"- Now: {describe_datetime(now, language)} — time zone {now.tzname()} (UTC{offset[:3]}:{offset[3:]})\n"
            f"- Approximate location of the computer: {place or 'not determined yet'}")


# ---------------------------------------------------------------------------
# Time section of the system prompt
# ---------------------------------------------------------------------------

def temporal_context(conversation_created_at: str | None, previous_user_message_at: str | None,
                     language: str | None = "en", calendar_known: bool = False) -> str:
    """Text that orients the agent in time with respect to this conversation. calendar_known: no Calendar line."""
    now = local_now()
    offset = now.strftime("%z")
    lines = [
        f"- Now: {describe_datetime(now, language)} — time zone {now.tzname()} (UTC{offset[:3]}:{offset[3:]})",
        f"- ISO week {now.isocalendar().week}, day {now.timetuple().tm_yday} of the year",
    ]
    from engine.core import version as carlegid_version

    if carlegid_version.current():               # asked which version this is: this value, never a guess
        lines.append(f"- CarlEgid version: {carlegid_version.current()}")
    if not calendar_known:
        lines.append(calendar_line(now, language))
    started = parse_iso_to_local(conversation_created_at)
    if started:
        lines.append(f"- This conversation started on {describe_datetime(started, language)} ({time_ago(conversation_created_at, now)})")
    previous = parse_iso_to_local(previous_user_message_at)
    if previous and now - previous >= NOTABLE_GAP:
        lines.append(f"- The user had not written in this chat for {humanize_delta(now - previous)}: "
                     "consider that the situation may have changed in the meantime.")
    lines.append("- Every user message in the history is preceded by its timestamp [dd/mm/yyyy hh:mm].")
    lines.append("- Your training knowledge has a cutoff date: for recent facts, news, software versions or "
                 "prices, check with web_search. Always convert relative dates ('tomorrow', 'Friday') into absolute dates.")
    return "\n".join(lines)
