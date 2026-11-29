"""
Dates by code: absolute dates written in a memory, relative dates said in a request. No model, no clock in the parser.

Audit 2026-10-30: "sai cosa facciamo domani ?" did not find user-travel-plan-oct-31, because "domani" shares nothing,
as text or as a vector, with "31 ottobre".

dates_in_text(text, anchor)   the dates written in a text: ISO, dd/mm/yyyy, "31 ottobre [2026]", "October 31[, 2026]".
                              A date with no year is its first occurrence on or after anchor.
said_dates(text, today)       (language, dates) of what a request says relatively: oggi, domani, dopodomani, ieri, this
                              weekend, tra N giorni, venerdì, venerdì scorso (en, it, fr, de, es). Written dates count.
date_forms(day, language)     the same day as a memory would write it, to add to a search.
"""

from __future__ import annotations

import functools
import re
from datetime import date, timedelta
from types import SimpleNamespace

MAX_SAID_DATES = 4
MAX_DAYS_AHEAD = 60

_MONTHS = {
    "en": ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
           "december"],
    "it": ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre",
           "novembre", "dicembre"],
    "fr": ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre",
           "décembre"],
    "de": ["januar", "februar", "märz", "april", "mai", "juni", "juli", "august", "september", "oktober", "november",
           "dezember"],
    "es": ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
           "noviembre", "diciembre"],
}
_WEEKDAYS = {
    "en": ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"],
    "it": ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"],
    "fr": ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"],
    "de": ["montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag"],
    "es": ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"],
}
_MONTH_NUMBER = {name: number + 1 for names in _MONTHS.values() for number, name in enumerate(names)}
_MONTH_NUMBER.update({name[:3]: number + 1 for number, name in enumerate(_MONTHS["en"])
                      if name[:3] not in ("mar", "may")})     # "mar" is also Tuesday and the sea in Italian
_MONTH_WORDS = "|".join(sorted(_MONTH_NUMBER, key=len, reverse=True))
_WRITTEN_PATTERN = (
    r"(?<![\d-])(?P<iso_y>20\d\d)-(?P<iso_m>\d\d)-(?P<iso_d>\d\d)(?!\d)"
    r"|(?<![\d/])(?P<num_d>\d{1,2})/(?P<num_m>\d{1,2})/(?P<num_y>20\d\d)(?!\d)"
    rf"|(?<![\d/-])(?P<d1>\d{{1,2}})(?:st|nd|rd|th|°|º|\.)?\s+(?:de\s+|di\s+)?(?P<m1>{_MONTH_WORDS})\b\.?"
    r"(?:,?\s+(?:de\s+)?(?P<y1>20\d\d)\b)?"
    rf"|\b(?P<m2>{_MONTH_WORDS})\.?\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?(?![\d/:])(?:,?\s+(?P<y2>20\d\d)\b)?")


def written_dates(text: str, anchor: date) -> list[tuple[date, int]]:
    """(the date, where it is written) for every date of the text, in order."""
    found = []
    for match in patterns().written.finditer(text or ""):
        parts = match.groupdict()
        if parts["iso_y"]:
            year, month, day = int(parts["iso_y"]), int(parts["iso_m"]), int(parts["iso_d"])
        elif parts["num_y"]:
            year, month, day = int(parts["num_y"]), int(parts["num_m"]), int(parts["num_d"])
        else:
            word = (parts["m1"] or parts["m2"]).lower()
            year, month = int(parts["y1"] or parts["y2"] or 0), _MONTH_NUMBER[word]
            day = int(parts["d1"] or parts["d2"])
        try:
            when = date(year or anchor.year, month, day)
            if not year and when < anchor:
                when = when.replace(year=anchor.year + 1)
        except ValueError:
            continue
        found.append((when, match.start()))
    return found


def dates_in_text(text: str, anchor: date) -> list[date]:
    return [when for when, _ in written_dates(text, anchor)]


