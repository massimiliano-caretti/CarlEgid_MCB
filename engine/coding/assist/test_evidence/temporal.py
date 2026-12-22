"""
Dates, datetimes, times and durations for the observed-behaviour table (agent.test_evidence).

Tagged JSON values the harnesses rebuild (values.py has the others):
  {"$": "date", "v": "2026-03-02"}                    date(2026, 3, 2)            new Date("2026-03-02T00:00:00")
  {"$": "dt", "v": "2026-03-02T10:00:00", "tz": 1}    datetime(..., tzinfo=timezone.utc)     new Date("...Z")
  {"$": "time", "v": "10:00:00"}                      time(10, 0)                 "10:00"
  {"$": "td", "v": 900}                               timedelta(minutes=15)       900000 (milliseconds)

Samples all sit at fixed offsets from one ANCHOR, Monday 2 March 2026 at 10:00, so a stateful object prepared "now"
and a later call "now + 10 minutes" are compared the way the code compares them. The offsets come from the module:
  - every duration the code writes (timedelta(minutes=HOLD), total_seconds() / 60 compared with 15, (b - a).days > 14):
    the duration minus one step, the duration, plus one step;
  - every part of a date the code compares (d.hour >= 14, d.weekday() >= 5, getUTCDay() === 0): the parts on both sides;
  - a few general ones: the same instant, one step before, the next day, the weekend, the end of the month.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

ANCHOR = datetime(2026, 3, 2, 10, 0)              # a Monday, mid-morning, mid-month, not a leap-year edge
DAY = 86400
TEMPORAL_KINDS = ("date", "datetime", "time", "timedelta")
PY_WEEKDAY = {"weekday": 0, "isoweekday": 1}     # Monday is 0 (weekday) or 1 (isoweekday); JS getDay: Sunday 0


@dataclass
class TimeFacts:
    """What a module does with time: durations (seconds, step) and parts compared ((part, value))."""
    durations: list[tuple[int, int]] = field(default_factory=list)
    parts: list[tuple[str, int]] = field(default_factory=list)
    aware: bool = False                            # Python: timezone-aware datetimes (timezone.utc in the module)
    utc: bool = False                              # JavaScript: the UTC getters (getUTCDay) are used

    ranks: dict = field(default_factory=dict)      # duration -> 0 compared, 1 written, 2 a unit step

    def add_duration(self, seconds: float, step: int, rank: int = 1) -> None:
        item = (int(round(seconds)), int(step))
        if not 0 <= item[0] <= 400 * DAY:
            return
        if item not in self.durations:
            self.durations.append(item)
        self.ranks[item] = min(rank, self.ranks.get(item, 9))
        self.durations.sort(key=lambda d: self.ranks.get(d, 1))

    def add_part(self, part: str, value: int) -> None:
        if (part, value) not in self.parts:
            self.parts.append((part, value))


def tagged(kind: str, moment: datetime, aware: bool = False):
    """aware: a UTC instant (Python timezone.utc, JavaScript "Z")."""
    if kind == "date":
        return {"$": "date", "v": moment.date().isoformat(), **({"tz": 1} if aware else {})}
    if kind == "time":
        return {"$": "time", "v": moment.time().isoformat()}
    value = {"$": "dt", "v": moment.isoformat()}
    if aware:
        value["tz"] = 1
    return value


def moment_of(value) -> datetime | None:
    """The datetime a tagged date / datetime / time stands for (None for anything else)."""
    if not isinstance(value, dict):
        return None
    try:
        if value.get("$") == "date":
            return datetime.combine(date.fromisoformat(value["v"]), ANCHOR.time().replace(hour=0))
        if value.get("$") == "dt":
            return datetime.fromisoformat(value["v"])
        if value.get("$") == "time":
            return datetime.combine(ANCHOR.date(), datetime.strptime(value["v"][:8], "%H:%M:%S").time())
    except (KeyError, ValueError):
        return None
    return None


def _offsets(facts: TimeFacts, unit: int, ranks: tuple = (0, 1, 2)) -> list[int]:
    """Second offsets from the anchor of the durations of the given ranks, each one step before, on, one after."""
    found = []
    for seconds, step in facts.durations:
        if facts.ranks.get((seconds, step), 1) in ranks:
            step = max(step, unit)
            found += [seconds - step, seconds, seconds + step]
    return found


def _general(unit: int) -> list[int]:
    return [0, -unit, unit, DAY, 2 * DAY + 3600 if unit < DAY else 2 * DAY, 5 * DAY, 6 * DAY]


def _part_moments(facts: TimeFacts, base: datetime, language: str) -> list[datetime]:
    """Moments that put each compared part (hour, weekday, day, month) on both sides of its value."""
    found = []
    for part, value in facts.parts:
        for target in (value - 1, value, value + 1):
            moment = None
            if part == "hour" and 0 <= target <= 23:
                moment = base.replace(hour=target, minute=0)
                found.append(moment.replace(minute=59) if target == value - 1 else moment)
                continue
            if part == "minute" and 0 <= target <= 59:
                moment = base.replace(minute=target)
            elif part in ("weekday", "isoweekday", "getday"):
                monday_value = PY_WEEKDAY.get(part, 1)
                moment = base + timedelta(days=(target - monday_value) % 7)
            elif part == "day" and 1 <= target <= 28:
                moment = base.replace(day=target)
            elif part == "month" and 1 <= target + (language != "python") <= 12:
                moment = base.replace(month=target + (language != "python"))
            if moment is not None:
                found.append(moment)
    return found


def earlier(kind: str, facts: TimeFacts, language: str = "python") -> list:
    """A time parameter followed by another one in the same call (start, end): the anchor and one moment after the
    later one's normal value (the "end before start" case); the later parameter carries the offsets."""
    aware = facts.aware if language == "python" else facts.utc
    later = ANCHOR + (timedelta(days=4) if kind == "date" else timedelta(days=1, hours=1))
    return [tagged(kind, ANCHOR, aware), tagged(kind, later, aware)]


