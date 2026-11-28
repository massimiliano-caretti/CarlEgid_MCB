"""
The hour and the day a talk line lives in (the persons' talks of 5-7 November 2026, qwen3.5:9b): a talk
begun at 08:31 drifted to the sunset and ended with five "Buonanotte" at 08:33; "Buon fine giornata ... buona serata"
at 12:16 after "Buongiorno"; "Domani ci sarà un altro venerdì" on a Friday. The model writes a talk as a story whose
day runs on; the clock does not. Three rules, no model:

  wishes(text, now)    a leave-taking wish of the wrong hour becomes the one of this hour ("buonanotte" at 08:33 ->
                       "buona giornata", "buona serata" at 12:16 -> "buon pomeriggio"); quotes and code left alone.
                       A wish in free words too (a talk of theirs: an evening wished in the morning, in free words):
                       the part of the day a wish names ("che la tua serata sia", "ti auguro una dolce
                       notte", "goditi la serata") becomes this hour's ("giornata", "serata", "notte").
  weekdays(text, now)  a weekday tied to today, tomorrow, yesterday or a date is the calendar's ("buon venerdì" on a
                       Saturday -> "buon sabato", "domani ... un altro venerdì" on a Friday -> "un altro sabato",
                       "venerdì 7 novembre" -> "sabato 7 novembre"); "questo sabato mattina" said on a Sunday (8
                       November) -> "questa domenica mattina", never a "questo sabato" of a plan ("questo sabato
                       andremo").
  off_hour(sentence)   the part of the day a sentence says it is NOW when it is not ("il sole tramonta", "il sole
                       scendere" at 08:17, "sogni tranquilli" at 16:04, "chiudere questo nostro pomeriggio" at 19:09
                       (15 November), "questa serata", "prima che arrivi la notte", "sogni d'oro" in the
                       morning): the talk checks rewrite it once, then drop it (talk_voice.found, kind "wrong_hour");
                       in more words too (LIVED_NOW: "come stai passando questa sera?", "questa pace serale",
                       "grazie per questa splendida serata", a "Buonasera" opening a sentence before 16:00), never of
                       another day ("ieri sera").

HOURS (ours, Italian use; the owner's local hour): a night wish ("buonanotte", "sogni d'oro") from 20:00 to 04:59;
an evening one ("buona serata") from 16:00; a day one ("buona giornata") from 05:00 to 17:59; "buon pomeriggio" from
12:00 to 17:59; "buona mattinata" from 05:00 to 11:59. The wish of the hour: "buona giornata" 05-12, "buon pomeriggio"
13-15, "buona serata" 16-19, "buonanotte" 20-04. A sentence that says it is evening is right from 16:00 to 04:59,
night from 21:00 to 04:59, morning from 04:00 to 11:59, afternoon from 12:00 to 18:59; the evening or the night as
near ("prima che arrivi la notte") from 14:00. A sentence opened by "buonasera" is right from 16:00 to 04:59, by
"buongiorno" from 04:00 to 17:59 (ending.greeting_of: "buon pomeriggio" 13-15).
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


# A date of the month said as today's (their talk of 11 November: "qui oggi, il 1° novembre", "è ora sera del 13
# novembre", "questa serata tranquilla del 13 novembre" on the 11th; the friend then said the wrong date back): made
# the calendar's, as a weekday is. Only the date right after a word of now ("oggi", "stasera", "questa sera"...), with
# at most a part of the day and one word of how it is between: "oggi ripenso al 1° novembre" stays
NOW_WORD = (r"(?:oggi|stasera|stamattina|stamani|stanotte|adesso|ora|quest[ao]\s+(?:sera|serata|mattina|mattinata|"
            r"notte|nottata|giornata|pomeriggio)|today|tonight|this\s+(?:evening|morning|afternoon))")
NOW_DATE = re.compile(
    rf"(?i)\b(?P<head>{NOW_WORD}(?:\s*,)?(?:\s+(?:è|e'|siamo|is|it's))?(?:\s+(?:ora|adesso))?"
    rf"(?:\s+(?:sera|serata|mattina|mattinata|pomeriggio|notte|giornata))?"
    rf"(?:\s+(?:tranquill|seren|bell|fredd|piovos|calm|dolc|lung|special|quiet|calm)\w*)?"
    rf"\s*,?\s*(?:(?:il|del|di|al|nel|the)\s+|(?:l|dell|all|nell)['’]\s*)?)(?P<date>\d{{1,2}})(?P<mark>°|º)?\s+(?P<month>"
    rf"{'|'.join(MONTHS_IT + MONTHS_EN)})\b")


ELIDED = {"il": "l'", "del": "dell'", "al": "all'", "nel": "nell'"}
VOWEL_DAYS = (8, 11)                        # "l'8", "dell'11": the article before a date said with a vowel


def _article(head: str, day: int) -> str:
    """The article before the date agreed with the new day ("del 13" -> "dell'11", "dell'8" -> "del 13")."""
    full = re.search(r"(?i)\b(il|del|al|nel)\s+$", head)
    if full and day in VOWEL_DAYS:
        return head[:full.start()] + _cased(ELIDED[full.group(1).lower()], full.group(1))
    elided = re.search(r"(?i)\b(l|dell|all|nell)['’]\s*$", head)
    if elided and day not in VOWEL_DAYS:
        word = {value[:-1]: key for key, value in ELIDED.items()}[elided.group(1).lower()]
        return head[:elided.start()] + _cased(word, elided.group(1)) + " "
    return head


def dates(text: str, now: datetime | None = None) -> str:
    """The text with each date said as today's made today's date ("oggi, il 1° novembre" on the 11th: "11")."""
    if not text or not re.search(r"\d", text):
        return text
    today = (now or datetime.now()).date()

    def on_now(match: re.Match) -> str:
        word = match.group("month").lower()
        english = word in MONTHS_EN and word not in MONTHS_IT
        month = _cased((MONTHS_EN if english else MONTHS_IT)[today.month - 1], match.group("month"))
        if int(match.group("date")) == today.day and word in (MONTHS_IT[today.month - 1], MONTHS_EN[today.month - 1]):
            return match.group(0)
        mark = "°" if match.group("mark") and today.day == 1 else ""
        return f"{_article(match.group('head'), today.day)}{today.day}{mark} {month}"

    return _outside_quotes(text, lambda part: NOW_DATE.sub(on_now, part))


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


# ---- a sentence that moves the talk to another part of the day ------------------------------------------------------
EVENING_NOW, NIGHT_NOW, MORNING_NOW, AFTERNOON_NOW = _hours(16, 4), _hours(21, 4), _hours(4, 11), _hours(12, 18)
NEAR_EVENING = _hours(14, 4)
SAYS_NOW = (
    ("evening", EVENING_NOW, re.compile(
        r"(?i)\b(?:il\s+)?sole\s+(?:che\s+)?(?:sta\s+)?(?:tramont\w*|cal(?:a|ando|are)|scend(?:e|endo|ere)|si\s+spegne)\b|"
        r"\bmentre\s+(?:il\s+)?(?:sole|giorno)\s+(?:tramont\w*|cala|scende|finisce)|\btramonto\s+(?:che\s+)?(?:arriva|scende)|"
        r"\b(?:quest[ao]|sta|nostra|la\s+nostra)\s+serata\b|\bin\s+questa\s+sera\b|\bquesta\s+sera\s+di\s+\w+|"
        r"\b(?:arriva|scende|cala)\s+la\s+sera\b|"
        # their talk of 9 November, 13:31-13:33: "i miei sogni calmi di stasera", "ho passato la serata leggendo"
        r"\bsogn\w*[^.!?]{0,30}\bdi\s+stasera\b|(?<!ieri\s)(?<!ieri,\s)\bho\s+passato\s+la\s+serata\b(?![^.!?]*\bieri\b)|"
        r"\b(?:chiuder\w*|chiudiamo|conclud\w*|finire|finiamo|terminare)\s+(?:la|questa|questo|il\s+nostro|la\s+nostra)\s+"
        r"(?:giornata|lunedì|martedì|mercoledì|giovedì|venerdì|sabato|domenica|serata)\b|"
        r"\b(?:buon\s+)?fine\s+(?:della\s+)?giornata\b|"
        r"\bthe\s+sun\s+is\s+(?:setting|going\s+down)\b|\bthis\s+evening\s+of\b")),
    ("evening", NEAR_EVENING, re.compile(            # "... prima che arrivi la notte" at 08:33: the night is near
        r"(?i)\bprima\s+che\s+(?:arrivi|scenda|cali)\s+la\s+(?:sera|notte)\b")),
    ("night", NIGHT_NOW, re.compile(
        r"(?i)\bsogni\s+(?:d['’]oro|dolci|sereni|belli|tranquilli)\b|\b(?:un\s+)?bel\s+sogno\b|\bbei\s+sogni\b|\bbuon\s+riposo\b|\bnotte\s+(?:serena|fonda|tranquilla)\b|\b(?:è|e')\s+notte\b|"
        r"\b(?:è\s+)?(?:ora|tempo)\s+di\s+(?:dormire|andare\s+a\s+letto|spegnere)\b|"
        r"\b(?:vado|andiamo|andare|me\s+ne\s+vado)\s+a\s+(?:dormire|letto)\b|\b(?:mi\s+)?addormento\b|"
        r"\bsweet\s+dreams\b|\btime\s+(?:for|to)\s+(?:bed|sleep)\b")),
    ("morning", MORNING_NOW, re.compile(
        r"(?i)\b(?:il\s+)?sole\s+(?:che\s+)?(?:sta\s+)?(?:sorge|sorgendo|nasce|spunta)\b|\b(?:è|e')\s+mattina\b|"
        r"\b(?:inizi\w*|cominci\w*)\s+(?:bene\s+)?(?:la|questa|questa\s+nostra)\s+giornata\b|"
        r"\bbuon\s+inizio\s+(?:di\s+)?giornata\b|\bthe\s+sun\s+is\s+rising\b")),
    ("afternoon", AFTERNOON_NOW, re.compile(
        r"(?i)\b(?:è|e')\s+pomeriggio\b|\bpomeriggio\s+di\s+(?:lunedì|martedì|mercoledì|giovedì|venerdì|sabato|"
        r"domenica|gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre)\b|"
        r"\bquesto\s+(?:\w+\s+)?pomeriggio\s+(?:di|del)\s|"
        # their talk of 10 November, 19:00: "ora tu come stai sentendo il pomeriggio?" in the evening
        r"\b(?:stai|sto|stiamo)\s+(?:sentendo|vivendo|passando|trascorrendo)\s+(?:il|questo)\s+pomeriggio\b|"
        r"\b(?:com['’]è|come\s+va|come\s+procede)\s+(?:il\s+(?:tuo\s+)?|questo\s+)pomeriggio\b|"
        # their talk of 15 November, 19:09: a line closing "our afternoon" in the evening
        r"\b(?:chiuder\w*|chiudiamo|conclud\w*|finire|finiamo|terminare)\s+(?:questo|il)\s+(?:nostro\s+)?pomeriggio\b")),
)
# a finer part of the day said to be now ("è già tarda mattinata" at 08:00, their talk of 19 November): early or late
# in its part, each with the hours it may be said in
_NOW_LEAD = r"(?i)\b(?:(?:è|e'|siamo)\s+(?:già\s+|ormai\s+|ancora\s+)?(?:in\s+|nel\s+|nella\s+)?|in\s+quest[oa]\s+)"
FINE_PARTS = (
    ("morning", _hours(10, 13), re.compile(_NOW_LEAD + r"(?:tarda|fine)\s+mattinata\b")),
    ("morning", _hours(4, 9), re.compile(_NOW_LEAD + r"(?:prima\s+mattina|primo\s+mattino|mattina\s+presto)\b")),
    ("afternoon", _hours(12, 15), re.compile(_NOW_LEAD + r"primo\s+pomeriggio\b")),
    ("afternoon", _hours(15, 19), re.compile(_NOW_LEAD + r"tardo\s+pomeriggio\b")),
    ("evening", _hours(20, 1), re.compile(_NOW_LEAD + r"(?:tarda\s+serata|tarda\s+sera)\b")),
    ("evening", _hours(17, 21), re.compile(_NOW_LEAD + r"prima\s+serata\b")),
)
SAYS_NOW = SAYS_NOW + FINE_PARTS
PARTS_IT = {"morning": "mattina", "afternoon": "pomeriggio", "evening": "sera", "night": "notte"}

# The part of the day lived now in more words (their talks of 13 November, both speakers, all in the early
# afternoon: asked how she spends "questa sera", greeted "Buonasera" with an evening calm, thanked for "questa
# serata", a loud sound "di stasera" that broke her sleep; and "in questo pomeriggio" at 19:34). A part named with a word of now: thanked for, lived in, being
# spent, this one with a word of how it is, an adjective of it on something of now, a greeting opening a sentence,
# "stasera" with a past verb; never one of another day ("ieri sera", "la serata di ieri", "domani mattina", "ogni
# sera"): NOT_NOW near it leaves it alone.
_HOW = (r"(?:bell|splendid|dolc|seren|tranquill|lung|piacevol|magnific|meraviglios|calm|quiet|lovely|nice|"
        r"wonderful|beautiful|peaceful)\w*")
_ADJ = rf"(?:{_HOW}\s+)?"
_PART_IT = {"evening": r"sera(?:ta)?", "night": r"not(?:te|tata)", "morning": r"mattin(?:a|ata|o)",
            "afternoon": r"pomeriggio"}
_SPAN = {"evening": "serata", "night": "nottata", "morning": "mattinata"}    # the part as a span lived
_PART_EN = {"evening": r"evening", "night": r"night", "morning": r"morning", "afternoon": r"afternoon"}
_ADJECTIVE = {"evening": r"seral[ei]", "night": r"notturn[aoei]", "morning": r"mattutin[aoei]",
              "afternoon": r"pomeridian[aoei]"}
_NOW_WORD = r"(?:quest[ao]|sta|nostr[ao]|vostr[ao])"                  # never "mia": "il mio sonno notturno" is past
_LIVED = r"(?:passando|vivendo|trascorrendo|sentendo|godendo|spending|enjoying)"
_THANKS_IT, _THANKS_EN = r"\bgrazie\s+(?:per|di|della|del)\s+", r"\b(?:thanks|thank\s+you)\s+for\s+"


def _lived_now(part: str) -> tuple[re.Pattern, re.Pattern]:
    """The words that live `part` of the day now (see LIVED_NOW): (always now, now unless told in the past)."""
    it, en, adjective = _PART_IT[part], _PART_EN[part], _ADJECTIVE[part]
    always = "|".join((
        rf"{_THANKS_IT}(?:quest[ao]\s+|la\s+|il\s+)?{_ADJ}(?:{it})\b",           # "grazie per questa bella serata"
        rf"\b{_LIVED}\s+(?:il|la|lo|questo|questa|il\s+tuo|la\s+tua)\s+{_ADJ}(?:{it})\b",   # "stai passando la serata"
        rf"\b(?:godiamo|godo|godi|goditi|godendo)\s+(?:della|la|questa)\s+[\w']+\s+{adjective}\b",
        rf"{_THANKS_EN}(?:this|the)\s+{_ADJ}(?:{en})\b" + (rf"|{_THANKS_EN}tonight\b" if part == "evening" else ""),
        rf"\b{_LIVED}\s+(?:this|the|your)\s+{_ADJ}(?:{en})\b|\bthis\s+{_ADJ}(?:{en})\s+together\b"))
    told = "|".join((
        rf"\bin\s+quest[ao]\s+{_ADJ}(?:{it})\b",                                   # "in questo pomeriggio"
        rf"\bquest[ao]\s+(?:{it})\s+(?:insieme|{_HOW})\b",                          # "questa sera tranquilla"
        *([rf"\bquest[ao]\s+{_ADJ}{_SPAN[part]}\b"] if part in _SPAN else []),     # "questa bella serata"
        rf"\b{_NOW_WORD}\s+(?:[\w']+\s+)?[\w']+\s+{adjective}\b"))                 # "questa pace serale"
    return re.compile(always, re.IGNORECASE), re.compile(told, re.IGNORECASE)


# "Buonasera" from 16:00, as "buona serata" (their talk of 23 November opened with it at 15:42: in the afternoon)
EVENING_GREETING_FROM = 16
# a part of today already gone, told in the past ("in questa mattina ho letto" at 20:00) is no wrong hour
PASSED = {"morning": _hours(12, 3), "afternoon": _hours(19, 3), "night": _hours(5, 15), "evening": frozenset()}
PAST_TENSE = re.compile(r"(?i)\b(?:ho|hai|ha|abbiamo|avete|hanno|sono|sei|è|e'|siamo|siete)\s+"
                        r"(?:\w+\s+)?\w+(?:t|s)[oaie]\b|\b\w+(?:[aei]v[oia])\b|"
                        r"\b(?:era|erano|ero|eravamo|fu|furono)\b")   # "ho letto", "era buono"
NOT_NOW = re.compile(r"(?i)\b(?:ieri|l['’]altr[ao]|scors[ao]|domani|prossim[ao]|ogni|tutte\s+le|tutti\s+i|"
                     r"di\s+solito|sempre|yesterday|last|tomorrow|next|every|usually)\b")
GREETS = (("evening", _hours(EVENING_GREETING_FROM, 4), re.compile(r"(?i)^[\W_]*(?:buona\s*sera|good\s+evening)\b")),
          ("morning", _hours(4, 17), re.compile(r"(?i)^[\W_]*(?:buon\s*giorno|good\s+morning)\b")))
# tonight told as gone: "quel suono forte di stasera ha spezzato", "questa sera ci sia stata", "stasera ho letto"
TONIGHT_PAST = re.compile(r"(?i)\b(?:di\s+)?(?:stasera|quest[ao]\s+sera(?:ta)?)\s+(?:\w+\s+)?(?:ci\s+|mi\s+|l['’]\s*)?"
                          r"(?:ho|hai|ha|abbiamo|avete|hanno|sono|sia|è|e'|fosse|siamo)\s+(?:stat[oaie]\s+)?"
                          r"\w+(?:at|ut|it)[oaie]\b")
LIVED_NOW = tuple((part, hours, _lived_now(part)) for part, hours in
                  (("evening", EVENING_NOW), ("night", NIGHT_NOW), ("morning", MORNING_NOW),
                   ("afternoon", AFTERNOON_NOW)))


def _now_said(plain: str, hour: int) -> str:
    """The part of the day `plain` says it is now in the words of LIVED_NOW, GREETS and TONIGHT_PAST when it is not."""
    for part, hours, pattern in GREETS:
        if hour not in hours and pattern.search(plain):
            return part
    if hour not in EVENING_NOW and TONIGHT_PAST.search(plain):
        return "evening"
    for part, hours, (always, told) in LIVED_NOW:
        if hour in hours:
            continue
        gone = hour in PASSED[part] and PAST_TENSE.search(plain)
        for match in [*always.finditer(plain), *([] if gone else told.finditer(plain))]:
            if not NOT_NOW.search(plain[max(0, match.start() - 25):match.end() + 25]):
                return part
    return ""


# Today's part of the day in a weekday, the present's part, a sleep wished (their talk of Saturday 14 November,
# 14:50-14:51: the evening's tiredness felt "ora", "sabato sera" twice on that Saturday afternoon, and a good night's
# sleep wished to both): today's weekday with a part of the day that is not now
# ("sabato sera" on a Saturday afternoon; another day's "venerdì sera" stays), a part "della sera" with a word of now
# beside it, a night's sleep wished out of the night's wishing hours (NIGHT_WISH). Never a plan nor another day
# (PLANNED, NOT_NOW), nor a question ("dormi bene, di solito?").
_PART_WORD = {"sera": "evening", "serata": "evening", "notte": "night", "nottata": "night", "mattina": "morning",
              "mattinata": "morning", "pomeriggio": "afternoon", "evening": "evening", "night": "night",
              "morning": "morning", "afternoon": "afternoon"}
PART_HOURS = {"evening": EVENING_NOW, "night": NIGHT_NOW, "morning": MORNING_NOW, "afternoon": AFTERNOON_NOW}
_PARTS = r"sera|serata|notte|nottata|mattina|mattinata|pomeriggio|evening|night|morning|afternoon"
DAY_PART = re.compile(rf"(?i)\b(?P<day>{_DAY[1:-1]}){NOT_A_DAY}\s+(?P<part>{_PARTS})\b|"
                      rf"\b(?P<part2>{_PARTS})\s+(?:di|del|della|of)\s+(?P<day2>{_DAY[1:-1]}){NOT_A_DAY}\b")
# "prima della notte", "in attesa della sera": a part still to come, never now
OF_THE_PART = re.compile(r"(?i)\b(?!(?:prima|dopo|attesa|arrivo|vigilia|verso|fino|entro)\b)[\w']{3,}\s+(?:della|di)\s+"
                         r"(?P<part>sera|notte|mattina)\b|"
                         r"\b(?:the\s+)?(?P<en>evening|night|morning)(?:'s)?\s+(?:tiredness|calm|quiet|light|air)\b")
NOW_CUE = re.compile(r"(?i)\b(?:ora|adesso|in\s+questo\s+momento|si\s+fa(?:nno)?\s+sentire|sta(?:nno)?\s+"
                     r"arrivando|now|right\s+now)\b")
SLEEP_WISH = re.compile(r"(?i)\b(?:che\s+)?(?:tu\s+|voi\s+)?(?:dorm(?:a|ano|iate|ite)\s+bene|dormi\s+bene|"
                        r"buon\s+sonno|(?:fai|fate)\s+(?:bei|dolci)\s+sogni|sleep\s+(?:well|tight)|"
                        r"(?:ci|ti|vi)\s+porti\s+(?:un\s+)?(?:bel\s+|lungo\s+)?sonno(?:\s+profondo)?)\b")


def _day_part_said(plain: str, now: datetime) -> str:
    """The part of the day `plain` gives today by DAY_PART, OF_THE_PART or SLEEP_WISH when it is not now."""
    hour = now.hour
    if hour not in NIGHT_WISH and "?" not in plain and SLEEP_WISH.search(plain):
        return "night"
    for found in DAY_PART.finditer(plain):
        part = _PART_WORD[(found.group("part") or found.group("part2")).lower()]
        around = plain[max(0, found.start() - 40):found.end() + 40]
        if _index(found.group("day") or found.group("day2")) == now.weekday() and hour not in PART_HOURS[part] \
                and not NOT_NOW.search(around) and not PLANNED.search(around):
            return part
    if NOW_CUE.search(plain) and not NOT_NOW.search(plain):
        for found in OF_THE_PART.finditer(plain):
            part = _PART_WORD[(found.group("part") or found.group("en")).lower()]
            if hour not in PART_HOURS[part]:
                return part
    return ""


# Tonight lived now before it comes (their talk of 21 November, 20:09: "grazie per avermi accompagnato anche stanotte"):
# "stanotte" thanked for, "anche stanotte", "stanotte insieme" in the afternoon or the evening, before the night; in the
# morning "stanotte" is the night gone, and a wish or a plan for the night to come stays ("spero che stanotte dorma")
TONIGHT_HOURS = range(12, 21)
TONIGHT_NOW = re.compile(r"(?i)\bgrazie\s+(?:per|di)\b[^.!?]{0,60}?\b(?:stanotte|questa\s+notte)\b|\banche\s+stanotte\b|"
                         r"\b(?:stanotte|questa\s+notte)\s+(?:insieme|con\s+te|qui\s+con)\b|\bthanks?\s+(?:you\s+)?for\b"
                         r"[^.!?]{0,60}?\btonight\b")
TONIGHT_TO_COME = re.compile(r"(?i)\b(?:spero|speriamo|auguro|augurarti|che\s+tu|possa|possiamo|vorrei|dorm\w*|sogn\w*|"
                             r"prima\s+che|quando|più\s+tardi|domani|ti\s+aspetto|hope|wish|will|later)\b|"
                             r"\b\w+(?:rò|rai|rà|remo|rete|ranno)\b")


def _tonight_now(plain: str, hour: int) -> str:
    """"night" when the sentence lives tonight now before the night (TONIGHT_NOW), else ""."""
    if hour in TONIGHT_HOURS and TONIGHT_NOW.search(plain) and not TONIGHT_TO_COME.search(plain):
        return "night"
    return ""


def off_hour(sentence: str, now: datetime | None = None) -> str:
    """The part of the day ("evening", "night", "morning", "afternoon") the sentence says it is now when it is not,
    else "" (quotes left out)."""
    plain = SHOWN.sub(" ", str(sentence or ""))
    moment = now or datetime.now()
    hour = moment.hour
    for part, hours, pattern in SAYS_NOW:
        if hour not in hours and pattern.search(plain):
            return part
    from engine.assistant.style.day_part_gone import this_gone

    return _now_said(plain, hour) or this_gone(plain, hour) or _tonight_now(plain, hour) \
        or _day_part_said(plain, moment)


# ---- a remembered moment told with its day -----------------------------------------------------------------------------
# "il suono che mi ha svegliata ieri" at 22:15 for a sound of 05:59 that morning (their talk of 19 November): a note
# saying "16 h ago" leaves the day to the model, which takes a long time for yesterday. day_label names it.
def day_part(hour: int) -> str:
    return "night" if hour < 5 or hour >= 23 else "morning" if hour < 12 else "afternoon" if hour < 18 else "evening"


def fine_part(hour: int) -> str:
    """The part of the day of `hour` early or late in it ("early morning" at 8, "late morning" at 11)."""
    part = day_part(hour)
    if part == "night":
        return "night"
    first = {"morning": 5, "afternoon": 12, "evening": 18}[part]
    length = {"morning": 7, "afternoon": 6, "evening": 5}[part]
    return f"{'early' if hour - first < length / 2 else 'late'} {part}"


def day_label(at: float, now: float) -> str:
    """When `at` was, said from `now`: "this morning at 05:59", "last night at 02:10", "yesterday evening at 21:10",
    "on Tuesday, 3 days ago, at 08:00"."""
    then, today = datetime.fromtimestamp(at), datetime.fromtimestamp(now)
    days, clock, part = (today.date() - then.date()).days, f"{then:%H:%M}", day_part(then.hour)
    if days <= 0:
        return f"last night at {clock}" if then.hour < 5 else f"this {part} at {clock}" if part != "night" \
            else f"tonight at {clock}"
    if days == 1:
        return f"yesterday {'night' if part == 'night' else part} at {clock}"
    from engine.core.awareness.calendar_names import weekday_name

    return f"on {weekday_name(then)}, {days} days ago, at {clock}"      # the weekday in the turn's language


# ---- the season -------------------------------------------------------------------------------------------------------
# "Buongiorno a te, buona estate." on 18 November (their talk, 07:43): a season wished or said to be now is the
# calendar's. Meteorological seasons by month (the Italian use; the owner's northern hemisphere): winter December-
# February, spring March-May, summer June-August, autumn September-November; the next season may be wished in the last
# SEASON_AHEAD days before it begins ("buona estate" on 25 May).
SEASON_OF_MONTH = {12: "winter", 1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring", 6: "summer",
                   7: "summer", 8: "summer", 9: "autumn", 10: "autumn", 11: "autumn"}
SEASON_AHEAD = 14
SEASON_WORDS = {"inverno": "winter", "primavera": "spring", "estate": "summer", "autunno": "autumn",
                "winter": "winter", "spring": "spring", "summer": "summer", "autumn": "autumn", "fall": "autumn"}
SEASON_WISH = {"winter": "buon inverno", "spring": "buona primavera", "summer": "buona estate", "autumn": "buon autunno"}
SEASON_WISH_EN = {"winter": "happy winter", "spring": "happy spring", "summer": "happy summer", "autumn": "happy autumn"}
WISHED_SEASON = re.compile(r"(?<![\w\"“«])(buon[a']?\s*(?:inverno|primavera|estate|autunno)|"
                           r"happy\s+(?:winter|spring|summer|autumn|fall))\b", re.IGNORECASE)
# a season said to be now: "è (già) estate", "siamo in (piena) estate", "in questa calda estate", "it's summer"
IMAGINED = re.compile(r"(?i)\b(?:\w+(?:rebbe|rebbero|rei|remmo)|immagin\w*|sogn\w*|se\s+fosse|come\s+se|imagine\w*|"
                      r"would|if\s+it\s+were)\b")              # "sarebbe un orto in piena estate": a wish, no now
SEASON_NOW = re.compile(r"(?i)\b(?:(?:è|e'|siamo)\s+(?:già\s+|ancora\s+|finalmente\s+)?(?:in\s+)?(?:piena\s+)?|"
                        r"it['’]s\s+(?:already\s+|still\s+)?)"
                        r"(?P<season>inverno|primavera|estate|autunno|winter|spring|summer|autumn)\b")


def season_of(day: date) -> str:
    return SEASON_OF_MONTH[day.month]


def _seasons_allowed(day: date) -> set:
    return {season_of(day), season_of(day + timedelta(days=SEASON_AHEAD))}


def seasons(text: str, now: datetime | None = None) -> str:
    """The text with each season wished out of season made this season's ("buona estate" in November -> "buon
    autunno"); quotes and code left alone."""
    if not text or not WISHED_SEASON.search(text):
        return text
    day = (now or datetime.now()).date()
    allowed = _seasons_allowed(day)

    def right(match: re.Match) -> str:
        said = match.group(1)
        season = SEASON_WORDS[re.split(r"[\s']+", said.lower())[-1]]
        if season in allowed:
            return said
        wish = (SEASON_WISH_EN if said.lower().startswith("happy") else SEASON_WISH)[season_of(day)]
        return _cased(wish, said)

    return _outside_quotes(text, lambda part: WISHED_SEASON.sub(right, part))


def off_season(sentence: str, now: datetime | None = None) -> str:
    """The season the sentence says it is now when it is not (SEASON_NOW), else ""; never of another year or a plan
    (NOT_NOW, PLANNED) nor in quotes."""
    plain = SHOWN.sub(" ", str(sentence or ""))
    day = (now or datetime.now()).date()
    for found in SEASON_NOW.finditer(plain):
        season = SEASON_WORDS[found.group("season").lower()]
        around = plain[max(0, found.start() - 30):found.end() + 30]
        if season != season_of(day) and not NOT_NOW.search(around) and not PLANNED.search(around) \
                and not IMAGINED.search(plain):
            return season
    return ""


def fix(text: str, now: datetime | None = None) -> str:
    """Wishes, seasons and weekdays of the hour and the day (off_hour and off_season are the talk checks' own)."""
    return weekdays(dates(seasons(wishes(text, now), now), now), now)


__all__ = ["dates", "fix", "off_hour", "off_season", "season_of", "seasons", "weekdays", "wish_of", "wishes"]
