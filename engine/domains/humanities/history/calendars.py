"""
Calendar conversions for historians, computed exactly.

Built in (no library): the proleptic Julian and Gregorian calendars and the Julian Day Number (JDN, the integer day
count used by astronomers and chronologists: JDN 0 = 1 January 4713 BC Julian), with the integer algorithms of
Fliegel & Van Flandern / Meeus. Years are ASTRONOMICAL inside (1 BC = year 0, 2 BC = -1); a historical year "44 BC"
is converted on the way in and written back as "44 BC" on the way out (historians have no year 0).

Other calendars (Hebrew, Islamic, French republican, Persian, Coptic, Maya long count, Indian civil, Armenian,
Baha'i) come from the convertdate library WHEN IT IS INSTALLED (engine environment); otherwise the result says that
convertdate is needed instead of guessing. convertdate works with the astronomical Julian Date at midnight (JD =
JDN - 0.5), which is what is passed to it.

The Gregorian reform did not happen everywhere on the same day: REFORMS lists the switch of a few states (last
Julian day, first Gregorian day) so a date can be told in the calendar that was in force there ("old style" /
"new style"). Only well-documented switches are listed; any other state is reported as unknown (never guessed).
A Gregorian date inside a listed state's gap (5-14 October 1582 in Italy: those days were never written there), or a
date written in the calendar that was no longer / not yet in force there, gets a note.

The Tuscan styles of the year (stile fiorentino / pisano, years counted from the Incarnation, 25 March) are
"florentine" and "pisan": the day and month are those of the calendar in force in Italy (Julian until 4 October
1582, Gregorian from 15 October 1582), only the year differs. A Florentine year starts on 25 March of the modern year
of the same number (1 March 1500 fiorentino = 1 March 1501), a Pisan year on 25 March of the modern year before
(1 May 1501 pisano = 1 May 1500). Florence and Pisa kept them until the 1749 decree (1 January from 1750).
"""

from __future__ import annotations

import importlib
import math
import re
from dataclasses import dataclass

GREGORIAN, JULIAN, JDN = "gregorian", "julian", "jdn"
FLORENTINE, PISAN = "florentine", "pisan"
BUILTIN = (GREGORIAN, JULIAN, JDN, FLORENTINE, PISAN)
STYLES = (FLORENTINE, PISAN)                          # the year from 25 March (ab Incarnatione)
ITALIAN_SWITCH = ((1582, 10, 4), (1582, 10, 15))      # the calendar under the styles: last Julian, first Gregorian
# Calendars read through convertdate (module name of the library for each)
CONVERTDATE = {"hebrew": "hebrew", "islamic": "islamic", "french_republican": "french_republican",
               "persian": "persian", "coptic": "coptic", "mayan": "mayan", "indian_civil": "indian_civil",
               "armenian": "armenian", "bahai": "bahai"}
ALIASES = {"gregoriano": GREGORIAN, "giuliano": JULIAN, "julian_day": JDN, "jd": JDN, "giorno giuliano": JDN,
           "ebraico": "hebrew", "jewish": "hebrew", "islamico": "islamic", "hijri": "islamic", "egira": "islamic",
           "rivoluzionario": "french_republican", "republican": "french_republican", "french": "french_republican",
           "repubblicano": "french_republican", "persiano": "persian", "copto": "coptic", "maya": "mayan",
           "mayan_long_count": "mayan", "stile fiorentino": FLORENTINE, "fiorentino": FLORENTINE,
           "ab incarnatione": FLORENTINE, "florentine style": FLORENTINE, "stile pisano": PISAN, "pisano": PISAN,
           "pisan style": PISAN}
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

# Switch from the Julian to the Gregorian calendar: (last Julian day, first Gregorian day), each in its own calendar
REFORMS: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    "papal_states": ((1582, 10, 4), (1582, 10, 15)),
    "italy": ((1582, 10, 4), (1582, 10, 15)),
    "spain": ((1582, 10, 4), (1582, 10, 15)),
    "portugal": ((1582, 10, 4), (1582, 10, 15)),
    "poland": ((1582, 10, 4), (1582, 10, 15)),
    "france": ((1582, 12, 9), (1582, 12, 20)),
    "great_britain": ((1752, 9, 2), (1752, 9, 14)),
    "russia": ((1918, 1, 31), (1918, 2, 14)),
    "greece": ((1923, 2, 15), (1923, 3, 1)),
}
REFORM_ALIASES = {"italia": "italy", "spagna": "spain", "portogallo": "portugal", "polonia": "poland",
                  "francia": "france", "uk": "great_britain", "england": "great_britain", "britain": "great_britain",
                  "inghilterra": "great_britain", "gran bretagna": "great_britain", "russia": "russia",
                  "grecia": "greece", "stato pontificio": "papal_states", "rome": "papal_states"}


