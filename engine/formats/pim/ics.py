"""
iCalendar files (.ics, .ical, .ifb): read events / to-dos / journal entries and write new calendars.

Reading uses the icalendar package (in CarlEgid's environment; FormatUnavailable when it is missing): every VEVENT,
VTODO and VJOURNAL with its summary, start / end (all-day or timed, with its time zone), location, description,
organizer, attendees and their answers, status, alarms, and the recurrence SUMMARISED in words ("every 2 weeks on
Monday and Wednesday, until 2026-12-31", "monthly on the second Tuesday, 10 times", plus the excluded dates and the
changed occurrences). Occurrences are never expanded without bound: next_occurrences() lists at most a few, through
dateutil's rrule with a count limit. Bounded: MAX_COMPONENTS components, the file size.

Writing (write_calendar): events from dicts {summary, start ("2026-10-12T09:30" or "2026-10-12" for all-day),
end or duration_minutes, timezone ("Europe/Rome"; default the floating local time), location, description,
recurrence ({"freq": "weekly", "interval": 2, "byday": ["MO", "WE"], "until": "2026-12-31"} or an RRULE string
"FREQ=WEEKLY;BYDAY=MO"), alarm_minutes, attendees, uid}: PRODID / VERSION 2.0 / UID / DTSTAMP always present.
"""

from __future__ import annotations

import importlib.util
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from engine.formats.common.safety import FormatUnavailable
from engine.formats.common.budget import check_size

MAX_COMPONENTS = 50_000
MAX_LISTED = 200
OCCURRENCE_LIMIT = 5
PRODID = "-//CarlEgid//Calendar files//EN"
DAY_NAMES = {"MO": "Monday", "TU": "Tuesday", "WE": "Wednesday", "TH": "Thursday", "FR": "Friday", "SA": "Saturday",
             "SU": "Sunday"}
ORDINALS = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", -1: "last", -2: "second to last"}
FREQ_UNITS = {"SECONDLY": "second", "MINUTELY": "minute", "HOURLY": "hour", "DAILY": "day", "WEEKLY": "week",
              "MONTHLY": "month", "YEARLY": "year"}
FREQ_ADVERBS = {"DAILY": "daily", "WEEKLY": "weekly", "MONTHLY": "monthly", "YEARLY": "yearly", "HOURLY": "hourly"}
MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December")


class CalendarError(ValueError):
    """Not a calendar file, or a calendar that cannot be written from the given data."""


def has_icalendar() -> bool:
    return importlib.util.find_spec("icalendar") is not None


def _require():
    if not has_icalendar():
        raise FormatUnavailable("reading and writing .ics files needs the Python package icalendar, not installed in "
                                "CarlEgid's environment")
    import icalendar

    return icalendar


@dataclass
class Item:
    kind: str                                   # event | todo | journal
    summary: str = ""
    start: object = None                        # date or datetime
    end: object = None
    all_day: bool = False
    location: str = ""
    description: str = ""
    organizer: str = ""
    attendees: list[str] = field(default_factory=list)
    status: str = ""
    recurrence: str = ""                        # in words
    rrule: dict = field(default_factory=dict)
    exdates: int = 0
    recurrence_id: str = ""                     # a changed occurrence of a recurring event
    alarms: list[str] = field(default_factory=list)
    uid: str = ""
    categories: str = ""
    due: object = None
    notes: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Recurrence in words
# ---------------------------------------------------------------------------

def _values(rule: dict, key: str) -> list:
    value = rule.get(key) or rule.get(key.lower()) or []
    return value if isinstance(value, list) else [value]


def _day_text(code: str) -> str:
    code = str(code).upper().strip()
    prefix, day = code[:-2], code[-2:]
    name = DAY_NAMES.get(day, code)
    if prefix and prefix.lstrip("+-").isdigit():
        return f"the {ORDINALS.get(int(prefix), prefix + 'th')} {name}"
    return name


