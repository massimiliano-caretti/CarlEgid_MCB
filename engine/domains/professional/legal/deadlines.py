"""
Deadline calculator of Italian law: the computation of a term with the rule applied at every step.

compute_deadline(start, amount, unit, kind, ...) counts a term of days, months or years from the event (or back
from it) and returns the last useful day with the list of the rules it applied:

  dies a quo     the day of the event is not counted (art. 155 c. 1 c.p.c.; art. 2963 c. 2 c.c.)
  months/years   by the common calendar: the same day number of the final month, or its last day when that day does
                 not exist (art. 155 c. 2 c.p.c.; art. 2963 c. 4 c.c.)
  free term      ("termine libero") neither the first nor the last day count: one more day
  August         procedural terms are suspended from 1 to 31 August (art. 1 L. 742/1969, as amended by
                 D.L. 132/2014): the days of August are not counted; a term that would start in August starts on
                 1 September
  holiday        procedural: a term ending on a holiday or a Saturday moves to the next working day (art. 155 c. 4
                 and 5 c.p.c.); substantive: a term ending on a holiday moves to the next non-holiday day
                 (art. 2963 c. 3 c.c., art. 1187 c.c.); Saturdays are not holidays for substantive terms
  backward       a term counted back from a date (e.g. "20 days before the hearing") moves to the PREVIOUS working day
                 when it ends on a holiday (the prevailing reading: the term must stay whole)

Holidays: the national ones (L. 260/1949 and later laws, Easter Monday included; 4 October from 2026) plus the dates
the caller gives (the patron saint of the court's town is a holiday there and nowhere else: the calculator cannot
know it). The special regimes it does NOT model (labour cases without the August suspension, urgent matters, hours,
criminal terms with detained defendants, tax payment rules...) are reported, never silently ignored.
Pure functions, no I/O: everything is unit-testable.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, timedelta

DAYS, MONTHS, YEARS = "days", "months", "years"
UNITS = (DAYS, MONTHS, YEARS)
PROCEDURAL, SUBSTANTIVE = "procedural", "substantive"
KINDS = (PROCEDURAL, SUBSTANTIVE)
AFTER, BEFORE = "after", "before"
MAX_AMOUNT = {DAYS: 3650 * 3, MONTHS: 12 * 30, YEARS: 30}
SUSPENSION_DAYS = 31                    # 1-31 August

# Fixed national holidays (month, day, name)
FIXED_HOLIDAYS = ((1, 1, "New Year's Day"), (1, 6, "Epiphany"), (4, 25, "Liberation Day"), (5, 1, "Labour Day"),
                  (6, 2, "Republic Day"), (8, 15, "Assumption"), (11, 1, "All Saints"), (12, 8, "Immaculate Conception"),
                  (12, 25, "Christmas"), (12, 26, "St Stephen"))
ST_FRANCIS_FROM = 2026                  # 4 October national holiday again from 2026 (law of October 2025)

# Special regimes the calculator does not model: (pattern on the caller's `matter`, what to say)
SPECIAL_RULES = (
    (r"lavor|labou?r|employment|previdenz|social security|licenziament|dismissal",
     "labour and social security disputes are NOT covered by the August suspension (art. 3 L. 742/1969): "
     "recompute with august_suspension=false"),
    (r"cautelar|urgen|precautionary|sequestr|provvedimento d'urgenza|art\.? ?700",
     "urgent and precautionary matters (art. 92 R.D. 12/1941) run in August: check whether the suspension applies"),
    (r"penal|criminal|detenut|detained|arrest|misur[ae] cautelar",
     "criminal terms have their own rules (no suspension with detained defendants, terms in hours): check the code "
     "of criminal procedure"),
    (r"tribut|fiscal|tax|f24|imposte|agenzia delle entrate|accertamento",
     "tax terms have their own rules (payments moved by specific laws, the suspension for tax assessments): check "
     "the tax provision"),
    (r"amministrativ|tar\b|consiglio di stato|administrative",
     "administrative proceedings (c.p.a.) have their own computation rules: check art. 52 c.p.a."),
    (r"fallim|insolvenz|crisi d'impresa|liquidazione giudiziale|bankrupt",
     "insolvency proceedings have their own term rules: check the insolvency code"),
    (r"\bor[ea]\b|hours?\b",
     "terms in hours are not computed: they run from hour to hour"),
)
GENERIC_LIMITS = ("local holidays (the patron saint of the town of the court or office) are applied only when given "
                  "in extra_holidays",
                  "a specific law can set a different computation: check the provision that sets the term")


@dataclass
class Deadline:
    start: date
    end: date
    amount: int
    unit: str
    kind: str
    direction: str
    rules: list[str] = field(default_factory=list)          # the rules applied, in order
    skipped: list[str] = field(default_factory=list)        # holidays / weekend days the end moved over
    suspended: list[str] = field(default_factory=list)      # the suspension periods counted out
    warnings: list[str] = field(default_factory=list)       # special regimes and limits

    def as_dict(self) -> dict:
        return {"start": self.start.isoformat(), "deadline": self.end.isoformat(),
                "weekday": calendar.day_name[self.end.weekday()], "amount": self.amount, "unit": self.unit,
                "kind": self.kind, "direction": self.direction, "rules_applied": self.rules,
                "moved_over": self.skipped, "suspended_periods": self.suspended, "not_covered": self.warnings}


def easter(year: int) -> date:
    """Gregorian Easter Sunday (anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    lucky = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * lucky) // 451
    month = (h + lucky - 7 * m + 114) // 31
    day = (h + lucky - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def holidays(year: int, extra: tuple[date, ...] | list[date] = ()) -> dict[date, str]:
    """The national holidays of a year (Easter and Easter Monday included) plus the extra dates of that year."""
    found = {date(year, month, day): name for month, day, name in FIXED_HOLIDAYS}
    sunday = easter(year)
    found[sunday] = "Easter"
    found[sunday + timedelta(days=1)] = "Easter Monday"
    if year >= ST_FRANCIS_FROM:
        found[date(year, 10, 4)] = "St Francis of Assisi"
    for day in extra:
        if day.year == year:
            found.setdefault(day, "local holiday (given)")
    return found


def parse_date(value) -> date:
    """'2026-10-11' / '11/10/2026' / '11.10.2026' -> date; ValueError otherwise."""
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    found = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if found:
        return date(int(found.group(1)), int(found.group(2)), int(found.group(3)))
    found = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", text)
    if found:                                                       # Italian order: day / month / year
        return date(int(found.group(3)), int(found.group(2)), int(found.group(1)))
    raise ValueError(f"not a date: {text!r} (use YYYY-MM-DD)")


def add_months(day: date, months: int) -> date:
    """Same day number `months` later (or earlier); the last day of the month when that day does not exist."""
    index = day.year * 12 + (day.month - 1) + months
    year, month = divmod(index, 12)
    last = calendar.monthrange(year, month + 1)[1]
    return date(year, month + 1, min(day.day, last))


def _in_august(day: date) -> bool:
    return day.month == 8


def _raw_end(start: date, amount: int, unit: str, sign: int) -> date:
    if unit == DAYS:
        return start + timedelta(days=sign * amount)
    return add_months(start, sign * amount * (12 if unit == YEARS else 1))


def _suspend_forward(start: date, end: date, deadline: Deadline) -> date:
    """Adds 31 days for every August inside (start, end]; repeats while the longer term reaches a new August."""
    counted: set[int] = set()
    while True:
        years = [y for y in range(start.year, end.year + 1)
                 if y not in counted and date(y, 8, 1) > start and date(y, 8, 1) <= end]
        if not years:
            return end
        for year in years:
            counted.add(year)
            end += timedelta(days=SUSPENSION_DAYS)
            deadline.suspended.append(f"{year}-08-01..{year}-08-31")


def _suspend_backward(start: date, end: date, deadline: Deadline) -> date:
    counted: set[int] = set()
    while True:
        years = [y for y in range(end.year, start.year + 1)
                 if y not in counted and date(y, 8, 31) < start and date(y, 8, 31) >= end]
        if not years:
            return end
        for year in years:
            counted.add(year)
            end -= timedelta(days=SUSPENSION_DAYS)
            deadline.suspended.append(f"{year}-08-01..{year}-08-31")


def _closed(day: date, kind: str, extra: tuple[date, ...]) -> str:
    """Why the day cannot be the last day ('' = it can)."""
    name = holidays(day.year, extra).get(day)
    if name:
        return name
    if day.weekday() == 6:
        return "Sunday"
    if day.weekday() == 5 and kind == PROCEDURAL:
        return "Saturday"
    return ""


def special_warnings(matter: str) -> list[str]:
    """What the calculator does not model for this matter (+ the generic limits)."""
    text = str(matter or "").lower()
    found = [say for pattern, say in SPECIAL_RULES if text and re.search(pattern, text)]
    if text and not found:
        found.append(f"special rules of '{matter}' are not known to the calculator: check the provision of that "
                     "matter")
    return found + list(GENERIC_LIMITS)


def compute_deadline(start, amount: int, unit: str = DAYS, kind: str = PROCEDURAL, direction: str = AFTER, *,
                     august_suspension: bool | None = None, free: bool = False, matter: str = "",
                     extra_holidays=()) -> Deadline:
    """
    The last useful day of a term. august_suspension None = on for procedural terms, off for substantive ones.
    Raises ValueError on a bad input (unit, kind, direction, amount, dates).
    """
    start = parse_date(start)
    if unit not in UNITS:
        raise ValueError(f"unit must be one of {', '.join(UNITS)}")
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    if direction not in (AFTER, BEFORE):
        raise ValueError("direction must be 'after' or 'before'")
    amount = int(amount)
    if amount <= 0 or amount > MAX_AMOUNT[unit]:
        raise ValueError(f"amount must be between 1 and {MAX_AMOUNT[unit]} {unit}")
    extra = tuple(parse_date(d) for d in (extra_holidays or ()))
    suspend = (kind == PROCEDURAL) if august_suspension is None else bool(august_suspension)
    sign = 1 if direction == AFTER else -1
    deadline = Deadline(start, start, amount, unit, kind, direction, warnings=special_warnings(matter))
    rules = deadline.rules
    rules.append("the day of the event is not counted (dies a quo non computatur: art. 155 c. 1 c.p.c., "
                 "art. 2963 c. 2 c.c.)" if direction == AFTER else
                 "counted back from the reference date, which is not counted")
    origin = start
    if suspend and _in_august(start):
        origin = date(start.year, 8, 31) if direction == AFTER else date(start.year, 8, 1)
        rules.append("the event falls in the August suspension: the count starts "
                     + ("on 1 September" if direction == AFTER else "from 31 July"))
    end = _raw_end(origin, amount, unit, sign)
    if unit != DAYS:
        rules.append("months / years by the common calendar: the same day number of the final month, or its last day "
                     "when that day does not exist (art. 155 c. 2 c.p.c., art. 2963 c. 4 c.c.)")
    if free:
        end += timedelta(days=sign)
        rules.append("free term (termine libero): the final day is not counted either, one more day")
    if suspend:
        end = (_suspend_forward if direction == AFTER else _suspend_backward)(origin, end, deadline)
        rules.append("August suspension of procedural terms, 1-31 August not counted (art. 1 L. 742/1969, "
                     "as amended by D.L. 132/2014)"
                     + ("" if deadline.suspended else ": no August inside this term"))
    else:
        rules.append("no August suspension (substantive term, or turned off)")
    step = timedelta(days=sign)
    while (why := _closed(end, kind, extra)):
        deadline.skipped.append(f"{end.isoformat()} ({why})")
        end += step
    if deadline.skipped:
        if direction == BEFORE:
            rules.append("the term ended on a holiday: moved back to the previous working day (backward term: "
                         "prevailing reading, verify)")
        elif kind == PROCEDURAL:
            rules.append("the term ended on a holiday or a Saturday: moved to the next working day (art. 155 c. 4 "
                         "and 5 c.p.c.)")
        else:
            rules.append("the term ended on a holiday: moved to the next non-holiday day (art. 2963 c. 3 c.c., "
                         "art. 1187 c.c.)")
    deadline.end = end
    return deadline


def render(deadline: Deadline) -> str:
    """The readable result: the date, the steps, what was not covered."""
    data = deadline.as_dict()
    lines = [f"Deadline: {data['deadline']} ({data['weekday']}) — {deadline.amount} {deadline.unit} "
             f"{deadline.direction} {deadline.start.isoformat()}, {deadline.kind} term",
             "Rules applied:"]
    lines += [f"  - {rule}" for rule in deadline.rules]
    if deadline.suspended:
        lines.append("Suspended periods not counted: " + ", ".join(deadline.suspended))
    if deadline.skipped:
        lines.append("Days the end moved over: " + ", ".join(deadline.skipped))
    lines.append("Not covered by the calculator:")
    lines += [f"  - {warning}" for warning in deadline.warnings]
    return "\n".join(lines)
