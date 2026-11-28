"""
Natural-language dates in a chat archive query ("ieri", "last week", "a marzo", "5 ottobre", "2025", "letzte Woche"...).

parse_date_query(text, now) finds ONE date expression in the text, in any of the 9 interface languages
(en, it, fr, es, de, pt, ru, zh, ja), and returns the period it means as [start, end) in the time zone of
`now`, together with the text without the expression (what remains is searched as words).

Rules:
  - relative periods (today, yesterday, this/last week, this/last month, this/last year, N days/weeks/months ago,
    the last N days) are computed from `now`; weeks start on Monday;
  - a month or a day without a year is its most recent occurrence that is not in the future;
  - a bare month name counts as a date only with a preposition ("a marzo", "in March", "im Mai"), a day or a year
    next to it, or when it is the whole query: "mai" in "non compare mai" stays a word;
  - a bare year counts only between 2000 and the current year.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

# --------------------------------------------------------------------------- #
# Vocabulary
# --------------------------------------------------------------------------- #

# month number -> spellings (lowercase; Russian ones are stems that take any ending)
MONTHS: dict[int, tuple[str, ...]] = {
    1: ("january", "jan", "gennaio", "janvier", "enero", "januar", "jänner", "janeiro"),
    2: ("february", "feb", "febbraio", "février", "fevrier", "febrero", "februar", "fevereiro"),
    3: ("march", "mar", "marzo", "mars", "märz", "maerz", "março", "marco"),
    4: ("april", "apr", "aprile", "avril", "abril"),
    5: ("may", "maggio", "mai", "mayo", "maio"),
    6: ("june", "jun", "giugno", "juin", "junio", "juni", "junho"),
    7: ("july", "jul", "luglio", "juillet", "julio", "juli", "julho"),
    8: ("august", "aug", "agosto", "août", "aout"),
    9: ("september", "sep", "sept", "settembre", "septembre", "septiembre", "setiembre", "setembro"),
    10: ("october", "oct", "ottobre", "octobre", "octubre", "oktober", "outubro"),
    11: ("november", "nov", "novembre", "noviembre", "novembro"),
    12: ("december", "dec", "dicembre", "décembre", "decembre", "diciembre", "dezember", "dezembro"),
}
RU_MONTH_STEMS = ("январ", "феврал", "март", "апрел", "ма[йяюе]", "июн", "июл", "август", "сентябр", "октябр", "ноябр", "декабр")

# Prepositions that make a bare month name a date ("a marzo", "in March", "im Mai", "en mars", "em março", "в марте")
MONTH_PREPOSITIONS = r"(?:a|in|im|nel|di|del|de|en|em|no|na|of|during|durante|в|во)"

# Abbreviations count only next to a day or a year ("5 mar 2025", "Oct 5"): alone they are ordinary words
MONTH_ABBREVIATIONS = {"jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec"}
# Words that are a date only in some languages: with a known interface language the others read them as words
# ("hier" is yesterday in French but "here" in German; "mai" is May in French/German but "never" in Italian)
AMBIGUOUS_WORDS = {"hier": {"fr"}, "mai": {"fr", "de"}}

_MONTH_LOOKUP = {name: number for number, names in MONTHS.items() for name in names}
_RU_MONTHS = "|".join(f"{stem}\\w*" for stem in RU_MONTH_STEMS)


def _month_alternatives(names) -> str:
    return "|".join(sorted((re.escape(n) for n in names), key=len, reverse=True))


MONTH = rf"(?P<month>{_month_alternatives(_MONTH_LOOKUP)}|{_RU_MONTHS})\.?"
MONTH_FULL = rf"(?P<month>{_month_alternatives(n for n in _MONTH_LOOKUP if n not in MONTH_ABBREVIATIONS)}|{_RU_MONTHS})"

TODAY = ("today", "oggi", "aujourd'hui", "aujourd’hui", "hoy", "heute", "hoje", "сегодня", "今天", "今日")
YESTERDAY = ("yesterday", "ieri", "hier", "ayer", "gestern", "ontem", "вчера", "昨天", "昨日")
BEFORE_YESTERDAY = ("the day before yesterday", "l'altro ieri", "l’altro ieri", "altro ieri", "altroieri", "avant-hier",
                    "anteayer", "antier", "vorgestern", "anteontem", "позавчера", "前天", "一昨日", "おととい")
THIS_WEEK = ("this week", "questa settimana", "cette semaine", "esta semana", "diese woche", "dieser woche",
             "на этой неделе", "эта неделя", "этой неделе", "本周", "这周", "這週", "今週")
LAST_WEEK = ("last week", "past week", "previous week", "la settimana scorsa", "settimana scorsa", "scorsa settimana",
             "la settimana passata", "settimana passata", "la semaine dernière", "semaine dernière", "la semaine passée",
             "semaine passée", "la semana pasada", "semana pasada", "letzte woche", "letzten woche", "vergangene woche",
             "vergangenen woche", "vorige woche", "vorigen woche", "a semana passada", "semana passada",
             "на прошлой неделе", "прошлая неделя", "прошлой неделе", "上周", "上週", "上个星期", "先週")
THIS_MONTH = ("this month", "questo mese", "ce mois-ci", "ce mois", "este mes", "este mês", "diesen monat", "dieser monat",
              "diesem monat", "в этом месяце", "этот месяц", "本月", "这个月", "今月")
LAST_MONTH = ("last month", "past month", "previous month", "il mese scorso", "mese scorso", "scorso mese", "il mese passato",
              "mese passato", "le mois dernier", "mois dernier", "le mois passé", "mois passé", "el mes pasado", "mes pasado",
              "o mês passado", "mês passado", "letzten monat", "letzter monat", "vergangenen monat", "vorigen monat",
              "в прошлом месяце", "прошлый месяц", "上个月", "上個月", "先月")
THIS_YEAR = ("this year", "quest'anno", "quest’anno", "questo anno", "cette année", "este año", "este ano", "dieses jahr",
             "diesem jahr", "в этом году", "этот год", "今年")
LAST_YEAR = ("last year", "past year", "l'anno scorso", "l’anno scorso", "anno scorso", "scorso anno", "l'année dernière",
             "l’année dernière", "année dernière", "l'an dernier", "l’an dernier", "el año pasado", "año pasado",
             "o ano passado", "ano passado", "letztes jahr", "letzten jahr", "vergangenes jahr", "vergangenen jahr",
             "в прошлом году", "прошлый год", "去年", "昨年")

UNIT_WORDS = {
    "day": ("days", "day", "giorni", "giorno", "jours", "jour", "días", "dias", "día", "dia", "tagen", "tage", "tag",
            "дней", "дня", "день", "天", "日"),
    "week": ("weeks", "week", "settimane", "settimana", "semaines", "semaine", "semanas", "semana", "wochen", "woche",
             "недель", "недели", "неделю", "неделя", "周", "週", "週間", "星期"),
    "month": ("months", "month", "mesi", "mese", "mois", "meses", "mes", "mês", "monaten", "monate", "monat",
              "месяцев", "месяца", "месяц", "个月", "個月", "か月", "ヶ月", "ヵ月", "月"),
}
_UNIT = "|".join(sorted((re.escape(w) for words in UNIT_WORDS.values() for w in words), key=len, reverse=True))
_UNIT_OF = {w: unit for unit, words in UNIT_WORDS.items() for w in words}


@dataclass
class DateQuery:
    start: datetime | None = None          # inclusive
    end: datetime | None = None            # exclusive
    text: str = ""                         # the query without the date expression
    phrase: str = ""                       # the date expression found ("" = none)

    @property
    def found(self) -> bool:
        return self.start is not None


# --------------------------------------------------------------------------- #
# Calendar helpers
# --------------------------------------------------------------------------- #

def _day(now: datetime, delta_days: int = 0) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=delta_days)


def _month_start(year: int, month: int, like: datetime) -> datetime:
    return like.replace(year=year, month=month, day=1, hour=0, minute=0, second=0, microsecond=0)


def _add_months(start: datetime, months: int) -> datetime:
    index = start.year * 12 + start.month - 1 + months
    return start.replace(year=index // 12, month=index % 12 + 1, day=1)


def _month_period(now: datetime, month: int, year: int | None) -> tuple[datetime, datetime]:
    if year is None:
        year = now.year if month <= now.month else now.year - 1        # most recent occurrence, never in the future
    start = _month_start(year, month, now)
    return start, _add_months(start, 1)


def _day_period(now: datetime, day: int, month: int, year: int | None) -> tuple[datetime, datetime] | None:
    try:
        start = now.replace(year=year or now.year, month=month, day=day, hour=0, minute=0, second=0, microsecond=0)
        if year is None and start > now:
            start = start.replace(year=now.year - 1)
    except ValueError:
        return None                                                    # 31 February and the like
    return start, start + timedelta(days=1)


def _year_ok(year: int, now: datetime) -> bool:
    return 1990 <= year <= now.year + 1


def _phrases(words: tuple[str, ...]) -> str:
    return "|".join(sorted((re.escape(w) for w in words), key=len, reverse=True))


def _bounded(pattern: str) -> re.Pattern:
    """Word boundaries that also work next to CJK text (where \\b is not reliable) and apostrophes."""
    return re.compile(rf"(?<![\w'’]){pattern}(?![\w])", re.IGNORECASE)


# --------------------------------------------------------------------------- #
# Patterns, most specific first
# --------------------------------------------------------------------------- #

_ISO = re.compile(r"(?<!\d)(?P<y>\d{4})-(?P<m>\d{1,2})(?:-(?P<d>\d{1,2}))?(?!\d)")
_DOTTED = re.compile(r"(?<!\d)(?P<d>\d{1,2})[./](?P<m>\d{1,2})[./](?P<y>\d{4})(?!\d)")
_CJK_DATE = re.compile(r"(?:(?P<y>\d{4})\s*年\s*)?(?:(?P<m>\d{1,2})\s*月)(?:\s*(?P<d>\d{1,2})\s*[日号號])?")
_CJK_YEAR = re.compile(r"(?P<y>\d{4})\s*年")
_DAY_MONTH = _bounded(rf"(?:(?:il|le|el|o|am|the|on|del|de)\s+)?(?P<day>\d{{1,2}})(?:\.|º|°|st|nd|rd|th|er)?\s+(?:de\s+)?"
                      rf"{MONTH}(?:\s+(?:de\s+|del\s+)?(?P<year>\d{{4}}))?")
_MONTH_DAY = _bounded(rf"{MONTH}\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<year>\d{{4}}))?")
_MONTH_YEAR = _bounded(rf"(?:{MONTH_PREPOSITIONS}\s+)?{MONTH}\s+(?:de\s+|del\s+|of\s+)?(?P<year>\d{{4}})")
_PREP_MONTH = _bounded(rf"{MONTH_PREPOSITIONS}\s+{MONTH_FULL}")
_BARE_MONTH = re.compile(rf"^\s*{MONTH_FULL}\s*$", re.IGNORECASE)
_YEAR = _bounded(r"(?:(?:in|nel|del|en|em|im|во?|of)\s+)?(?:(?:the\s+)?year\s+|anno\s+|année\s+|año\s+|ano\s+|jahr\s+)?(?P<year>(?:19|20)\d{2})")

_AGO = [
    _bounded(rf"(?P<n>\d+)\s+(?P<unit>{_UNIT})\s+(?:ago|fa|назад)"),                         # en, it, ru
    _bounded(rf"(?:il\s+y\s+a|hace|há|ha|vor)\s+(?P<n>\d+)\s+(?P<unit>{_UNIT})"),           # fr, es, pt, de
    re.compile(rf"(?P<n>\d+)\s*(?P<unit>{_UNIT})\s*前"),                                      # zh, ja
]
_LAST_N = [
    _bounded(rf"(?:(?:in\s+)?the\s+)?(?:last|past|previous)\s+(?P<n>\d+)\s+(?P<unit>{_UNIT})"),
    _bounded(rf"(?:(?:negli|nei|degli|dei|gli|i)\s+)?(?:ultimi|ultime)\s+(?P<n>\d+)\s+(?P<unit>{_UNIT})"),
    _bounded(rf"(?:(?:les|ces)\s+)?(?P<n>\d+)\s+(?:derniers|dernières)\s+(?P<unit>{_UNIT})"),
    _bounded(rf"(?:(?:les|ces)\s+)?(?:derniers|dernières)\s+(?P<n>\d+)\s+(?P<unit>{_UNIT})"),
    _bounded(rf"(?:(?:los|las|os|as|en\s+los|nos)\s+)?(?:últimos|ultimos|últimas|ultimas)\s+(?P<n>\d+)\s+(?P<unit>{_UNIT})"),
    _bounded(rf"(?:(?:in\s+)?den\s+)?(?:letzten|vergangenen)\s+(?P<n>\d+)\s+(?P<unit>{_UNIT})"),
    _bounded(rf"(?:за\s+)?последни[еийх]\s+(?P<n>\d+)\s+(?P<unit>{_UNIT})"),
    re.compile(rf"(?:最近|过去|過去|近)\s*(?P<n>\d+)\s*(?P<unit>{_UNIT})"),
]

_RELATIVE = [
    (BEFORE_YESTERDAY, "before_yesterday"), (TODAY, "today"), (YESTERDAY, "yesterday"),
    (LAST_WEEK, "last_week"), (THIS_WEEK, "this_week"), (LAST_MONTH, "last_month"), (THIS_MONTH, "this_month"),
    (LAST_YEAR, "last_year"), (THIS_YEAR, "this_year"),
]
_RELATIVE_PATTERNS = [(_bounded(rf"(?:(?:di|del|from|of|de|du|von|vom|от|за)\s+)?(?P<word>{_phrases(words)})"), kind)
                      for words, kind in _RELATIVE]
# CJK words have no spaces around them: plain search (longest first)
_CJK_RELATIVE = sorted(((w, kind) for words, kind in _RELATIVE for w in words if re.search(r"[぀-ヿ一-鿿]", w)),
                       key=lambda item: -len(item[0]))


def _month_number(raw: str) -> int | None:
    word = raw.lower().rstrip(".")
    if word in _MONTH_LOOKUP:
        return _MONTH_LOOKUP[word]
    for number, stem in enumerate(RU_MONTH_STEMS, 1):
        if re.fullmatch(f"{stem}\\w*", word):
            return number
    return None


def _relative_period(kind: str, now: datetime) -> tuple[datetime, datetime]:
    today = _day(now)
    week = today - timedelta(days=today.weekday())
    month = today.replace(day=1)
    year = month.replace(month=1)
    return {
        "today": (today, today + timedelta(days=1)),
        "yesterday": (today - timedelta(days=1), today),
        "before_yesterday": (today - timedelta(days=2), today - timedelta(days=1)),
        "this_week": (week, week + timedelta(days=7)),
        "last_week": (week - timedelta(days=7), week),
        "this_month": (month, _add_months(month, 1)),
        "last_month": (_add_months(month, -1), month),
        "this_year": (year, year.replace(year=year.year + 1)),
        "last_year": (year.replace(year=year.year - 1), year),
    }[kind]


def _ago_period(n: int, unit: str, now: datetime) -> tuple[datetime, datetime]:
    """'3 days ago' = that day; '2 weeks ago' = that Monday-Sunday week; '2 months ago' = that calendar month."""
    today = _day(now)
    if unit == "day":
        return today - timedelta(days=n), today - timedelta(days=n - 1)
    if unit == "week":
        week = today - timedelta(days=today.weekday()) - timedelta(days=7 * n)
        return week, week + timedelta(days=7)
    start = _add_months(today.replace(day=1), -n)
    return start, _add_months(start, 1)


def _last_n_period(n: int, unit: str, now: datetime) -> tuple[datetime, datetime]:
    """'the last 7 days' = from 7 days ago (start of that day) to the end of today."""
    today = _day(now)
    days = {"day": n, "week": 7 * n}.get(unit, 30 * n)
    return today - timedelta(days=days - 1), today + timedelta(days=1)


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def _result(text: str, match: re.Match | tuple[int, int], period: tuple[datetime, datetime] | None) -> DateQuery | None:
    if period is None:
        return None
    start, end = (match.start(), match.end()) if isinstance(match, re.Match) else match
    rest = re.sub(r"\s{2,}", " ", (text[:start] + " " + text[end:])).strip(" ,;:-")
    return DateQuery(start=period[0], end=period[1], text=rest, phrase=text[start:end].strip())


def parse_date_query(text: str, now: datetime, language: str | None = None) -> DateQuery:
    """
    The period named in the query (if any) and the query without it. `now` gives the time zone;
    `language` (interface language, optional) settles the words that are a date only in some languages.
    """
    source = text or ""
    for attempt in (_parse_absolute, _parse_relative):
        found = attempt(source, now, (language or "").lower()[:2] or None)
        if found:
            return found
    return DateQuery(text=source.strip())


def _allowed(word: str, language: str | None) -> bool:
    languages = AMBIGUOUS_WORDS.get(word.lower().strip())
    return not languages or language is None or language in languages


def _parse_absolute(text: str, now: datetime, language: str | None) -> DateQuery | None:
    for match in _ISO.finditer(text):
        year, month, day = int(match["y"]), int(match["m"]), match["d"]
        if not (1 <= month <= 12 and _year_ok(year, now)):
            continue
        period = _day_period(now, int(day), month, year) if day else _month_period(now, month, year)
        if period:
            return _result(text, match, period)
    for match in _DOTTED.finditer(text):
        if 1 <= int(match["m"]) <= 12 and _year_ok(int(match["y"]), now):
            found = _result(text, match, _day_period(now, int(match["d"]), int(match["m"]), int(match["y"])))
            if found:
                return found
    for match in _CJK_DATE.finditer(text):
        month = int(match["m"])
        year = int(match["y"]) if match["y"] else None
        if not 1 <= month <= 12 or (year and not _year_ok(year, now)):
            continue
        period = _day_period(now, int(match["d"]), month, year) if match["d"] else _month_period(now, month, year)
        if period:
            return _result(text, match, period)
    for pattern in (_DAY_MONTH, _MONTH_DAY):
        for match in pattern.finditer(text):
            month = _month_number(match["month"])
            year = int(match["year"]) if match["year"] else None
            if month and _allowed(match["month"], language) and 1 <= int(match["day"]) <= 31 and (year is None or _year_ok(year, now)):
                found = _result(text, match, _day_period(now, int(match["day"]), month, year))
                if found:
                    return found
    for match in _MONTH_YEAR.finditer(text):
        month, year = _month_number(match["month"]), int(match["year"])
        if month and _allowed(match["month"], language) and _year_ok(year, now):
            return _result(text, match, _month_period(now, month, year))
    for pattern in (_PREP_MONTH, _BARE_MONTH):
        for match in pattern.finditer(text):
            month = _month_number(match["month"])
            if month and _allowed(match["month"], language):
                return _result(text, match, _month_period(now, month, None))
    for match in _CJK_YEAR.finditer(text):
        if _year_ok(int(match["y"]), now):
            year = int(match["y"])
            start = now.replace(year=year, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
            return _result(text, match, (start, start.replace(year=year + 1)))
    return None


def _parse_relative(text: str, now: datetime, language: str | None) -> DateQuery | None:
    for patterns, compute in ((_AGO, _ago_period), (_LAST_N, _last_n_period)):
        for pattern in patterns:
            match = pattern.search(text)
            if match and int(match["n"]) > 0:
                unit = _UNIT_OF.get(match["unit"].lower()) or _UNIT_OF.get(match["unit"])
                if unit:
                    return _result(text, match, compute(min(int(match["n"]), 3650), unit, now))
    for pattern, kind in _RELATIVE_PATTERNS:
        for match in pattern.finditer(text):
            if _allowed(match["word"], language):
                return _result(text, match, _relative_period(kind, now))
    lowered = text.lower()
    for word, kind in _CJK_RELATIVE:
        position = lowered.find(word)
        if position >= 0:
            return _result(text, (position, position + len(word)), _relative_period(kind, now))
    for match in _YEAR.finditer(text):
        year = int(match["year"])
        if 2000 <= year <= now.year:
            start = now.replace(year=year, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
            return _result(text, match, (start, start.replace(year=year + 1)))
    return None