def _join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def describe_rrule(rule: dict) -> str:
    """{"FREQ": ["WEEKLY"], "INTERVAL": [2], "BYDAY": ["MO", "WE"], "UNTIL": [...]} -> words."""
    freq = str((_values(rule, "FREQ") or ["?"])[0]).upper()
    interval = int((_values(rule, "INTERVAL") or [1])[0] or 1)
    unit = FREQ_UNITS.get(freq, freq.lower())
    text = (FREQ_ADVERBS.get(freq, f"every {unit}") if interval == 1 else f"every {interval} {unit}s")
    days = [_day_text(day) for day in _values(rule, "BYDAY")]
    if days:
        text += " on " + _join(days)
    month_days = [str(day) for day in _values(rule, "BYMONTHDAY")]
    if month_days:
        text += " on day " + _join(month_days)
    months = [MONTH_NAMES[int(m) - 1] for m in _values(rule, "BYMONTH") if str(m).isdigit() and 1 <= int(m) <= 12]
    if months:
        text += " in " + _join(months)
    positions = [int(p) for p in _values(rule, "BYSETPOS") if str(p).lstrip("-").isdigit()]
    if positions:
        text += " (" + _join([ORDINALS.get(p, str(p)) for p in positions]) + " of them)"
    until = _values(rule, "UNTIL")
    count = _values(rule, "COUNT")
    if until:
        value = until[0]
        text += f", until {value.date().isoformat() if isinstance(value, datetime) else getattr(value, 'isoformat', lambda: str(value))()}"
    elif count:
        text += f", {int(count[0])} times"
    return text


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return ", ".join(_text(v) for v in value)
    if hasattr(value, "to_ical") and not isinstance(value, str):
        try:
            raw = value.to_ical()
            return raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        except Exception:                    # noqa: BLE001 - a value icalendar cannot serialise is shown as text
            return str(value)
    return str(value)


def _when(component, name: str):
    prop = component.get(name)
    return getattr(prop, "dt", None) if prop is not None else None


def _person(value) -> str:
    text = str(value)
    name = getattr(value, "params", {}).get("CN") if hasattr(value, "params") else None
    address = text[7:] if text.lower().startswith("mailto:") else text
    return f"{name} <{address}>" if name else address


