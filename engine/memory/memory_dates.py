"""
Dates in the memories the extractor writes: the weekday told, and a weekday that contradicts its date corrected.

Live 2026-10-24 (a Saturday): the owner wrote "sabato prossimo dovrò partire per l'Italia"; the extractor, told only
"Today is 2026-10-24", saved "User will leave Oxford on Saturday (October 25, 2026)", a Sunday, the day after.
A small model does not count weekdays from an ISO date.

today_line(day)       "Saturday 24 October 2026 (2026-10-24)": the prompt's today, with its weekday
calendar(day)         the next CALENDAR_DAYS days ("Sun 25 Oct, Mon 26 Oct, ..."), read instead of counted
fix_weekdays(text, day) -> (text, [(wrong, right)])
  "Saturday (October 25, 2026)", "Wednesday, October 28", "sabato 25 ottobre 2026": when the weekday and the date
  disagree, the weekday is what the person said (a model writes the weekday from the words and computes the date),
  so the date becomes the first day AFTER today with that weekday (said on a Saturday, "next Saturday" is in a week).
  English and Italian forms; a weekday that agrees, a date already past or beyond the calendar is left as it is.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from engine.core.awareness.time_awareness import MONTHS, WEEKDAYS, WEEKDAYS_SHORT

CALENDAR_DAYS = 14
IT_WEEKDAYS = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
IT_MONTHS = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre",
             "novembre", "dicembre"]
_EN_DAY = "|".join(WEEKDAYS)
_EN_MONTH = "|".join(MONTHS)
EN_DATE = re.compile(rf"\b({_EN_DAY})\b(\W{{1,3}})(?:({_EN_MONTH})\s+(\d{{1,2}})|(\d{{1,2}})\s+({_EN_MONTH}))"
                     rf"(,?\s+(\d{{4}}))?", re.IGNORECASE)
IT_DATE = re.compile(rf"\b({'|'.join(IT_WEEKDAYS)}|{'|'.join(d[:-1] + 'i' for d in IT_WEEKDAYS[:5])})\b(\W{{1,3}})"
                     rf"(\d{{1,2}})\s+({'|'.join(IT_MONTHS)})(\s+(\d{{4}}))?", re.IGNORECASE)


def today_line(day: date) -> str:
    return f"{WEEKDAYS[day.weekday()]} {day.day} {MONTHS[day.month - 1]} {day.year} ({day.isoformat()})"


def calendar(day: date, days: int = CALENDAR_DAYS) -> str:
    following = (day + timedelta(days=n) for n in range(1, days + 1))
    return ", ".join(f"{WEEKDAYS_SHORT[d.weekday()]} {d.day} {MONTHS[d.month - 1][:3]}" for d in following)


def _next(weekday: int, today: date) -> date:
    return today + timedelta(days=(weekday - today.weekday() - 1) % 7 + 1)


def _checked(weekday: int, month: int, number: int, year: int | None, today: date) -> date | None:
    """The corrected date, or None when the stated one agrees, is not a date, or is already past."""
    try:
        stated = date(year or today.year, month, number)
    except ValueError:
        return None
    if year is None and stated < today:
        stated = date(today.year + 1, month, number) if (month, number) != (2, 29) else stated
    if stated.weekday() == weekday or stated < today or (stated - today).days > CALENDAR_DAYS:
        return None                               # a far date: which of the two is wrong cannot be told
    return _next(weekday, today)


def fix_weekdays(text: str, today: date) -> tuple[str, list[tuple[str, str]]]:
    changes: list[tuple[str, str]] = []

    def english(match: re.Match) -> str:
        name, gap, month_a, number_a, number_b, month_b, year_part, year = match.groups()
        month = [m.lower() for m in MONTHS].index((month_a or month_b).lower()) + 1
        right = _checked([d.lower() for d in WEEKDAYS].index(name.lower()), month, int(number_a or number_b),
                         int(year) if year else None, today)
        if right is None:
            return match.group(0)
        when = (f"{MONTHS[right.month - 1]} {right.day}" if month_a else f"{right.day} {MONTHS[right.month - 1]}")
        fixed = f"{name}{gap}{when}" + (f"{year_part[:-4]}{right.year}" if year_part else "")
        changes.append((match.group(0), fixed))
        return fixed

    def italian(match: re.Match) -> str:
        name, gap, number, month_name, year_part, year = match.groups()
        weekday = next(i for i, d in enumerate(IT_WEEKDAYS) if name.lower() in (d, d[:-1] + "i"))
        right = _checked(weekday, IT_MONTHS.index(month_name.lower()) + 1, int(number), int(year) if year else None,
                         today)
        if right is None:
            return match.group(0)
        fixed = f"{name}{gap}{right.day} {IT_MONTHS[right.month - 1]}" + (f"{year_part[:-4]}{right.year}"
                                                                          if year_part else "")
        changes.append((match.group(0), fixed))
        return fixed

    return IT_DATE.sub(italian, EN_DATE.sub(english, text or "")), changes


__all__ = ["CALENDAR_DAYS", "calendar", "fix_weekdays", "today_line"]