class CalendarError(ValueError):
    """A date that cannot be read or does not exist (the text says why)."""


@dataclass(frozen=True)
class Day:
    """One day as a Julian Day Number, with its Julian and Gregorian forms (astronomical years)."""
    jdn: int

    @property
    def gregorian(self) -> tuple[int, int, int]:
        return jdn_to_gregorian(self.jdn)

    @property
    def julian(self) -> tuple[int, int, int]:
        return jdn_to_julian(self.jdn)

    @property
    def weekday(self) -> str:
        return WEEKDAYS[self.jdn % 7]          # JDN 0 was a Monday


# --------------------------------------------------------------------------- #
# Exact Julian / Gregorian / JDN arithmetic (integer, valid for every day with JDN >= 0)
# --------------------------------------------------------------------------- #

def is_leap(year: int, calendar: str) -> bool:
    if calendar == JULIAN:
        return year % 4 == 0
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def days_in_month(year: int, month: int, calendar: str) -> int:
    if month == 2:
        return 29 if is_leap(year, calendar) else 28
    return 30 if month in (4, 6, 9, 11) else 31


def check(year: int, month: int, day: int, calendar: str) -> None:
    if not 1 <= month <= 12:
        raise CalendarError(f"month {month} does not exist")
    if not 1 <= day <= days_in_month(year, month, calendar):
        raise CalendarError(f"{format_date((year, month, day))} does not exist in the {calendar} calendar")


def gregorian_to_jdn(year: int, month: int, day: int) -> int:
    check(year, month, day, GREGORIAN)
    a = (14 - month) // 12
    y = year + 4800 - a
    m = month + 12 * a - 3
    return day + (153 * m + 2) // 5 + 365 * y + y // 4 - y // 100 + y // 400 - 32045


def julian_to_jdn(year: int, month: int, day: int) -> int:
    check(year, month, day, JULIAN)
    a = (14 - month) // 12
    y = year + 4800 - a
    m = month + 12 * a - 3
    return day + (153 * m + 2) // 5 + 365 * y + y // 4 - 32083


def jdn_to_gregorian(jdn: int) -> tuple[int, int, int]:
    a = jdn + 32044
    b = (4 * a + 3) // 146097
    c = a - 146097 * b // 4
    d = (4 * c + 3) // 1461
    e = c - 1461 * d // 4
    m = (5 * e + 2) // 153
    return 100 * b + d - 4800 + m // 10, m + 3 - 12 * (m // 10), e - (153 * m + 2) // 5 + 1


def jdn_to_julian(jdn: int) -> tuple[int, int, int]:
    c = jdn + 32082
    d = (4 * c + 3) // 1461
    e = c - 1461 * d // 4
    m = (5 * e + 2) // 153
    return d - 4800 + m // 10, m + 3 - 12 * (m // 10), e - (153 * m + 2) // 5 + 1


def historical_year(year: int) -> str:
    """Astronomical year -> the historians' form ("44 BC" for -43; no year 0)."""
    return f"{1 - year} BC" if year <= 0 else str(year)


def format_date(ymd: tuple[int, int, int]) -> str:
    year, month, day = ymd
    if year <= 0:                                       # "15 March 44 BC" (astronomical -43-03-15)
        return f"{day} {MONTHS[month - 1]} {historical_year(year)}"
    return f"{year:04d}-{month:02d}-{day:02d}"


# --------------------------------------------------------------------------- #
# Reading a date
# --------------------------------------------------------------------------- #

BC = re.compile(r"\s*(?:b\.?\s?c\.?(?:\s?e\.?)?|a\.?\s?c\.?(?:\s?n\.?)?|avanti\s+cristo|before\s+christ)\s*$",
                re.IGNORECASE)
ISO = re.compile(r"^\s*(-?\d{1,6})-(\d{1,2})-(\d{1,2})\s*$")
DMY_BC = re.compile(r"^\s*(\d{1,2})[/.\s-](\d{1,2})[/.\s-](\d{1,6})\s*$")


def normalise_calendar(name: str) -> str:
    text = str(name or "").strip().lower().replace("-", "_")
    text = ALIASES.get(text, ALIASES.get(text.replace("_", " "), text))
    if text not in BUILTIN and text not in CONVERTDATE:
        raise CalendarError(f"unknown calendar {name!r}: use one of " + ", ".join(BUILTIN + tuple(CONVERTDATE)))
    return text