# ------------------------------------------------------------------ what a request says relatively
_NUMBERS = {"un": 1, "una": 1, "uno": 1, "une": 1, "a": 1, "one": 1, "ein": 1, "einem": 1, "einer": 1, "due": 2,
            "two": 2, "deux": 2, "zwei": 2, "dos": 2, "tre": 3, "three": 3, "trois": 3, "drei": 3, "tres": 3, "quattro": 4,
            "four": 4, "quatre": 4, "vier": 4, "cuatro": 4, "cinque": 5, "five": 5, "cinq": 5, "fünf": 5, "cinco": 5,
            "sei": 6, "six": 6, "sechs": 6, "seis": 6, "sette": 7, "seven": 7, "sept": 7, "sieben": 7, "siete": 7,
            "dieci": 10, "ten": 10, "dix": 10, "zehn": 10, "diez": 10}
_COUNT = rf"(\d{{1,3}}|{'|'.join(sorted(_NUMBERS, key=len, reverse=True))})"

# language: {meaning: words}, the longer phrases of a language first (what matched is blanked before the next)
_PHRASES = {
    "it": ((-2, r"l'altro ieri|l'altroieri|altroieri|ieri l'altro"), (2, r"dopodomani|dopo domani"), (1, r"domani"),
           (-1, r"ieri"), (0, r"oggi|stamattina|stamani|stasera|stanotte")),
    "en": ((-2, r"the day before yesterday"), (2, r"the day after tomorrow"), (1, r"tomorrow"), (-1, r"yesterday"),
           (0, r"today|tonight|this morning|this evening")),
    "fr": ((-2, r"avant-hier"), (2, r"après-demain"), (1, r"demain"), (-1, r"hier"),
           (0, r"aujourd'hui|ce soir|ce matin")),
    "de": ((-2, r"vorgestern"), (2, r"übermorgen"), (-1, r"gestern"),
           (1, r"(?<!guten )(?<!am )(?<!heute )(?<!jeden )(?<!diesen )morgen"), (0, r"heute")),
    "es": ((-2, r"anteayer|antes de ayer"), (2, r"pasado mañana"), (-1, r"ayer"),
           (1, r"(?<!la )(?<!esta )(?<!cada )mañana"), (0, r"hoy|esta noche|esta tarde")),
}
_IN_DAYS = {"it": rf"(?:tra|fra) {_COUNT} (giorn[oi]|settiman[ae])", "en": rf"in {_COUNT} (days?|weeks?)",
            "fr": rf"dans {_COUNT} (jours?|semaines?)", "de": rf"in {_COUNT} (tag(?:en)?|woche(?:n)?)",
            "es": rf"(?:en|dentro de) {_COUNT} (días?|semanas?)"}
_WEEKEND = {"it": r"weekend|week-end|fine settimana", "en": r"weekend|week-end", "fr": r"week-end|weekend",
            "de": r"wochenende", "es": r"fin de semana"}
_NEXT_WORDS = r"prossim[oa]|next|prochain|nächste[nrs]?|próxim[oa]"
_LAST_WORDS = r"scors[oa]|last|dernier|letzte[nrs]?|pasad[oa]"


def _compiled(pattern: str) -> re.Pattern:
    return re.compile(rf"(?<![\w-])(?:{pattern})(?![\w-])", re.IGNORECASE)


def _weekday_words(language: str, name: str) -> str:
    return f"{name}|{name[:-1]}i" if language == "it" and name.endswith("ì") else name


