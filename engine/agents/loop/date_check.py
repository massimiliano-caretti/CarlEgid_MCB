"""
Weekdays that contradict the calendar, caught by code (agent.answer_date_check; called by agent_loop after the final
rewrites, on the answer about to be saved, and on the words written before a tool call: those are swapped by code at
once, the calls run as asked; the owner's chat of 15 November: "Sono venerdì 15 novembre", a Sunday, before a
delegate_task, saved unchecked).

Live (chat of 2026-10-29/31, lfm2.5): the turn note had the right date and the model still wrote "giovedì 29" then
"venerdì 29" for Thursday 29 October 2026, "Domani (sabato)" on a Saturday and "Come è andato il tuo pomeriggio?" at
03:42. A weekday is arithmetic, so no second model is needed: a regular expression over the answer and datetime, like
live_data_check.py and self_numbers.py. Nothing runs without a hit: no rewrite, no change, the prompts as before.

  claims   a weekday with a day (with or without month, year; "sabato 31", "Sun, Oct 31", "31 ottobre (sabato)",
           "Sa 31.10.", "2026-10-31 is a Sunday"), a relative day with a weekday ("Domani (sabato)", "today is
           Monday"), in it/en/fr/de/es; a part of the day greeted in the dead of night
  year     the one in the claim, else the paragraph's; else the occurrence nearest to the turn's date. A year far from
           the turn is history: left alone. So is a date a web tool of the turn gave (an old article has its own year)
  no month the paragraph's month, else the nearest such day, only within BARE_DAYS of the turn: "lunedì 3" true in a
           month around (BARE_MONTHS) is ambiguous and left alone
  skipped  code blocks, inline code, quote lines, quoted passages, links

On a contradiction: one rewrite with the exact facts, because the words around may depend on the day ("Domani (sabato)
i negozi...") and only the model knows whether the weekday or the number was the slip. If the new answer is still
wrong, empty, or the model call fails, code swaps the weekday word in the first answer: the wrong weekday is never
saved. Hits are rare (7 of the 797 answers of the owner's chat, 2026-10-04/31), so the rewrite is cheap. A turn that
nobody watches (not streamed) or an answer cut by the output limit gets the swap at once. The turn's date is the one
the note told the model, so a turn crossing midnight is judged on the day it began.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from engine.agents.loop.answer_rewrite import replace_streamed, withdraw
from engine.core.awareness import calendar_names as names
from engine.core.awareness.time_awareness import local_now

logger = logging.getLogger("engine.agents.loop.agent_loop")

BARE_DAYS = 10                   # "lunedì 3" is about this month only when the 3rd is this near
BARE_MONTHS = range(-3, 3)        # ... unless it fits one of these: "lunedì 3" said on 31 October 2026 may be 3 August
YEARS_BACK, YEARS_AHEAD = 1, 5   # a stated year outside this span is history (or fiction): never judged
NEAR_DAYS = 200                  # beyond it a date with no year is no claim about the near calendar
NIGHT_END = 6                    # before this hour "buon pomeriggio" is a slip (live: at 03:42)
SOURCE_CHARS = 400_000
MAX_FACTS = 6
WRITE_TOOLS = {"write_file", "update_working_memory"}
TEXT_SUFFIXES = (".md", ".markdown", ".txt", ".rst")
YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
MAX_REASONING_CHARS = 40_000
REASONING_NOTE = ("[Checked by code] {facts}. Use these, do not work them out again. For another fact of dates, "
                  "regular expressions or arithmetic, a one-line run is faster and surer than reasoning.")


def _plain(word: str) -> str:
    """Lower case without accents: "lunedi" and "Sábado" are found as a person or a model types them."""
    return "".join(c for c in unicodedata.normalize("NFD", word.casefold()) if not unicodedata.combining(c))


def _alternatives(words: Any) -> str:
    variants = {variant for word in words for variant in (re.escape(_plain(word)), re.escape(word.casefold()))}
    return "|".join(sorted(variants, key=len, reverse=True))


def _weekday_table() -> tuple[dict[str, dict[str, int]], dict[str, dict[str, int]]]:
    full: dict[str, dict[str, int]] = {}
    short: dict[str, dict[str, int]] = {}
    for language, words in names.WEEKDAYS.items():
        for index, word in enumerate(words):
            full.setdefault(_plain(word), {})[language] = index
    full.setdefault("sonnabend", {})["de"] = 5
    for language, words in names.WEEKDAYS_SHORT.items():
        for index, word in enumerate(words):
            short.setdefault(_plain(word), {})[language] = index
    return full, short


FULL, SHORT = _weekday_table()
MONTH_WORDS: dict[str, dict[str, int]] = {}
for _language, _words in names.MONTHS.items():
    for _index, _word in enumerate(_words):
        MONTH_WORDS.setdefault(_plain(_word), {})[_language] = _index + 1
for _language, _words in names.MONTHS_SHORT.items():
    _full = [_plain(word) for word in names.MONTHS[_language]]
    for _word in _words:
        _month = next(i for i, word in enumerate(_full) if word.startswith(_plain(_word)[:3])) + 1
        MONTH_WORDS.setdefault(_plain(_word), {})[_language] = _month

_FULL = _alternatives([*(w for ws in names.WEEKDAYS.values() for w in ws), "Sonnabend"])
_SHORT = "|".join(sorted({re.escape(_plain(w)) for ws in names.WEEKDAYS_SHORT.values() for w in ws
                          if len(w) == 3} | {"mie", "sab"}))
_SHORT_DE = "|".join(w.lower() for w in names.WEEKDAYS_SHORT["de"])
_MONTH = _alternatives([*MONTH_WORDS, *(w for ws in names.MONTHS.values() for w in ws)])
_DECOR = r"[ \t*_]"
_ORDINAL = r"(?:st|nd|rd|th|er|°|º)?"
_YEAR = r"(?:,?\s*(?:del\s+|de\s+)?(?P<year>(?:19|20)\d{2})(?!\d))?"
_DAY_MONTH = rf"(?P<day>\d{{1,2}}){_ORDINAL}\.?{_DECOR}*(?:(?:di|de|of)\s+)?(?P<month>{_MONTH})\b\.?{_YEAR}"
_MONTH_DAY = (rf"(?P<month2>{_MONTH})\b\.?{_DECOR}+(?P<day2>\d{{1,2}}){_ORDINAL}(?![\d:.,/]\d)"
              r"(?:,?\s*(?P<year2>(?:19|20)\d{2})(?!\d))?")
_NUMERIC = (r"(?P<iso>\d{4}-\d{2}-\d{2})|(?P<num>\d{1,2}/\d{1,2}(?:/\d{2,4})?|\d{1,2}[.-]\d{1,2}[.-]\d{2,4}|"
            r"\d{1,2}\.\d{1,2}\.(?!\d))")
_ARTICLE = r"(?:(?:il|le|den|der|el|the|du)\s+)?"
_LEAD = r"(?<![\w'’/-])"
# "sabato 31 ottobre", "Sunday, October 31", "Sa., 31.10.", "giovedì 29"
FORWARD = re.compile(
    rf"{_LEAD}(?P<weekday>{_FULL}|{_SHORT}|{_SHORT_DE})(?!\w)(?P<dot>\.?)[ \t*_,]{{1,8}}{_ARTICLE}"
    rf"(?:{_DAY_MONTH}|{_MONTH_DAY}|{_NUMERIC}|(?P<bare>\d{{1,2}})(?:st|nd|rd|th|er|º)?(?!\d))", re.IGNORECASE)
_VERB = (r"(?:è|e'|era|sarà|is|was|will\s+be|est|était|sera|ist|war|wird|es|fue|será|cade\s+di|falls\s+on|"
         r"tombe\s+un)")
_LINK = rf"(?:[ \t]*[(,:—–][ \t]*|[ \t]+-[ \t]+|[ \t]+{_VERB}[ \t]+)"
_ARTICLE2 = r"(?:(?:un|una|a|an|ein|der|di)\s+)?"
# "31 ottobre (sabato)", "October 31, 2026 is a Friday", "2026-10-31 (sabato)": "31 ottobre, sabato 7 no" is two dates
BACKWARD = re.compile(
    rf"{_LEAD}(?:{_DAY_MONTH}|{_MONTH_DAY}|(?P<iso>\d{{4}}-\d{{2}}-\d{{2}})){_DECOR}*{_LINK}{_DECOR}*{_ARTICLE2}"
    rf"{_DECOR}*(?P<weekday>{_FULL})(?!\w)(?![ \t*_,]*\d)(?!\s+(?:prossim|scors|next|last|prochain|dernier|nächst|"
    r"letzt|próxim|pasad))", re.IGNORECASE)
RELATIVE_WORDS = {
    "it": {"oggi": 0, "domani": 1, "ieri": -1},
    "en": {"today": 0, "tomorrow": 1, "yesterday": -1},
    "fr": {"aujourd'hui": 0, "aujourd’hui": 0, "demain": 1, "hier": -1},
    "de": {"heute": 0, "morgen": 1, "gestern": -1},
    "es": {"hoy": 0, "manana": 1, "mañana": 1, "ayer": -1},
}
_RELATIVE = "|".join(sorted({re.escape(w) for ws in RELATIVE_WORDS.values() for w in ws}, key=len, reverse=True))
# "dopodomani", "the day after tomorrow", "pasado mañana", "guten Morgen", "esta mañana" are other days
NOT_THAT_DAY = re.compile(r"(?:\b(?:after|before|altro|altr'|pasado|antes\s+de|la|esta|de|por|guten|jeden|am|heute|"
                          r"gestern|von)\s+|[-’'])$", re.IGNORECASE)
_DAYPART = (r"(?:\s+(?:sera|mattina|pomeriggio|notte|morning|afternoon|evening|night|matin|soir|Abend|Früh|noche|"
            r"tarde))?")
RELATIVE = re.compile(rf"{_LEAD}(?P<relative>{_RELATIVE})(?!\w){_DAYPART}{_DECOR}*{_LINK}{_DECOR}*{_ARTICLE2}{_DECOR}*"
                      rf"(?P<weekday>{_FULL})(?!\w)|{_LEAD}(?P<relative2>{_RELATIVE})(?!\w)\s+(?P<weekday2>{_FULL})"
                      r"(?!\w)", re.IGNORECASE)
# Measures, hours and counts after a weekday: "lunedì 3 volte", "sabato 9:30", "Sunday 12pm", "domenica 20 gradi"
NOT_A_DAY = re.compile(r"[.,:]\d|\s*(?:[-–]\s*\d{1,2}[:.]\d)|\s*(?:h\b|am\b|pm\b|uhr\b|°|%|€|\$|km|kg|mm|cm|m\b|"
                       r"or[ae]\b|volt[ae]\b|person[ae]\b|grad[oi]\b|minut|hours?\b|times?\b|days?\b|giorn|settiman|"
                       r"mes[ei]\b|ann[oi]\b|euro\b|heures?\b|fois\b|Stunden?\b|Uhr\b|horas?\b|veces\b)", re.IGNORECASE)
AFTERNOON = re.compile(r"(?<!\w)(?:buon\s+pomeriggio|(?:il\s+)?tuo\s+pomeriggio|good\s+afternoon|your\s+afternoon|"
                       r"bon\s+après-midi|(?:votre|ton)\s+après-midi|guten\s+Nachmittag|(?:dein(?:en)?|Ihr(?:en)?)\s+"
                       r"Nachmittag|buenas\s+tardes|tu\s+tarde)(?!\w)", re.IGNORECASE)
PROTECTED = re.compile(r"```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]*`|^\s*>.*$|\"[^\"\n]{0,400}\"|“[^”\n]{0,400}”|"
                       r"«[^»\n]{0,400}»|\]\([^)\n]*\)|https?://\S+", re.DOTALL | re.MULTILINE)
PARAGRAPH = re.compile(r"\n\s*\n")
YEAR = re.compile(r"(?<![\d/.-])(?:19|20)\d{2}(?![\d/-])")
ANY_MONTH = re.compile(rf"(?<![\w'’])(?:{_alternatives(w for ws in names.MONTHS.values() for w in ws)})(?!\w)",
                       re.IGNORECASE)
NOTE_NOW = re.compile(r"^- Now: \w+ (\d{1,2}) (\w+) (\d{4}), (\d{2}):(\d{2})", re.MULTILINE)
# the Now line's month in any language it is written in (time_awareness.describe_datetime: the turn's language)
NOTE_MONTHS = {name.lower(): index + 1 for months in names.MONTHS.values() for index, name in enumerate(months)}
NOTE = ("[System note] Your answer has a date error: {facts}. Write the same answer again with these facts, changing "
        "whatever depends on them. Read weekdays from the Calendar line of the note, never compute them.")


@dataclass(frozen=True)
class Hit:
    start: int                   # the weekday word in the text (start == end: nothing a word swap can correct)
    end: int
    written: str                 # the claim as written
    fact: str                    # the exact fact for the note, its dates in the turn's language
    weekday: int = -1            # the true weekday
    day: date | None = None      # the date the claim was about


def _spoken(moment: date) -> str:
    """"22 November 2026", "22 novembre 2026" in an Italian turn (calendar_names.dates_in): a note's date in the
    turn's language, never a weekday or a month the model copies in English (22 November, "questo Sunday")."""
    return names.spoken_date(moment, weekday=False, year=True)


