"""
The hour and the day a line lives in. A model writes an exchange as a story whose day runs on; the clock does not.
Two rules, no model:

  wishes(text, now)    a leave-taking wish of the wrong hour becomes the one of this hour ("buonanotte" at 08:30 ->
                       "buona giornata", "buona serata" at 12:15 -> "buon pomeriggio"); quotes and code left alone.
                       A wish in free words too ("ti auguro una bella notte", "goditi la serata"): the part of the day
                       it names becomes this hour's ("giornata", "serata", "notte").
  weekdays(text, now)  a weekday tied to today, tomorrow, yesterday or a date is the calendar's ("buon martedì" on a
                       Wednesday -> "buon mercoledì", "martedì 7 novembre" -> the weekday of that date); "questo sabato
                       mattina" said on a Sunday -> "questa domenica mattina", never a "questo sabato" of a plan
                       ("questo sabato andremo").

HOURS (ours, Italian use; the owner's local hour): a night wish ("buonanotte", "sogni d'oro") from 20:00 to 04:59;
an evening one ("buona serata") from 16:00; a day one ("buona giornata") from 05:00 to 17:59; "buon pomeriggio" from
12:00 to 17:59; "buona mattinata" from 05:00 to 11:59. The wish of the hour: "buona giornata" 05-12, "buon pomeriggio"
13-15, "buona serata" 16-19, "buonanotte" 20-04. A "buonasera" is right from EVENING_GREETING_FROM (greetings.py).
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

SHOWN = re.compile(r"```.*?```|`[^`\n]*`|\"[^\"\n]*\"|“[^”\n]*”|«[^»\n]*»", re.DOTALL)


def _hours(first: int, last: int) -> frozenset:
    """The hours from `first` to `last` included, across midnight when last < first."""
    return frozenset(range(first, last + 1)) if first <= last else frozenset(set(range(first, 24)) | set(range(0, last + 1)))


# ---- the wishes of a goodbye ----------------------------------------------------------------------------------------
NIGHT_WISH, EVENING_WISH, DAY_WISH = _hours(20, 4), _hours(16, 4), _hours(5, 17)
AFTERNOON_WISH, MORNING_WISH = _hours(12, 17), _hours(5, 11)
WISH = re.compile(r"(?<![\w\"“«])(buona\s*notte|buonanotte|buon\s+riposo|buona\s+serata|buona\s+giornata|buon\s+pomeriggio|"
                  r"buona\s+mattinata|good\s*night|have\s+a\s+(?:good|nice|lovely)\s+(?:evening|day|afternoon))\b",
                  re.IGNORECASE)


def wish_of(hour: int, english: bool = False) -> str:
    """The leave-taking wish of this hour."""
    if 5 <= hour <= 12:
        return "have a nice day" if english else "buona giornata"
    if 13 <= hour <= 15:
        return "have a nice afternoon" if english else "buon pomeriggio"
    if 16 <= hour <= 19:
        return "have a nice evening" if english else "buona serata"
    return "good night" if english else "buonanotte"


def _allowed(wish: str) -> frozenset:
    key = " ".join(wish.lower().split())
    if "notte" in key or "night" in key or "riposo" in key:
        return NIGHT_WISH
    if "serata" in key or "evening" in key:
        return EVENING_WISH
    if "pomeriggio" in key or "afternoon" in key:
        return AFTERNOON_WISH
    if "mattinata" in key:
        return MORNING_WISH
    return DAY_WISH


def _cased(word: str, like: str) -> str:
    return word[:1].upper() + word[1:] if like[:1].isupper() else word


def _outside_quotes(text: str, change) -> str:
    parts, last = [], 0
    for shown in SHOWN.finditer(text):
        parts.append(change(text[last:shown.start()]))
        parts.append(shown.group(0))
        last = shown.end()
    parts.append(change(text[last:]))
    return "".join(parts)


# a wish in free words: the part of the day it names (all feminine: the article and the adjectives stay)
WISHED = re.compile(r"(?i)(?P<head>\b(?:che\s+(?:la\s+)?(?:tua|vostra|nostra)\s+|(?:ti|vi|le)\s+auguro\s+(?:una?\s+|"
                    r"la\s+)?(?:(?:dolce|buona|serena|bella|tranquilla|piacevole|felice|splendida)\s+)?|"
                    r"(?:goditi|godetevi|passa|passate|trascorri)\s+(?:una?\s+|la\s+)?(?:(?:dolce|buona|serena|bella|"
                    r"tranquilla)\s+)?))(?P<part>serata|nottata|notte|giornata|mattinata)\b")
PART_WISH = {"serata": "buona serata", "nottata": "buonanotte", "notte": "buonanotte", "giornata": "buona giornata",
             "mattinata": "buona mattinata"}


def _part_of(hour: int) -> str:
    return "giornata" if 5 <= hour <= 15 else "serata" if 16 <= hour <= 19 else "notte"


def wishes(text: str, now: datetime | None = None) -> str:
    """The text with each leave-taking wish of the wrong hour made the one of this hour (quotes and code left alone)."""
    hour = (now or datetime.now()).hour

    def part_right(match: re.Match) -> str:
        part = match.group("part")
        if hour in _allowed(PART_WISH[part.lower()]):
            return match.group(0)
        return match.group("head") + _cased(_part_of(hour), part)

    if text and WISHED.search(text):
        text = _outside_quotes(text, lambda piece: WISHED.sub(part_right, piece))
    if not text or not WISH.search(text):
        return text

    def right(match: re.Match) -> str:
        said = match.group(1)
        if hour in _allowed(said):
            return said
        english = bool(re.match(r"(?i)good|have", said))
        return _cased(wish_of(hour, english), said)

    return _outside_quotes(text, lambda part: WISH.sub(right, part))


# ---- the weekday ---------------------------------------------------------------------------------------------------
DAYS_IT = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
DAYS_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS_IT = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre",
             "novembre", "dicembre"]
MONTHS_EN = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
             "november", "december"]
_DAY = (r"(lunedì|martedì|mercoledì|giovedì|venerdì|lunedi|martedi|mercoledi|giovedi|venerdi|sabato|domenica|"
        r"monday|tuesday|wednesday|thursday|friday|saturday|sunday)")
NOT_A_DAY = r"(?!\s+(?:sant[oa]|grasso|ness?ero|nero|black|good|delle\s+ceneri|di\s+passione)\b)"
TODAY = re.compile(rf"(?i)\b(?:(buon[a']?\s*)|(?:oggi\s+(?:è\s+|e'\s+)?)|(?:happy\s+)|(?:today\s+is\s+)|"
                   rf"(?:(?:sera|serata|mattina|mattinata|pomeriggio|notte|nottata)\s+di\s+))(?P<day>{_DAY[1:-1]}){NOT_A_DAY}\b(?!,?\s+\d)")
TOMORROW = re.compile(rf"(?i)\b(?:domani|tomorrow)\b(?P<between>[^.!?;\n]{{0,32}}?)"
                      rf"(?P<adjective>\b(?:un\s+altro|un['’]altra|un\s+nuovo|una\s+nuova|another|a\s+new)\s+)?"
                      rf"(?P<day>{_DAY[1:-1]}){NOT_A_DAY}\b")
YESTERDAY = re.compile(rf"(?i)\b(?:ieri|yesterday)\b(?P<between>[^.!?;\n]{{0,32}}?)(?P<day>{_DAY[1:-1]}){NOT_A_DAY}\b")
# "questo sabato mattina" of now: a part of the day or the clause's end after it, never a plan ("questo sabato andremo")
THIS = re.compile(rf"(?i)\b(?P<this>quest[oa])\s+(?P<day>{_DAY[1:-1]}){NOT_A_DAY}\b(?=\s+(?:mattina|mattinata|"
                  rf"pomeriggio|sera|serata)\b|\s*[.,;:!?]|\s+(?:che\s+ci|così|insieme|speciale|tranquill\w*|seren\w*|"
                  rf"di\s+(?:sole|pioggia|calma|pace))\b)")
PLANNED = re.compile(r"(?i)\b\w+(?:rò|rai|rà|remo|rete|ranno)\b|\bprossim\w*|\bdomani\b|\bscors\w*")
DATED = re.compile(rf"(?i)\b(?P<day>{_DAY[1:-1]}),?\s+(?P<date>\d{{1,2}})(?:°|º)?\s+(?P<month>"
                   rf"{'|'.join(MONTHS_IT + MONTHS_EN)})\b")


def _index(day: str) -> int:
    key = day.lower().replace("lunedi", "lunedì").replace("martedi", "martedì").replace("mercoledi", "mercoledì")
    key = key.replace("giovedi", "giovedì").replace("venerdi", "venerdì")
    if key in DAYS_IT:
        return DAYS_IT.index(key)
    return [name.lower() for name in DAYS_EN].index(key)


def _name(index: int, like: str) -> str:
    english = like.lower() in [name.lower() for name in DAYS_EN]
    word = DAYS_EN[index] if english else DAYS_IT[index]
    return word if english else _cased(word, like)


def _feminine(index: int) -> bool:
    return index == 6                                  # "la domenica", every other day "il"


def _dated(day: int, month: int, today: date) -> date | None:
    """The date `day`/`month` nearest to today (last December seen from January, next January from December)."""
    best = None
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            moment = date(year, month, day)
        except ValueError:
            continue
        if best is None or abs((moment - today).days) < abs((best - today).days):
            best = moment
    return best


def weekdays(text: str, now: datetime | None = None) -> str:
    """The text with each weekday tied to today, tomorrow, yesterday or a date made the calendar's."""
    if not text or not re.search(_DAY, text, re.IGNORECASE):
        return text
    today = (now or datetime.now()).date()

    def on_today(match: re.Match) -> str:
        said, index = match.group("day"), today.weekday()
        if _index(said) == index:
            return match.group(0)
        head = match.group(0)[:match.start("day") - match.start()]
        if match.group(1):                             # "buon venerdì" / "buona domenica": the wish agrees
            head = _cased("buona " if _feminine(index) else "buon ", match.group(1))
        return head + _name(index, said)

    def on_day(target: date):
        def change(match: re.Match) -> str:
            said, index = match.group("day"), target.weekday()
            if _index(said) == index:
                return match.group(0)
            head = match.group(0)[:match.start("day") - match.start()]
            adjective = match.groupdict().get("adjective")
            if adjective and not adjective.lower().startswith(("another", "a new")):
                agreed = {("altro", True): "un'altra ", ("altra", False): "un altro ", ("nuovo", True): "una nuova ",
                          ("nuova", False): "un nuovo "}
                kind = "altr" if "altr" in adjective.lower() else "nuov"
                said_feminine = adjective.lower().rstrip().endswith("a")
                key = (kind + ("a" if said_feminine else "o"), _feminine(index))
                if key in agreed:
                    head = head[:len(head) - len(adjective)] + _cased(agreed[key], adjective)
            return head + _name(index, said)
        return change

    def on_date(match: re.Match) -> str:
        month_word = match.group("month").lower()
        month = (MONTHS_IT.index(month_word) if month_word in MONTHS_IT else MONTHS_EN.index(month_word)) + 1
        moment = _dated(int(match.group("date")), month, today)
        if moment is None or _index(match.group("day")) == moment.weekday():
            return match.group(0)
        return _name(moment.weekday(), match.group("day")) + match.group(0)[len(match.group("day")):]

    def on_this(match: re.Match) -> str:
        said, index = match.group("day"), today.weekday()
        sentence = re.split(r"[.!?;\n]", match.string[match.start():])[0]
        if _index(said) == index or PLANNED.search(match.string[max(0, match.start() - 60):match.start()] + sentence):
            return match.group(0)
        this = _cased("questa" if _feminine(index) else "questo", match.group("this"))
        return f"{this} {_name(index, said)}"

    def change(part: str) -> str:
        part = THIS.sub(on_this, part)
        part = DATED.sub(on_date, part)
        part = TODAY.sub(on_today, part)
        part = TOMORROW.sub(on_day(today + timedelta(days=1)), part)
        return YESTERDAY.sub(on_day(today - timedelta(days=1)), part)

    return _outside_quotes(text, change)


# "Buonasera" from 16:00, as "buona serata"
EVENING_GREETING_FROM = 16


__all__ = ["weekdays", "wish_of", "wishes"]
