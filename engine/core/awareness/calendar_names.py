"""
Weekday and month names of the languages CarlEgid chats in (Multilingual model-output data), and the calendar line
of the turn note. Live 2026-10-29/31: with the right date in the note the model still wrote "venerdì 29" and "Domani
(sabato)": a small model computes weekdays badly, so the line gives them to read.

A date that reaches a prompt is written in the turn's language (their talk of 22 November 2026, 18:48: the talk's
system prompt said "It is now Sunday 22 November 2026 ... at this hour of Sunday" and an Italian line read "godiamoci
questo Sunday 22 novembre"): spoken_date / weekday_name / month_name take the language, and without one the language
of this turn or talk (dates_in, a ContextVar each turn and talk task sets; English outside them).
"""

from __future__ import annotations

from contextvars import ContextVar
from datetime import date, datetime, timedelta

CALENDAR_DAYS = 7
CALENDAR_LABEL = "- Calendar (read weekdays here, never compute them):"

WEEKDAYS = {
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    "it": ("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"),
    "fr": ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"),
    "de": ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"),
    "es": ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"),
}
WEEKDAYS_SHORT = {
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
    "it": ("lun", "mar", "mer", "gio", "ven", "sab", "dom"),
    "fr": ("lun", "mar", "mer", "jeu", "ven", "sam", "dim"),
    "de": ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"),
    "es": ("lun", "mar", "mié", "jue", "vie", "sáb", "dom"),
}
MONTHS = {
    "en": ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"),
    "it": ("gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre",
           "novembre", "dicembre"),
    "fr": ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
           "novembre", "décembre"),
    "de": ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November",
           "Dezember"),
    "es": ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
           "noviembre", "diciembre"),
}
MONTHS_SHORT = {
    "en": ("Jan", "Feb", "Mar", "Apr", "Jun", "Jul", "Aug", "Sep", "Sept", "Oct", "Nov", "Dec"),
    "it": ("gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"),
    "fr": ("janv", "févr", "avr", "juil", "sept", "oct", "nov", "déc"),
    "de": ("Jan", "Feb", "Mär", "Apr", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"),
    "es": ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"),
}


# a language's name as the prompts write it ("Italian", "italiano") -> its code
NAMED = {"english": "en", "italian": "it", "italiano": "it", "french": "fr", "français": "fr", "francais": "fr",
         "german": "de", "deutsch": "de", "spanish": "es", "español": "es", "espanol": "es"}
_TURN: ContextVar[str | None] = ContextVar("carlegid_date_language", default=None)


def _language(code: str | None) -> str:
    base = str(code or "").strip().lower().replace("_", "-").split("-")[0]
    base = NAMED.get(base, base)
    return base if base in WEEKDAYS else "en"


def dates_in(language: str | None) -> None:
    """The language the dates of this turn's (or talk's) prompts are written in (a code or a name; None: English)."""
    _TURN.set(_language(language) if language else None)


def date_language(language: str | None = None) -> str:
    """`language` as a code, else this turn's (dates_in), else English."""
    return _language(language or _TURN.get())


def weekday_name(moment: date, language: str | None = None) -> str:
    return WEEKDAYS[date_language(language)][moment.weekday()]


def month_name(moment: date, language: str | None = None) -> str:
    return MONTHS[date_language(language)][moment.month - 1]


def weekday_short(moment: date, language: str | None = None) -> str:
    return WEEKDAYS_SHORT[date_language(language)][moment.weekday()]


def spoken_date(moment: date, language: str | None = None, weekday: bool = True, year: bool = False) -> str:
    """"domenica 22 novembre 2026" / "Sunday 22 November 2026" (the weekday and the year as asked)."""
    code = date_language(language)
    words = f"{moment.day} {MONTHS[code][moment.month - 1]}" + (f" {moment.year}" if year else "")
    return f"{WEEKDAYS[code][moment.weekday()]} {words}" if weekday else words


def today_marker(now: datetime, language: str | None = "en") -> str:
    """The words of today's Calendar line that say which day it was written for."""
    code = _language(language)
    return f"; today {WEEKDAYS[code][now.weekday()]} {now.day} {MONTHS[code][now.month - 1]};"


def calendar_line(now: datetime, language: str | None = "en") -> str:
    """Yesterday, today, tomorrow and the following days to a week from now, in the chat's language."""
    code = _language(language)

    def day(moment: datetime) -> str:
        return f"{WEEKDAYS[code][moment.weekday()]} {moment.day}"

    def dated(moment: datetime) -> str:
        return f"{day(moment)} {MONTHS[code][moment.month - 1]}"

    later = [now + timedelta(days=offset) for offset in range(2, CALENDAR_DAYS + 1)]
    # the month only where it changes and at the end: the line is written in every turn note
    rest = [dated(moment) if i + 1 == len(later) or later[i + 1].month != moment.month else day(moment)
            for i, moment in enumerate(later)]
    return (f"{CALENDAR_LABEL} yesterday {dated(now - timedelta(days=1))}; today {dated(now)}; "
            f"tomorrow {dated(now + timedelta(days=1))}; then {', '.join(rest)}")