def _masked(text: str) -> str:
    """The text with what is not the answer's own to judge blanked, the offsets unchanged."""
    return PROTECTED.sub(lambda match: re.sub(r"[^\n]", " ", match.group(0)), text)


def _paragraph(text: str, position: int) -> tuple[int, int]:
    start = 0
    for match in PARAGRAPH.finditer(text):
        if match.end() <= position:
            start = match.end()
        else:
            return start, match.start()
    return start, len(text)


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _month_of(word: str, languages: set[str]) -> int:
    table = MONTH_WORDS.get(_plain(word), {})
    return next((month for language, month in table.items() if language in languages), 0)


def _weekday_of(word: str, dot: str = "") -> tuple[dict[str, int], bool]:
    """{language: index} of a weekday word and whether it is abbreviated (German "Sa" only with its dot)."""
    plain = _plain(word)
    if plain in FULL:
        return FULL[plain], False
    table = dict(SHORT.get(plain, {}))
    if len(plain) == 2 and not dot:
        return {}, True
    return table, True


def _context_year(masked: str, position: int, today: date) -> int | None:
    """The year around the claim (0: history in its paragraph, nothing to judge; None: no year on its line)."""
    start, end = _paragraph(masked, position)
    years = [(match.start() + start, int(match.group(0))) for match in YEAR.finditer(masked[start:end])]
    if not years:
        return None
    if any(not today.year - YEARS_BACK <= year <= today.year + YEARS_AHEAD for _, year in years):
        return 0
    # the same line only: a plan with "sabato 31 ottobre" and, lines away, a job "da gennaio 2027" (live 2026-10-25)
    line_start = masked.rfind("\n", 0, position) + 1
    line_end = masked.find("\n", position) % (len(masked) + 1)
    near = [year for at, year in years if line_start <= at < line_end]
    before = [year for at, year in years if line_start <= at <= position]
    return before[-1] if before else (near[0] if near else None)


