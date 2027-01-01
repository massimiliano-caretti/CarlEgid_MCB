"""
A content calendar for a marketing plan: channels x weekdays x weeks, themes rotated in order, optional fixed
dates (launches, holidays, sales) that replace the theme of that day. The rows are the plan (date, time, channel,
theme, format, status); the copy is written by the Writing agent and the visuals by the Graphic Design agent, then
added to the CSV by the user or in a later run. Output: CSV (Excel opens it) and iCalendar (.ics, floating local
times: every calendar shows them at the hour written).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from engine.domains.professional.business import BusinessError

WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
            "lun": 0, "mar": 1, "mer": 2, "gio": 3, "ven": 4, "sab": 5, "dom": 6}
DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MAX_WEEKS = 104
MAX_ROWS = 2000
COLUMNS = ("date", "weekday", "time", "channel", "theme", "format", "status", "copy", "visual")


def _weekday(value) -> int:
    key = str(value or "").strip().lower()[:3]
    if key not in WEEKDAYS:
        raise BusinessError(f"weekday {value!r}: mon, tue, wed, thu, fri, sat, sun (or lun, mar, mer, gio, ven, sab, dom)")
    return WEEKDAYS[key]


def _time(value) -> str:
    text = str(value or "09:00").strip()
    try:
        return datetime.strptime(text, "%H:%M").strftime("%H:%M")
    except ValueError as exc:
        raise BusinessError(f"time {value!r}: use HH:MM") from exc


def build(start, weeks, channels: list, themes: list | None = None, events: list | None = None) -> list[dict]:
    """channels = [{name, days ["mon", "thu"], time "09:00", format "carousel"}]; events = [{date, title, channel}]."""
    try:
        first = date.fromisoformat(str(start)[:10])
    except ValueError as exc:
        raise BusinessError(f"start {start!r}: use YYYY-MM-DD") from exc
    weeks = int(weeks or 4)
    if not 1 <= weeks <= MAX_WEEKS:
        raise BusinessError(f"weeks must be between 1 and {MAX_WEEKS}")
    if not isinstance(channels, list) or not channels:
        raise BusinessError("channels: [{name, days, time, format}]")
    themes = [str(t)[:200] for t in (themes or []) if str(t).strip()] or ["(theme to choose)"]
    fixed: dict[tuple[str, str], str] = {}
    for event in events or []:
        if not isinstance(event, dict):
            raise BusinessError("events: [{date, title, channel}]")
        try:
            day = date.fromisoformat(str(event.get("date"))[:10]).isoformat()
        except ValueError as exc:
            raise BusinessError(f"event date {event.get('date')!r}: use YYYY-MM-DD") from exc
        fixed[(day, str(event.get("channel") or "*").lower())] = str(event.get("title") or "event")[:200]
    plans = []
    for channel in channels:
        if not isinstance(channel, dict) or not str(channel.get("name") or "").strip():
            raise BusinessError("channels: [{name, days, time, format}]")
        days = sorted({_weekday(d) for d in (channel.get("days") or ["mon"])})
        plans.append((str(channel["name"]).strip()[:60], days, _time(channel.get("time")),
                      str(channel.get("format") or "post")[:60]))
    rows, turn = [], 0
    for offset in range(weeks * 7):
        day = first + timedelta(days=offset)
        for name, days, at, kind in plans:
            if day.weekday() not in days:
                continue
            iso = day.isoformat()
            event = fixed.get((iso, name.lower())) or fixed.get((iso, "*"))
            theme = event if event else themes[turn % len(themes)]
            if not event:
                turn += 1
            rows.append({"date": iso, "weekday": DAY_NAMES[day.weekday()], "time": at, "channel": name, "theme": theme,
                         "format": kind, "status": "to write", "copy": "", "visual": ""})
            if len(rows) > MAX_ROWS:
                raise BusinessError(f"more than {MAX_ROWS} posts: fewer weeks or channels")
    return rows


def _ics_text(value: str) -> str:
    return (value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n"))[:900]


def to_ics(rows: list[dict], calendar_name: str = "Content calendar", minutes: int = 30) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//CarlEgid//Business agent//EN", "CALSCALE:GREGORIAN",
             f"X-WR-CALNAME:{_ics_text(calendar_name)}"]
    for index, row in enumerate(rows):
        begin = datetime.fromisoformat(f"{row['date']}T{row['time']}")
        end = begin + timedelta(minutes=minutes)
        lines += ["BEGIN:VEVENT", f"UID:carlegid-content-{row['date']}-{index}@carlegid.local", f"DTSTAMP:{stamp}",
                  f"DTSTART:{begin.strftime('%Y%m%dT%H%M%S')}", f"DTEND:{end.strftime('%Y%m%dT%H%M%S')}",
                  f"SUMMARY:{_ics_text(row['channel'] + ': ' + row['theme'])}",
                  f"DESCRIPTION:{_ics_text('format ' + row['format'] + ' - ' + row['status'])}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