def samples(kind: str, facts: TimeFacts, position: int = 0, language: str = "python") -> list:
    """The samples of a date / datetime / time / duration parameter, the normal value first. `position`: the how
    many'th time parameter of the call it is (the second one starts two hours, or three days, later)."""
    if kind == "timedelta":
        seconds = [s for s, _ in facts.durations] or [900]
        values = [seconds[0], 0, -60]
        for value, step in facts.durations:
            values += [value - step, value, value + step]
        unique = []
        for value in values:
            if value not in unique:
                unique.append(value)
        return [{"$": "td", "v": v} for v in unique[:10]]
    unit = DAY if kind == "date" else 60
    start = ANCHOR if position == 0 else ANCHOR + (timedelta(days=3) if kind == "date" else timedelta(hours=2))
    moments = [start] + [ANCHOR + timedelta(seconds=o) for o in _offsets(facts, unit, (0, 1))]
    moments += _part_moments(facts, ANCHOR, language)               # the compared hour / weekday on both sides
    moments += [ANCHOR + timedelta(seconds=o) for o in _offsets(facts, unit, (2,)) + _general(unit)]
    if kind == "date":
        moments += [datetime(2026, 3, 31), datetime(2026, 4, 1), datetime(2026, 2, 28), datetime(2028, 2, 29)]
    found, seen = [], set()
    aware = facts.aware if language == "python" else facts.utc
    for moment in moments:
        if kind == "date":
            moment = moment.replace(hour=0, minute=0, second=0)
        value = tagged(kind, moment, aware)
        key = value["v"]
        if key not in seen:
            seen.add(key)
            found.append(value)
    return found[:16]


def explore_spec(kind: str, index: int, facts: TimeFacts, language: str = "python") -> dict | None:
    """How the harness may walk a time parameter between two of its samples (one step at a time)."""
    if kind not in ("date", "datetime"):
        return None
    return {"i": index, "kind": "time", "tag": "date" if kind == "date" else "dt", "anchor": ANCHOR.isoformat(),
            "step": DAY if kind == "date" else 60, "tz": int(facts.aware if language == "python" else facts.utc)}


def step_value(spec: dict, steps: int):
    """The value `steps` steps after the anchor (the engine twin of the harnesses' walk)."""
    moment = datetime.fromisoformat(spec["anchor"]) + timedelta(seconds=steps * spec["step"])
    return tagged("date" if spec["tag"] == "date" else "datetime", moment, bool(spec.get("tz")))


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #

def _duration(seconds: int) -> str:
    for unit, size in (("days", DAY), ("hours", 3600), ("minutes", 60)):
        if seconds and seconds % size == 0:
            return f"timedelta({unit}={seconds // size})"
    return f"timedelta(seconds={seconds})"


def render(value: dict, language: str) -> str:
    kind, text = value.get("$"), str(value.get("v"))
    if kind == "td":
        return _duration(int(value["v"])) if language == "python" else str(int(value["v"]) * 1000)
    if language != "python":
        if kind == "time":
            return '"' + text[:5] + '"'
        if kind == "date":
            return f'new Date("{text}T00:00:00' + ('Z")' if value.get("tz") else '")')
        return f'new Date("{text}' + ('Z")' if value.get("tz") else '")')
    moment = moment_of(value)
    if moment is None:
        return text
    if kind == "date":
        return f"date({moment.year}, {moment.month}, {moment.day})"
    if kind == "time":
        return f"time({moment.hour}, {moment.minute}" + (f", {moment.second})" if moment.second else ")")
    parts = [moment.year, moment.month, moment.day, moment.hour, moment.minute]
    parts += [moment.second] if moment.second else []
    return "datetime(" + ", ".join(str(p) for p in parts) + (", tzinfo=timezone.utc)" if value.get("tz") else ")")


__all__ = ["ANCHOR", "DAY", "TEMPORAL_KINDS", "TimeFacts", "earlier", "explore_spec", "moment_of", "render", "samples",
           "step_value", "tagged"]