@functools.cache
def patterns() -> SimpleNamespace:
    """The 72 compiled patterns, built at their first use (about 45 ms: never on the engine's start-up path; the
    warm-up builds them in a thread, engine/app/warm_up.py)."""
    return SimpleNamespace(
        written=re.compile(_WRITTEN_PATTERN, re.IGNORECASE),
        offsets={language: [(days, _compiled(words)) for days, words in phrases]
                 for language, phrases in _PHRASES.items()},
        spans={language: _compiled(words) for language, words in _IN_DAYS.items()},
        weekends={language: _compiled(rf"(?:(?:{_NEXT_WORDS}) )?(?:{words})(?: (?:{_NEXT_WORDS}))?")
                  for language, words in _WEEKEND.items()},
        weekdays={language: [_compiled(rf"(?:(?P<before>{_NEXT_WORDS}|{_LAST_WORDS}) )?"
                                       rf"(?:{_weekday_words(language, name)})(?: (?P<after>{_NEXT_WORDS}|{_LAST_WORDS}))?")
                             for name in names] for language, names in _WEEKDAYS.items()},
        last=re.compile(_LAST_WORDS, re.IGNORECASE))


def _weekend(today: date, following: bool) -> list[date]:
    if today.weekday() == 6 and not following:
        return [today]
    saturday = today + timedelta(days=(5 - today.weekday()) % 7)
    if following and today.weekday() >= 5:
        saturday += timedelta(days=7)
    return [saturday, saturday + timedelta(days=1)]


def _weekday(weekday: int, today: date, last: bool) -> date:
    if last:
        return today - timedelta(days=(today.weekday() - weekday - 1) % 7 + 1)
    return today + timedelta(days=(weekday - today.weekday() - 1) % 7 + 1)      # memory_dates: said today, in a week


def said_dates(text: str, today: date) -> tuple[str, list[date]]:
    """The language of the first relative word and the days the request names (at most MAX_SAID_DATES)."""
    text = (text or "").replace("’", "'")
    hits: list[tuple[int, str, list[date]]] = []

    def take(pattern: re.Pattern, language: str, days_of) -> None:
        nonlocal text
        def blank(match: re.Match) -> str:
            days = days_of(match)
            if days:
                hits.append((match.start(), language, days))
            return " " * len(match.group(0))
        text = pattern.sub(blank, text)

    compiled = patterns()
    for language in compiled.offsets:
        take(compiled.spans[language], language, _in_days(today))
        take(compiled.weekends[language], language,
             lambda m: _weekend(today, bool(re.search(_NEXT_WORDS, m.group(0), re.I))))
        for offset, pattern in compiled.offsets[language]:
            take(pattern, language, lambda _m, days=offset: [today + timedelta(days=days)])
        for weekday, pattern in enumerate(compiled.weekdays[language]):
            take(pattern, language, lambda m, day=weekday: [
                _weekday(day, today, bool(compiled.last.fullmatch(m.group("before") or m.group("after") or "")))])
    hits.sort(key=lambda hit: hit[0])
    days = [day for _, _, found in hits for day in found] + dates_in_text(text, today)
    unique = list(dict.fromkeys(days))[:MAX_SAID_DATES]
    return (hits[0][1] if hits else ""), unique


def _in_days(today: date):
    def days_of(match: re.Match) -> list[date]:
        count = match.group(1).lower()
        number = int(count) if count.isdigit() else _NUMBERS[count]
        days = number * (7 if match.group(2).lower().startswith(("sett", "week", "sem", "woche")) else 1)
        return [today + timedelta(days=days)] if days <= MAX_DAYS_AHEAD else []
    return days_of


def date_forms(day: date, language: str = "") -> list[str]:
    """The day as a memory would write it: always ISO and English, and in the language of the request."""
    forms = [day.isoformat(), f"{_WEEKDAYS['en'][day.weekday()].title()} {_MONTHS['en'][day.month - 1].title()} "
                              f"{day.day} {day.year}"]
    if language in _MONTHS and language != "en":
        forms.append(f"{_WEEKDAYS[language][day.weekday()]} {day.day} {_MONTHS[language][day.month - 1]} {day.year}")
    return forms


__all__ = ["date_forms", "dates_in_text", "said_dates", "written_dates"]