def _context_month(masked: str, position: int, end: int, languages: set[str]) -> int:
    """The month named last before the claim in its paragraph, else right after it ("lunedì 2 e martedì 3 marzo")."""
    start, stop = _paragraph(masked, position)
    months = [match for match in ANY_MONTH.finditer(masked, start, stop)]
    before = [match for match in months if match.end() <= position]
    after = [match for match in months if match.start() >= end and match.start() - end <= 40]
    for match in ([before[-1]] if before else []) + after[:1]:
        table = MONTH_WORDS.get(_plain(match.group(0)), {})
        if table:
            return next(iter(table.values()))
    return 0


def _nearest(month: int, day: int, today: date) -> date | None:
    options = [_safe_date(today.year + shift, month, day) for shift in (-1, 0, 1)]
    return min((o for o in options if o), key=lambda o: abs((o - today).days), default=None)


def _bare(day: int, today: date, weekday: int) -> date | None:
    """The date of "lunedì 3" with no month: the nearest 3rd, if near and the weekday fits no month around it."""
    options: list[date] = []
    for shift in BARE_MONTHS:
        months = today.year * 12 + today.month - 1 + shift
        found = _safe_date(months // 12, months % 12 + 1, day)
        if found:
            options.append(found)
    if not options or any(option.weekday() == weekday for option in options):
        return None
    nearest = min(options, key=lambda option: abs((option - today).days))
    return nearest if abs((nearest - today).days) <= BARE_DAYS else None


def _numeric(match: re.Match, today: date, weekday: int) -> date | None:
    """A numeric date: day first (the chat's own format); a month-first one only when the first number cannot be
    a month or the day-first reading is no date. Both readable and the weekday fits one: no contradiction."""
    iso = match.groupdict().get("iso")
    if iso:
        return _safe_date(*[int(part) for part in iso.split("-")])
    parts = [int(part) for part in re.split(r"[/.-]", match.group("num")) if part]
    first, second = parts[0], parts[1]
    year = parts[2] if len(parts) > 2 else 0
    year += 2000 if 0 < year < 100 else 0
    readings = []
    for day, month in ((first, second), (second, first)):
        found = _nearest(month, day, today) if not year and 1 <= month <= 12 else \
            (_safe_date(year, month, day) if 1 <= month <= 12 else None)
        if found:
            readings.append(found)
    if not readings or any(reading.weekday() == weekday for reading in readings):
        return None
    return readings[0]


def _claimed_date(match: re.Match, masked: str, today: date, indexes: dict[str, int], short: bool) -> date | None:
    """The date the claim speaks of (None: nothing to judge). `indexes` = the weekday word's {language: index}."""
    groups = match.groupdict()
    languages = set(indexes)
    weekday = next(iter(indexes.values()))
    if groups.get("iso") or groups.get("num"):
        year = (groups.get("iso") or "")[:4] or (match.group("num").split("/")[-1]
                                                 if match.group("num").count("/") == 2 else "")
        if len(year) == 4 and not today.year - YEARS_BACK <= int(year) <= today.year + YEARS_AHEAD:
            return None
        return _numeric(match, today, weekday)
    word, number = groups.get("month") or groups.get("month2"), groups.get("day") or groups.get("day2")
    context = _context_year(masked, match.start(), today)
    if context == 0 and not (groups.get("year") or groups.get("year2")):
        return None
    if number and word:
        month = _month_of(word, languages)
        if not month:
            return None
        stated = groups.get("year") or groups.get("year2")
        if stated:
            year = int(stated)
            if not today.year - YEARS_BACK <= year <= today.year + YEARS_AHEAD:
                return None
            return _safe_date(year, month, int(number))
        found = _safe_date(context, month, int(number)) if context else _nearest(month, int(number), today)
        return found if found and (context or abs((found - today).days) <= NEAR_DAYS) else None
    if short or NOT_A_DAY.match(masked, match.end()):     # "mar 3" may be March; "lunedì 3 volte" is no date
        return None
    month = _context_month(masked, match.start(), match.end(), languages)
    day = int(groups["bare"])
    if month:
        found = _safe_date(context, month, day) if context else _nearest(month, day, today)
        return found if found and (context or abs((found - today).days) <= NEAR_DAYS) else None
    return None if context else _bare(day, today, weekday)


def _date_hits(masked: str, today: date) -> list[Hit]:
    hits: list[Hit] = []
    for pattern in (FORWARD, BACKWARD):
        for match in pattern.finditer(masked):
            indexes, short = _weekday_of(match.group("weekday"), match.groupdict().get("dot") or "")
            if not indexes:
                continue
            moment = _claimed_date(match, masked, today, indexes, short)
            if moment and moment.weekday() not in indexes.values():
                true_name = names.weekday_name(moment)
                hits.append(Hit(match.start("weekday"), match.end("weekday"), match.group(0).strip(),
                                f"{_spoken(moment)} is a {true_name}", moment.weekday(), moment))
    return hits


def _relative_hits(masked: str, today: date) -> list[Hit]:
    hits: list[Hit] = []
    for match in RELATIVE.finditer(masked):
        relative = match.group("relative") or match.group("relative2")
        group = "weekday" if match.group("weekday") else "weekday2"
        indexes = FULL.get(_plain(match.group(group)), {})
        word = relative.casefold()
        shift = next((table[word] for language, table in RELATIVE_WORDS.items() if language in indexes
                      and word in table), None)
        if shift is None or NOT_THAT_DAY.search(masked[max(0, match.start() - 14):match.start()]):
            continue
        moment = today + timedelta(days=shift)
        if moment.weekday() not in indexes.values():
            label = {0: "Today", 1: "Tomorrow", -1: "Yesterday"}[shift]
            fact = f"{label} is {names.weekday_name(moment)} {_spoken(moment)}"
            hits.append(Hit(match.start(group), match.end(group), match.group(0).strip(), fact, moment.weekday(),
                            moment))
    return hits


def check(text: str, now: datetime) -> list[Hit]:
    """The contradictions of `text` at the moment `now` (local), first to last, one per weekday word."""
    masked = _masked(text or "")
    today = now.date()
    found = {hit.start: hit for hit in _date_hits(masked, today)}
    found.update({hit.start: hit for hit in _relative_hits(masked, today)})   # the turn's date is the sure one
    hits = [found[start] for start in sorted(found)]
    if now.hour < NIGHT_END:
        for match in AFTERNOON.finditer(masked):
            hits.append(Hit(match.start(), match.start(), match.group(0),
                            f"it is {now:%H:%M}, the middle of the night, not the afternoon"))
    return hits


def _from_source(hit: Hit, sources: list[str]) -> bool:
    """A date a tool of the turn gave is its source's (an old article), said as written or nearly."""
    def key(value: str) -> str:
        return re.sub(r"[\W_]+", "", _plain(value))

    claim = key(hit.written)
    return bool(claim) and any(claim in key(source[:SOURCE_CHARS]) for source in sources)


def reviewed(text: str, now: datetime, sources: list[str] | None = None) -> list[Hit]:
    return [hit for hit in check(text, now) if not _from_source(hit, sources or [])]


def _word(written: str, weekday: int) -> str:
    """The true weekday in the language and form of the wrong word."""
    indexes, short = _weekday_of(written.rstrip("."), "." if len(written) == 2 else "")
    if not indexes and len(written) == 2:
        indexes, short = _weekday_of(written, ".")
    language = next(iter(indexes), "en")
    table = (names.WEEKDAYS_SHORT if short else names.WEEKDAYS)[language]
    word = table[weekday]
    if written.isascii() and not table[indexes.get(language, weekday)].isascii():   # "lunedi", typed with no accent
        word = "".join(c for c in unicodedata.normalize("NFD", word) if not unicodedata.combining(c))
    if written.isupper() and len(written) > 2:
        return word.upper()
    return word[0].upper() + word[1:] if written[0].isupper() else word[0].lower() + word[1:]


def corrected(text: str, hits: list[Hit]) -> str:
    """The text with each wrong weekday word swapped (Italian "un sabato" -> "una domenica"), back to front."""
    for hit in sorted(hits, key=lambda item: item.start, reverse=True):
        if hit.end <= hit.start:
            continue
        word = _word(text[hit.start:hit.end], hit.weekday)
        before = text[:hit.start]
        if before.endswith(("un ", "una ")) and _plain(word) in {_plain(w) for w in names.WEEKDAYS["it"]}:
            before = re.sub(r"una? $", "una " if _plain(word) == "domenica" else "un ", before)
        text = before + word + text[hit.end:]
    return text


def note(hits: list[Hit]) -> str:
    facts = list(dict.fromkeys(f'"{hit.written}": {hit.fact}' for hit in hits))
    return NOTE.format(facts="; ".join(facts[:MAX_FACTS]))


def applies(loop: Any) -> bool:
    """A chat answer: on (agent.answer_date_check), never coding, never a delegated agent."""
    config = getattr(loop, "_config", None)
    context = getattr(loop, "_ctx", None)
    settings = getattr(getattr(loop, "_services", None), "settings", None)
    return bool(getattr(getattr(settings, "agent", None), "answer_date_check", False)) and config is not None \
        and not getattr(config, "coding", False) and not getattr(context, "delegation_depth", 0)


def turn_moment(loop: Any) -> datetime:
    """The date and time the turn note gave the model, else the local clock (the note's own time zone)."""
    now = local_now()
    found = NOTE_NOW.search(str(getattr(loop, "_turn_note", "") or ""))
    month = NOTE_MONTHS.get(found.group(2).lower()) if found else None      # the note's language: "novembre" too
    if month:
        day, year, hour, minute = int(found.group(1)), int(found.group(3)), int(found.group(4)), int(found.group(5))
        return now.replace(year=year, month=month, day=day, hour=hour, minute=minute)
    return now


def _sources(loop: Any) -> list[str]:
    """What tools of the open world returned this turn: a local file is its own, and repeats its slip (live: the
    checklist with "Sunday 31 October")."""
    registry = getattr(getattr(loop, "_services", None), "tools", None)
    log = list(getattr(loop, "tool_log", []) or [])
    outputs = [str(item) for item in getattr(loop, "tool_outputs", []) or []]
    kept = []
    for (name, _ok), output in zip(log, outputs):
        tool = registry.get(name) if registry is not None else None
        if getattr(getattr(tool, "annotations", None), "open_world_hint", False):
            kept.append(output)
    return kept


async def _replace(loop: Any, turn: Any, message_id: str, text: str) -> str:
    if loop._config.stream_to_user:
        message_id = await replace_streamed(loop, turn, message_id, text)
    turn.content = text
    return message_id


async def _narration(loop: Any, turn: Any, message_id: str) -> str:
    """The words before a tool call (15 November, 06:10: "Sono venerdì 15 novembre", a Sunday, then delegate_task):
    a wrong weekday swapped by code, never a rewrite (the calls run as asked)."""
    text = turn.content or ""
    if getattr(turn, "call_failed", False) or not text.strip():
        return message_id
    swapped = corrected(text, reviewed(text, turn_moment(loop), _sources(loop)))
    if swapped == text:
        return message_id
    logger.info("A narration contradicts the calendar: the weekday is corrected by code")
    loop._trace.event("final_rewrite", "wrong weekday in a narration corrected by code", problem=True)
    return await _replace(loop, turn, message_id, swapped)


async def review(loop: Any, turn: Any, message_id: str) -> tuple[bool, str]:
    """(True, id): withdrawn, one note asks again; (False, id): save the answer (its weekdays are right)."""
    if not applies(loop):
        return False, message_id
    if getattr(turn, "tool_calls", None):
        return False, await _narration(loop, turn, message_id)
    fixed = getattr(loop, "_date_fixed", "")
    if fixed and (getattr(turn, "call_failed", False) or not (turn.content or "").strip()):
        logger.info("The rewrite of a wrong date failed: the first answer, with the weekday corrected")
        loop._trace.event("final_rewrite", "wrong weekday corrected by code", problem=True)
        turn.call_failed = False
        return False, await _replace(loop, turn, message_id, fixed)
    if getattr(turn, "call_failed", False):
        return False, message_id
    text = turn.content or ""
    hits = reviewed(text, turn_moment(loop), _sources(loop))
    if not hits:
        return False, message_id
    swapped = corrected(text, hits)
    if not getattr(loop, "_date_noted", False) and turn.done_reason != "length" and loop._config.stream_to_user:
        loop._date_noted = True
        loop._date_fixed = swapped
        logger.info("Final answer contradicts the calendar: withdrawn, one reminder")
        loop._trace.event("final_rewrite", "Final answer contradicts the calendar", problem=True)
        await withdraw(loop, message_id)
        from engine.agents.loop.final_rewrites import rewrite_note
        loop.add_note(rewrite_note(loop, note(hits), text))   # the withdrawn answer, then SILENT: no apology
        return True, message_id
    if swapped != text:
        logger.info("Final answer contradicts the calendar: the weekday is corrected by code")
        loop._trace.event("final_rewrite", "wrong weekday corrected by code", problem=True)
        return False, await _replace(loop, turn, message_id, swapped)
    return False, message_id


def stated_hits(text: str) -> list[Hit]:
    """Weekdays against the calendar in a text that names one year, whatever the year: a date is arithmetic."""
    years = set(YEAR.findall(text or ""))
    if len(years) != 1:
        return []
    year = int(years.pop())
    return [hit for hit in _date_hits(_masked(text), date(year, 7, 1)) if hit.day and hit.day.year == year]


def note_reasoning(loop: Any, turn: Any) -> None:
    """
    agent.check_stated_dates, a coding step: the truth of a weekday it stated, once a turn, in the next request (no
    extra call). Three sessions spent 100+ s on "March 1, 2024 is a Sunday" (bench m03: the 1st is a Friday), the one
    that ran date.weekday() passed. Measured on data/traces (47 coding sessions, 657 steps, 0.03 ms a step): fires in 7
    steps of 4 sessions, all real; arithmetic in prose: 10 claims, the only "wrong" one a false alarm, so not checked.
    """
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(agent, "check_stated_dates", False) or not getattr(loop._config, "coding", False) \
            or getattr(loop, "_date_noted", False):
        return
    text = f"{getattr(turn, 'thinking', '') or ''}\n{turn.content or ''}"[-MAX_REASONING_CHARS:]
    hits = stated_hits(text)
    if hits:
        loop._date_noted = True
        loop._trace.event("fact_check", hits[0].fact, problem=False)
        facts = list(dict.fromkeys(hit.fact for hit in hits))
        loop.add_note(REASONING_NOTE.format(facts="; ".join(facts[:MAX_FACTS])))


def fix_written(loop: Any, call: dict) -> None:
    """
    The same swap on what a chat turn writes (a note or a text file; never code): live 2026-10-25 "departure Sunday 31
    October 2026" went into a checklist and into the working memory, and it was read back for six days.
    """
    arguments = call.get("arguments")
    if call.get("name") not in WRITE_TOOLS or not isinstance(arguments, dict) or not applies(loop):
        return
    path = str(arguments.get("path") or "")
    content = arguments.get("content")
    if not isinstance(content, str) or (path and not path.lower().endswith(TEXT_SUFFIXES)):
        return
    hits = [hit for hit in reviewed(content, turn_moment(loop), _sources(loop)) if hit.end > hit.start]
    if hits:
        logger.info("%s writes a weekday against the calendar: corrected by code", call.get("name"))
        loop._trace.event("final_rewrite", "wrong weekday in a written text corrected by code", problem=True)
        arguments["content"] = corrected(content, hits)


__all__ = ["Hit", "applies", "check", "corrected", "fix_written", "note", "note_reasoning", "review", "reviewed",
           "stated_hits", "turn_moment"]