def _item(component) -> Item:
    kind = {"VEVENT": "event", "VTODO": "todo", "VJOURNAL": "journal"}[component.name]
    start, end = _when(component, "DTSTART"), _when(component, "DTEND")
    if end is None and start is not None and component.get("DURATION") is not None:
        end = start + component.get("DURATION").dt
    item = Item(kind, _text(component.get("SUMMARY")), start, end,
                isinstance(start, date) and not isinstance(start, datetime),
                _text(component.get("LOCATION")), _text(component.get("DESCRIPTION")),
                _person(component.get("ORGANIZER")) if component.get("ORGANIZER") is not None else "",
                uid=_text(component.get("UID")), status=_text(component.get("STATUS")),
                categories=_text(component.get("CATEGORIES")), due=_when(component, "DUE"))
    attendees = component.get("ATTENDEE")
    for attendee in attendees if isinstance(attendees, list) else [attendees] if attendees is not None else []:
        answer = getattr(attendee, "params", {}).get("PARTSTAT", "")
        item.attendees.append(_person(attendee) + (f" ({str(answer).lower()})" if answer else ""))
    zone_name = getattr(component.get("DTSTART"), "params", {}).get("TZID")
    if zone_name and isinstance(start, datetime) and start.tzinfo is None:
        # an unknown TZID left the times floating without a word (review 2026-10-29)
        item.notes.append(f"time zone {zone_name!r} not known: the times are shown as written, without a zone")
    rule = component.get("RRULE")
    if rule is not None:
        item.rrule = {key: list(value) for key, value in dict(rule).items()}
        item.recurrence = describe_rrule(item.rrule)
    exdates = component.get("EXDATE")
    for group in exdates if isinstance(exdates, list) else [exdates] if exdates is not None else []:
        item.exdates += len(getattr(group, "dts", []) or [])
    if component.get("RECURRENCE-ID") is not None:
        item.recurrence_id = _format(component.get("RECURRENCE-ID").dt)
    for alarm in component.walk("VALARM"):
        trigger = alarm.get("TRIGGER")
        delta = getattr(trigger, "dt", None)
        if isinstance(delta, timedelta):
            minutes = int(-delta.total_seconds() // 60)
            item.alarms.append(f"{minutes} min before" if minutes >= 0 else f"{-minutes} min after")
        elif delta is not None:
            item.alarms.append(f"at {_format(delta)}")
    return item


def parse_calendar(data: bytes) -> tuple[list[Item], dict]:
    """(items, calendar info: name, product, time zones, method)."""
    icalendar = _require()
    try:
        calendars = icalendar.Calendar.from_ical(data, multiple=True)
    except Exception as exc:                 # noqa: BLE001 - icalendar raises ValueError and others on bad input
        raise CalendarError(f"not a valid iCalendar file: {exc}") from exc
    items, info = [], {"name": "", "product": "", "timezones": [], "method": ""}
    for calendar in calendars:
        info["name"] = info["name"] or _text(calendar.get("X-WR-CALNAME") or calendar.get("NAME"))
        info["product"] = info["product"] or _text(calendar.get("PRODID"))
        info["method"] = info["method"] or _text(calendar.get("METHOD"))
        for component in calendar.walk():
            if component.name == "VTIMEZONE":
                info["timezones"].append(_text(component.get("TZID")))
            elif component.name in ("VEVENT", "VTODO", "VJOURNAL"):
                items.append(_item(component))
                if len(items) > MAX_COMPONENTS:
                    raise CalendarError(f"more than {MAX_COMPONENTS:,} entries")
    if not items and not calendars:
        raise CalendarError("no VCALENDAR found")
    return items, info


def read_calendar(path: Path, max_bytes: int = 64 * 1024 * 1024) -> tuple[list[Item], dict]:
    path = Path(path)
    check_size(path, max_bytes, CalendarError, "{name} is larger than {mb} MB")
    return parse_calendar(path.read_bytes())


def _format(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        zone = value.tzinfo
        name = getattr(zone, "key", None) or (value.tzname() if zone else "")
        return value.strftime("%Y-%m-%d %H:%M") + (f" {name}" if name else "")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _sort_key(item: Item):
    value = item.start or item.due
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo is None else value.astimezone(timezone.utc).replace(tzinfo=None)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    return datetime.max


def next_occurrences(item: Item, after: datetime | None = None, limit: int = OCCURRENCE_LIMIT) -> list[str]:
    """The next few occurrences of a recurring item (dateutil, bounded), [] when it does not repeat."""
    if not item.rrule or item.start is None:
        return []
    try:
        from dateutil.rrule import rrulestr
    except ImportError:
        return []
    from icalendar import vRecur

    start = item.start if isinstance(item.start, datetime) else datetime(item.start.year, item.start.month, item.start.day)
    if _never_or_slow(item.rrule):
        return []
    try:
        rule = rrulestr(vRecur(_until_like(dict(item.rrule), start)).to_ical().decode(), dtstart=start)
    except (ValueError, TypeError):
        return []
    moment = after or datetime.now(start.tzinfo) if start.tzinfo else (after or datetime.now())
    found = []
    current = rule.after(moment, inc=True)
    while current is not None and len(found) < limit:
        found.append(_format(current.date() if item.all_day else current))
        current = rule.after(current)
    return found


def _never_or_slow(rule: dict) -> bool:
    """True for a rule whose preview dateutil cannot bound: a sub-daily one (a second-by-second search for an
    impossible date ran for minutes), or BYMONTH / BYMONTHDAY that no date satisfies (February 30 searched up to the
    year 9999) (review 2026-10-29)."""
    if str((_values(rule, "FREQ") or [""])[0]).upper() in ("SECONDLY", "MINUTELY", "HOURLY"):
        return True
    try:
        months = [int(m) for m in _values(rule, "BYMONTH")] or list(range(1, 13))
        days = [int(d) for d in _values(rule, "BYMONTHDAY")]
    except (TypeError, ValueError):
        return True
    longest = max((29 if m == 2 else 30 if m in (4, 6, 9, 11) else 31) for m in months if 1 <= m <= 12) \
        if any(1 <= m <= 12 for m in months) else 0
    return not longest or bool(days) and not any(1 <= abs(d) <= longest for d in days)


def _until_like(rule: dict, start) -> dict:
    """UNTIL of the kind RFC 5545 asks next to DTSTART: a date for a date, a UTC date-time for a zoned date-time
    (a date UNTIL beside DTSTART;TZID gave no occurrence at all: review 2026-10-29), a floating one for a floating."""
    raw = rule.get("UNTIL")
    if raw is None:
        return rule
    fixed = []
    for until in raw if isinstance(raw, list) else [raw]:
        if not isinstance(start, datetime):
            until = until.date() if isinstance(until, datetime) else until
        else:
            if not isinstance(until, datetime):
                until = datetime(until.year, until.month, until.day, 23, 59, 59)
            if start.tzinfo is not None:
                until = (until if until.tzinfo else until.replace(tzinfo=start.tzinfo)).astimezone(timezone.utc)
            else:
                until = until.replace(tzinfo=None)
        fixed.append(until)
    rule["UNTIL"] = fixed if isinstance(raw, list) else fixed[0]
    return rule


def describe_item(item: Item, with_next: bool = True) -> str:
    when = _format(item.start)
    if item.end is not None:
        end = item.end - timedelta(days=1) if item.all_day and isinstance(item.end, date) else item.end
        if _format(end) != when:
            when += f" -> {_format(end)}"
    label = {"event": "Event", "todo": "To-do", "journal": "Journal"}[item.kind]
    lines = [f"{label}: {item.summary or '(no title)'}" + (f" - {when}" if when else "")
             + (" (all day)" if item.all_day else "")]
    if item.due is not None:
        lines.append(f"  Due: {_format(item.due)}")
    for title, value in (("Where", item.location), ("Status", item.status), ("Organizer", item.organizer),
                         ("Categories", item.categories)):
        if value:
            lines.append(f"  {title}: {value}")
    if item.attendees:
        lines.append("  Attendees: " + "; ".join(item.attendees[:30]) + (" ..." if len(item.attendees) > 30 else ""))
    if item.recurrence:
        lines.append(f"  Repeats: {item.recurrence}" + (f" ({item.exdates} dates excluded)" if item.exdates else ""))
        upcoming = next_occurrences(item) if with_next else []
        if upcoming:
            lines.append("  Next: " + ", ".join(upcoming))
    if item.recurrence_id:
        lines.append(f"  Changed occurrence of {item.recurrence_id}")
    lines += [f"  Note: {note}" for note in item.notes]
    if item.alarms:
        lines.append("  Reminders: " + ", ".join(item.alarms))
    if item.description:
        lines.append("  " + " ".join(item.description.split())[:600])
    return "\n".join(lines)


def describe_calendar(items: list[Item], info: dict, max_listed: int = MAX_LISTED) -> str:
    events = [i for i in items if i.kind == "event"]
    todos = [i for i in items if i.kind == "todo"]
    ordered = sorted(items, key=_sort_key)
    dated = [i for i in ordered if i.start is not None]
    span = f", from {_format(dated[0].start)} to {_format(dated[-1].start)}" if dated else ""
    head = (f"iCalendar{' ' + repr(info['name']) if info.get('name') else ''}: {len(events)} events, {len(todos)} to-dos"
            f", {sum(1 for i in items if i.kind == 'journal')} journal entries{span}; "
            f"{sum(1 for i in items if i.recurrence)} recurring")
    if info.get("timezones"):
        head += f"; time zones: {', '.join(sorted(set(info['timezones'])))}"
    lines = [head] + [describe_item(item, with_next=index < 50) for index, item in enumerate(ordered[:max_listed])]
    if len(items) > max_listed:
        lines.append(f"... and {len(items) - max_listed} more")
    return "\n".join(lines)


def short_description(path: Path) -> str:
    items, info = read_calendar(path)
    first = sorted(items, key=_sort_key)[:3]
    titles = "; ".join(f"{i.summary or '(no title)'} {_format(i.start)}".strip() for i in first)
    return (f"iCalendar: {sum(1 for i in items if i.kind == 'event')} events, "
            f"{sum(1 for i in items if i.kind == 'todo')} to-dos" + (f" ({titles}{' ...' if len(items) > 3 else ''})"
                                                                      if titles else ""))


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _parse_moment(value, zone):
    """'2026-10-12' -> date; '2026-10-12T09:30' / '2026-10-12 09:30' -> datetime (in zone when given)."""
    if isinstance(value, (date, datetime)):
        return value
    text = str(value or "").strip()
    if not text:
        raise CalendarError("an event needs a start")
    try:
        if len(text) == 10:
            return date.fromisoformat(text)
        moment = datetime.fromisoformat(text.replace(" ", "T").replace("Z", "+00:00"))
    except ValueError as exc:
        raise CalendarError(f"date / time not understood: {text!r} (use 2026-10-12 or 2026-10-12T09:30)") from exc
    if zone is not None and moment.tzinfo is None:
        moment = moment.replace(tzinfo=zone)
    return moment


def _zone(name: str):
    if not name:
        return None
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise CalendarError(f"unknown time zone {name!r} (use an IANA name such as Europe/Rome)") from exc


def _recurrence(value) -> dict:
    icalendar = _require()
    if isinstance(value, str):
        try:
            return dict(icalendar.vRecur.from_ical(value.removeprefix("RRULE:")))
        except Exception as exc:             # noqa: BLE001
            raise CalendarError(f"recurrence rule not understood: {value!r}") from exc
    if not isinstance(value, dict):
        raise CalendarError("recurrence must be an RRULE string or {freq, interval, byday, until, count}")
    rule = {}
    for key, raw in value.items():
        name = str(key).upper()
        if name == "UNTIL":
            raw = _parse_moment(raw, None)
        elif name == "BYDAY":
            raw = [str(day).upper() for day in (raw if isinstance(raw, list) else str(raw).split(","))]
        elif name == "FREQ":
            raw = str(raw).upper()
        rule[name] = raw
    if rule.get("FREQ") not in FREQ_UNITS:
        raise CalendarError("recurrence needs freq: daily, weekly, monthly or yearly")
    return rule


def build_event(data: dict, now: datetime | None = None):
    icalendar = _require()
    if not str(data.get("summary") or data.get("title") or "").strip():
        raise CalendarError("an event needs a summary (its title)")
    zone = _zone(str(data.get("timezone") or ""))
    start = _parse_moment(data.get("start"), zone)
    event = icalendar.Event()
    event.add("uid", str(data.get("uid") or f"{uuid.uuid4()}@carlegid"))
    event.add("dtstamp", now or datetime.now(timezone.utc))
    event.add("summary", str(data.get("summary") or data.get("title")).strip())
    event.add("dtstart", start)
    if data.get("end"):
        end = _parse_moment(data["end"], zone)
    elif data.get("duration_minutes"):
        end = start + timedelta(minutes=float(data["duration_minutes"]))
    else:
        end = start + (timedelta(days=1) if not isinstance(start, datetime) else timedelta(hours=1))
    if type(end) is not type(start):
        raise CalendarError("start and end must both be dates (all-day) or both date-times")
    try:
        ends_first = end <= start
    except TypeError as exc:                                 # one with a time zone ("Z", "+02:00"), one without
        raise CalendarError("start and end must both have a time zone or both have none") from exc
    if ends_first:
        raise CalendarError("the end must come after the start")
    event.add("dtend", end)
    for key in ("location", "description", "status"):
        if data.get(key):
            event.add(key, str(data[key]))
    if data.get("categories"):
        event.add("categories", data["categories"] if isinstance(data["categories"], list) else [str(data["categories"])])
    if data.get("recurrence") or data.get("rrule"):
        event.add("rrule", _until_like(_recurrence(data.get("recurrence") or data.get("rrule")), start))
    for attendee in data.get("attendees") or []:
        address = str(attendee.get("email") if isinstance(attendee, dict) else attendee).strip()
        if address:
            value = icalendar.vCalAddress(f"mailto:{address.removeprefix('mailto:')}")
            if isinstance(attendee, dict) and attendee.get("name"):
                value.params["CN"] = icalendar.vText(attendee["name"])
            event.add("attendee", value, encode=0)
    if data.get("alarm_minutes") not in (None, ""):
        alarm = icalendar.Alarm()
        alarm.add("action", "DISPLAY")
        alarm.add("description", str(data.get("summary") or data.get("title")))
        alarm.add("trigger", timedelta(minutes=-float(data["alarm_minutes"])))
        event.add_component(alarm)
    return event


def write_calendar(events: list[dict], name: str = "", existing: bytes | None = None) -> bytes:
    """A new calendar of the given events (or `existing` with them added); CalendarError on invalid data."""
    icalendar = _require()
    if not events:
        raise CalendarError("no event to write")
    if existing is not None:
        try:
            calendar = icalendar.Calendar.from_ical(existing)
        except Exception as exc:             # noqa: BLE001
            raise CalendarError(f"the existing calendar is not valid: {exc}") from exc
    else:
        calendar = icalendar.Calendar()
        calendar.add("prodid", PRODID)
        calendar.add("version", "2.0")
        calendar.add("calscale", "GREGORIAN")
        if name:
            calendar.add("x-wr-calname", name)
    now = datetime.now(timezone.utc)
    for index, data in enumerate(events, 1):
        if not isinstance(data, dict):
            raise CalendarError(f"event {index} is not an object")
        try:
            calendar.add_component(build_event(data, now))
        except CalendarError as exc:
            raise CalendarError(f"event {index}: {exc}") from exc
    if any(isinstance(_parse_moment(e.get("start"), None), datetime) and e.get("timezone") for e in events):
        try:
            calendar.add_missing_timezones()             # VTIMEZONE blocks for the TZIDs used (icalendar >= 6)
        except AttributeError:
            pass
    return calendar.to_ical()