def parse_ymd(value) -> tuple[int, int, int]:
    """
    (astronomical year, month, day) of "1582-10-04", "-43-03-15" (astronomical), "44-03-15 BC" / "15/03/44 a.C."
    (historical BC year), or a list / dict {year, month, day, bc}.
    """
    if isinstance(value, dict):
        try:
            year, month, day = int(value["year"]), int(value.get("month", 1)), int(value.get("day", 1))
        except (KeyError, TypeError, ValueError) as exc:
            raise CalendarError(f"date not readable: {value!r}") from exc
        if value.get("bc") or str(value.get("era", "")).lower() in ("bc", "bce", "ac", "a.c."):
            if year <= 0:
                raise CalendarError("a BC year starts from 1 (there is no year 0)")
            year = 1 - year
        return year, month, day
    if isinstance(value, (list, tuple)) and len(value) == 3:
        return int(value[0]), int(value[1]), int(value[2])
    text = str(value or "").strip()
    bc = bool(BC.search(text))
    text = BC.sub("", text)
    match = ISO.match(text)
    if match:
        year, month, day = (int(part) for part in match.groups())
    else:
        match = DMY_BC.match(text)
        if not match:
            raise CalendarError(f"date not readable: {value!r} (write YYYY-MM-DD, '-43-03-15' or '44-03-15 BC')")
        day, month, year = (int(part) for part in match.groups())
    if bc:
        if year <= 0:
            raise CalendarError("a BC year starts from 1 (there is no year 0)")
        year = 1 - year
    return year, month, day


def to_jdn(value, calendar: str) -> int:
    """The JDN of a date written in `calendar` (convertdate for the non-built-in calendars)."""
    calendar = normalise_calendar(calendar)
    if calendar == JDN:
        try:
            return math.floor(float(str(value).strip()) + (0.5 if "." in str(value) else 0))
        except ValueError as exc:
            raise CalendarError(f"not a Julian Day Number: {value!r}") from exc
    if calendar == GREGORIAN:
        return gregorian_to_jdn(*parse_ymd(value))
    if calendar == JULIAN:
        return julian_to_jdn(*parse_ymd(value))
    if calendar in STYLES:
        return style_to_jdn(parse_ymd(value), calendar)
    module = convertdate_module(calendar)
    parts = value if isinstance(value, (list, tuple)) else [p for p in re.split(r"[\s/.,-]+", str(value)) if p]
    try:
        jd = module.to_jd(*[int(p) for p in parts])
    except (TypeError, ValueError) as exc:
        raise CalendarError(f"date not valid in the {calendar} calendar: {value!r} ({exc})") from exc
    return int(jd + 0.5)


def convertdate_module(calendar: str):
    """The convertdate module of a calendar; CalendarError when the library is not installed."""
    try:
        return importlib.import_module(f"convertdate.{CONVERTDATE[calendar]}")
    except ImportError as exc:
        raise CalendarError(f"the {calendar} calendar needs the convertdate library, which is not installed") from exc


def from_jdn(jdn: int, calendar: str):
    """The date of a JDN in `calendar`: (year, month, day) for the built-in ones, convertdate's tuple otherwise."""
    calendar = normalise_calendar(calendar)
    if calendar == JDN:
        return jdn
    if calendar == GREGORIAN:
        return jdn_to_gregorian(jdn)
    if calendar == JULIAN:
        return jdn_to_julian(jdn)
    if calendar in STYLES:
        return jdn_to_style(jdn, calendar)
    return tuple(convertdate_module(calendar).from_jd(jdn - 0.5))


def show(value, calendar: str) -> str:
    if calendar == JDN:
        return str(value)
    if calendar in (GREGORIAN, JULIAN):
        return format_date(value)
    if calendar in STYLES:
        return f"{format_date(value)} ({'stile fiorentino' if calendar == FLORENTINE else 'stile pisano'})"
    return "-".join(str(part) for part in value)


# --------------------------------------------------------------------------- #
# The Tuscan styles of the year (from 25 March)
# --------------------------------------------------------------------------- #

def _modern_year(year: int, month: int, day: int, style: str) -> int:
    before_lady_day = (month, day) < (3, 25)
    if style == FLORENTINE:
        return year + 1 if before_lady_day else year
    return year if before_lady_day else year - 1


def style_to_jdn(ymd: tuple[int, int, int], style: str) -> int:
    """The JDN of a date written in the Florentine / Pisan style (the Italian calendar in force under it)."""
    year, month, day = ymd
    label = (_modern_year(year, month, day, style), month, day)
    last_julian, first_gregorian = ITALIAN_SWITCH
    if label <= last_julian:
        return julian_to_jdn(*label)
    if label >= first_gregorian:
        return gregorian_to_jdn(*label)
    raise CalendarError(f"{format_date(ymd)} did not exist in Italy: the day after 4 October 1582 (Julian) was "
                        "15 October 1582 (Gregorian)")


def jdn_to_style(jdn: int, style: str) -> tuple[int, int, int]:
    """A day written in the Florentine / Pisan style."""
    year, month, day = jdn_to_julian(jdn) if jdn < gregorian_to_jdn(*ITALIAN_SWITCH[1]) else jdn_to_gregorian(jdn)
    if style == FLORENTINE:
        return (year - 1 if (month, day) < (3, 25) else year), month, day
    return (year if (month, day) < (3, 25) else year + 1), month, day


# --------------------------------------------------------------------------- #
# The Gregorian reform
# --------------------------------------------------------------------------- #

def reform_of(state: str) -> tuple[str, tuple] | None:
    key = str(state or "").strip().lower()
    key = REFORM_ALIASES.get(key, key.replace(" ", "_"))
    return (key, REFORMS[key]) if key in REFORMS else None


def calendar_in_force(jdn: int, state: str) -> str:
    """'julian' / 'gregorian' in that state on that day; '' when the state's switch is not listed."""
    found = reform_of(state)
    if found is None:
        return ""
    _, (_, first_gregorian) = found
    return GREGORIAN if jdn >= gregorian_to_jdn(*first_gregorian) else JULIAN


def reform_notes(value, source: str, state: str = "") -> list[str]:
    """
    The Gregorian reform seen from a written date: a Gregorian day inside the gap of the state (with no state: of
    the first states, 5-14 October 1582) never existed there; a Gregorian date before the state's switch is
    proleptic there; a Julian date after it was no longer the calendar in force.
    """
    if source not in (GREGORIAN, JULIAN):
        return []
    found = reform_of(state) if state else ("the first states of the reform (Papal States, Italy, Spain, Portugal, "
                                            "Poland)", REFORMS["italy"])
    if found is None:
        return []
    where, (last_julian, first_gregorian) = found
    where = where.replace("_", " ")
    label = parse_ymd(value)
    switch = f"the day after {format_date(last_julian)} (Julian) was {format_date(first_gregorian)} (Gregorian)"
    if source == GREGORIAN and last_julian < label < first_gregorian:
        return [f"this Gregorian date never existed in {where}: {switch}"]
    if not state:
        return []
    if source == GREGORIAN and label < first_gregorian:
        return [f"{where} still used the Julian calendar on that day (old style): {switch}"]
    if source == JULIAN and label > last_julian:
        return [f"{where} no longer used the Julian calendar on that day (new style): {switch}"]
    return []


def convert(value, source: str, targets: list[str] | None = None, state: str = "") -> dict:
    """
    Every requested form of one date: {"jdn", "weekday", "results": {calendar: text}, "unavailable": {calendar:
    reason}, "in_force": calendar in that state ("" unknown), "notes"}.
    """
    source = normalise_calendar(source)
    jdn = to_jdn(value, source)
    if jdn < 0:
        raise CalendarError("dates before 1 January 4713 BC (Julian) are outside the Julian Day count")
    wanted = [normalise_calendar(t) for t in (targets or [GREGORIAN, JULIAN, JDN])]
    results, unavailable = {}, {}
    for calendar in dict.fromkeys(wanted):
        try:
            results[calendar] = show(from_jdn(jdn, calendar), calendar)
        except CalendarError as exc:
            unavailable[calendar] = str(exc)
    notes = []
    in_force = calendar_in_force(jdn, state) if state else ""
    if state and not in_force:
        notes.append(f"the calendar reform of {state!r} is not in CarlEgid's table: check a source")
    notes += reform_notes(value, source, state)
    gregorian = jdn_to_gregorian(jdn)
    if gregorian < (1582, 10, 15) and GREGORIAN in results:
        notes.append("the Gregorian date before 15 October 1582 is PROLEPTIC (the calendar did not exist yet)")
    return {"jdn": jdn, "weekday": Day(jdn).weekday, "results": results, "unavailable": unavailable,
            "in_force": in_force, "notes": notes}
