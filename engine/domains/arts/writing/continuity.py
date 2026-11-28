"""
Continuity check of a manuscript across its chapters: names, ages, looks, dates, places and the timeline.

EXTRACTION (rules, no model; Italian and English):
  names     sequences of capitalised words ("Anna", "Marco Rossi", "Villa Ada") that do not start a sentence or a line
            of dialogue; a sentence-initial word counts only when the same word also appears inside a sentence
            elsewhere or the text never writes it in lower case ("Katharine smiled."); honorifics (Mr, Dr, Signor...) are dropped from the front, months / weekdays / capitalised
            common words are not names. Kind: "place" when most of its mentions follow a place preposition (in, at,
            near, towards, nel, nella, verso...), "person" when it is the subject of a speech verb (said, asked,
            disse, chiese...) or listed among the project's characters, else "name".
  ages      "<n> years old", "aged <n>", "<n>-year-old" / "ha | aveva | compie | di <n> anni" in a sentence that names
            exactly ONE person; births "born in <year>" / "nato | nata nel <year>".
  looks     eye and hair colours ("blue eyes", "her hair was red", "occhi verdi", "capelli biondi") in a sentence that
            names exactly one person.
  dates     full dates ("3 March 2025", "March 3, 2025", "3 marzo 2025", "03/03/2025" day first, ISO 2025-03-03) and
            years after "in / nel / del / dal / since / summer of..." (1000-2199); a weekday written just before a
            full date is kept to check it.

CHECKS (each issue: kind, severity "error" = certainly inconsistent / "check" = look at it, chapters, message):
  name_variant      two names that differ by one letter (two for names of 7+ letters), or only by accents: the rarer
                    one is probably a typo ("Katherine" 40 times, "Katharine" once)
  age               a person's ages that cannot all be true: with the years of the story known, the birth years they
                    imply (year - age, or one less) do not overlap; without years, different ages are listed to check
                    that time passes between those chapters
  look              a person with different eye / hair colours in different places
  date_invalid      a date that does not exist (31 April, 29 February of a common year)
  weekday           a weekday that does not match the date ("Monday 3 March 2025" was a Monday? computed)
  timeline_back     a chapter whose earliest date is before the latest date of the chapter before it (a flashback,
                    or a mistake)
The timeline (the dates per chapter, in reading order) and the entity list (count and chapters of each name) come
with the report, so the writer can see what was found and what was not.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date

from engine.domains.arts.writing.manuscripts import Chapter
from engine.domains.arts.writing.text import STOPWORDS_EN, STOPWORDS_IT, sentences, words

UPPER = "A-ZÀ-ÖØ-Þ"
LOWER = "a-zß-öø-ÿ"
NAME_SEQUENCE = re.compile(rf"(?<![\w'’])[{UPPER}][{LOWER}]+(?:[ \t]+[{UPPER}][{LOWER}]+)*")
OPENING = re.compile(r"^[\s\"'“”«»‘’—–\-(\[*_]*$")
HONORIFICS = {"mr", "mrs", "ms", "miss", "dr", "prof", "sir", "signor", "signora", "signorina", "dottor", "dottoressa",
              "dott", "professor", "professore", "professoressa", "zio", "zia", "uncle", "aunt", "capitano", "captain",
              "commissario", "ispettore", "inspector", "detective", "padre", "father", "suor", "sister", "don"}
MONTHS_EN = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
             "november", "december"]
MONTHS_IT = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre",
             "novembre", "dicembre"]
WEEKDAYS_EN = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WEEKDAYS_IT = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
NOT_NAMES = set(MONTHS_EN + MONTHS_IT + WEEKDAYS_EN + WEEKDAYS_IT) | {
    "lunedi", "martedi", "mercoledi", "giovedi", "venerdi", "chapter", "capitolo", "part", "parte", "prologue",
    "prologo", "epilogue", "epilogo", "god", "dio", "ok", "okay", "yes", "no", "sì", "si", "oh", "ah", "eh", "hey",
    "the", "a", "an", "il", "lo", "la", "i", "gli", "le", "un", "una", "uno", "but", "and", "then", "when", "ma", "e",
    "poi", "quando", "he", "she", "they", "we", "you", "it", "lui", "lei", "loro", "noi", "voi", "io", "tu", "this",
    "that", "questo", "questa", "quello", "quella", "what", "why", "how", "where", "who", "che", "perché", "come",
    "dove", "chi", "cosa", "mister", "natale", "christmas", "easter", "pasqua"}
PLACE_PREPOSITIONS = re.compile(
    r"(?:\b(?:in|at|near|towards|toward|nel|nella|nello|nei|nelle|verso|vicino a|presso|fino a|into|outside|"
    r"dentro|fuori)\s+)$", re.IGNORECASE)
SPEECH = re.compile(
    r"^[\s,]*(?:said|asked|replied|answered|whispered|shouted|says|asks|disse|chiese|rispose|sussurrò|gridò|dice|"
    r"chiede|esclamò)\b", re.IGNORECASE)
SPEECH_BEFORE = re.compile(
    r"\b(?:said|asked|replied|answered|whispered|shouted|disse|chiese|rispose|sussurrò|gridò|esclamò)\s+$",
    re.IGNORECASE)
AGE = re.compile(r"\b(\d{1,3})(?:[- ]years?[- ]old\b|[- ]year[- ]old\b)|\baged\s+(\d{1,3})\b|"
                 r"\b(?:ha|aveva|avrà|compie|compiva|compì|di)\s+(\d{1,3})\s+anni\b", re.IGNORECASE)
BORN = re.compile(r"\b(?:born\s+in|nat[oa]\s+nel)\s+(\d{4})\b", re.IGNORECASE)
COLOURS_EN = {"blue": "blue", "green": "green", "brown": "brown", "grey": "grey", "gray": "grey", "hazel": "hazel",
              "black": "black", "blond": "blond", "blonde": "blond", "red": "red", "auburn": "auburn", "white": "white",
              "dark": "dark", "fair": "fair", "amber": "amber"}
COLOURS_IT = {"azzurri": "blue", "azzurro": "blue", "blu": "blue", "celesti": "blue", "verdi": "green",
              "castani": "brown", "marroni": "brown", "nocciola": "hazel", "grigi": "grey", "neri": "black",
              "biondi": "blond", "rossi": "red", "bianchi": "white", "scuri": "dark", "chiari": "fair",
              "ramati": "auburn", "ambra": "amber"}
EN_COLOUR = "|".join(COLOURS_EN)
IT_COLOUR = "|".join(COLOURS_IT)
LOOKS = (
    ("eyes", re.compile(rf"\b({EN_COLOUR})(?:[- ]\w+)?\s+eyes\b|\beyes\s+(?:were|was|are|is)\s+({EN_COLOUR})\b", re.I)),
    ("hair", re.compile(rf"\b({EN_COLOUR})(?:[- ]\w+)?\s+hair\b|\bhair\s+(?:was|were|is)\s+({EN_COLOUR})\b", re.I)),
    ("eyes", re.compile(rf"\bocchi\s+({IT_COLOUR})\b", re.I)),
    ("hair", re.compile(rf"\bcapelli\s+({IT_COLOUR})\b", re.I)),
)
MONTH_NAMES = "|".join(MONTHS_EN + MONTHS_IT)
WEEKDAY_NAMES = "|".join(WEEKDAYS_EN + WEEKDAYS_IT + ["lunedi", "martedi", "mercoledi", "giovedi", "venerdi"])
DATE_DMY = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th|°|º)?\s+(?:of\s+)?({MONTH_NAMES})\s*,?\s+(\d{{4}})\b", re.I)
DATE_MDY = re.compile(rf"\b({MONTH_NAMES})\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s+(\d{{4}})\b", re.I)
DATE_NUMERIC = re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b")
DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
YEAR = re.compile(r"\b(?:in|nel|del|dal|since|until|fino al|summer of|winter of|estate del|inverno del|anno)\s+"
                  r"((?:1[0-9]|20|21)\d{2})\b", re.IGNORECASE)
WEEKDAY_BEFORE = re.compile(rf"\b({WEEKDAY_NAMES})\b[\s,]*(?:the\s+)?$", re.IGNORECASE)


@dataclass
class Mention:
    name: str
    chapter: int
    initial: bool
    place_context: bool
    speech: bool


@dataclass
class Issue:
    kind: str
    severity: str
    message: str
    chapters: list[int] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"kind": self.kind, "severity": self.severity, "message": self.message,
                "chapters": [index + 1 for index in self.chapters]}


@dataclass
class DateMention:
    chapter: int
    text: str
    day: date | None              # None for a year alone
    year: int


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn").lower()


def _strip_honorific(name: str) -> str:
    parts = name.split()
    while len(parts) > 1 and parts[0].lower().rstrip(".") in HONORIFICS:
        parts = parts[1:]
    return " ".join(parts)


def _mentions(chapters: list[Chapter]) -> tuple[list[Mention], list[list[tuple[str, list[str]]]]]:
    """Every capitalised sequence with its context; and per chapter, the sentences with the raw names they hold."""
    mentions: list[Mention] = []
    per_sentence: list[list[tuple[str, list[str]]]] = []
    for index, chapter in enumerate(chapters):
        chapter_sentences = []
        for sentence in sentences(chapter.text):
            found = []
            for match in NAME_SEQUENCE.finditer(sentence):
                raw = match.group(0)
                before = sentence[:match.start()]
                initial = bool(OPENING.match(before)) or bool(re.search(r"[.!?…:]\s*[\"“«—–]?\s*$", before))
                name = _strip_honorific(raw)
                words_in = name.split()
                if words_in and words_in[0].lower() in NOT_NAMES:            # "Ma Marco disse" -> "Marco"
                    while words_in and words_in[0].lower() in NOT_NAMES:
                        words_in = words_in[1:]
                    initial = False
                if not words_in:
                    continue
                name = " ".join(words_in)
                if name.lower() in NOT_NAMES:
                    continue
                after = sentence[match.end():]
                speech = bool(SPEECH.match(after)) or bool(SPEECH_BEFORE.search(before))
                mentions.append(Mention(name, index, initial, bool(PLACE_PREPOSITIONS.search(before)), speech))
                found.append(name)
            chapter_sentences.append((sentence, found))
        per_sentence.append(chapter_sentences)
    return mentions, per_sentence


def extract_entities(chapters: list[Chapter], characters: list[str] | None = None) -> dict[str, dict]:
    """name -> {kind, count, chapters} (0-based chapter indexes)."""
    mentions, _ = _mentions(chapters)
    inside = {m.name for m in mentions if not m.initial}
    inside |= {word for m in mentions if not m.initial for word in m.name.split()}
    # a sentence-initial word that the text never writes in lower case is a name too ("Katharine smiled.")
    lower_words = {word for chapter in chapters for word in words(chapter.text) if word.islower()}
    inside |= {m.name for m in mentions if m.initial and m.name.split()[0].lower() not in lower_words
               and m.name.split()[0].lower() not in STOPWORDS_IT | STOPWORDS_EN}
    known = {name.strip() for name in characters or [] if name.strip()}
    entities: dict[str, dict] = {}
    grouped: dict[str, list[Mention]] = defaultdict(list)
    for mention in mentions:
        if mention.initial and mention.name not in inside and mention.name not in known:
            continue
        grouped[mention.name].append(mention)
    for name, items in grouped.items():
        places = sum(m.place_context for m in items)
        speech = sum(m.speech for m in items)
        if name in known or any(name in k.split() or name == k for k in known) or speech:
            kind = "person"
        elif places * 2 >= len(items):
            kind = "place"
        else:
            kind = "name"
        entities[name] = {"kind": kind, "count": len(items), "chapters": sorted({m.chapter for m in items})}
    return entities


def _distance(a: str, b: str, limit: int) -> int:
    """Levenshtein distance, stopped early above limit."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        if min(current) > limit:
            return limit + 1
        previous = current
    return previous[-1]


def name_variants(entities: dict[str, dict]) -> list[Issue]:
    issues = []
    names = sorted(entities)
    for i, first in enumerate(names):
        for second in names[i + 1:]:
            if len(first) < 4 or len(second) < 4 or len(first.split()) != len(second.split()):
                continue
            a, b = _fold(first), _fold(second)
            limit = 2 if min(len(a), len(b)) >= 7 else 1
            same_accentless = a == b
            if not same_accentless and (a[0] != b[0] or _distance(a, b, limit) > limit):
                continue
            common, rare = (first, second) if entities[first]["count"] >= entities[second]["count"] else (second, first)
            if not same_accentless and entities[rare]["count"] * 3 > entities[common]["count"] and \
                    entities[rare]["count"] > 2:
                severity = "check"            # both frequent: maybe two different people (Marco / Marta)
            else:
                severity = "error" if entities[rare]["count"] <= 2 else "check"
            chapters = sorted(set(entities[rare]["chapters"]) | set(entities[common]["chapters"]))
            issues.append(Issue("name_variant", severity,
                                f'"{rare}" ({entities[rare]["count"]}x, chapters '
                                f'{_chapters(entities[rare]["chapters"])}) looks like a variant of "{common}" '
                                f'({entities[common]["count"]}x): same character spelled two ways?', chapters))
    return issues


def _chapters(indexes) -> str:
    return ", ".join(str(index + 1) for index in indexes)


def _valid_date(year: int, month: int, day: int, text: str, chapter: int, issues: list[Issue]) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        issues.append(Issue("date_invalid", "error", f'"{text}" (chapter {chapter + 1}) is not a real date', [chapter]))
        return None


def _month(name: str) -> int:
    lowered = name.lower()
    return (MONTHS_EN.index(lowered) if lowered in MONTHS_EN else MONTHS_IT.index(lowered)) + 1


def _weekday_index(name: str) -> int:
    lowered = _fold(name)
    english = [_fold(day) for day in WEEKDAYS_EN]
    italian = [_fold(day) for day in WEEKDAYS_IT]
    return english.index(lowered) if lowered in english else italian.index(lowered)


def extract_dates(chapters: list[Chapter], issues: list[Issue], day_first: bool = True) -> list[DateMention]:
    found: list[DateMention] = []
    for index, chapter in enumerate(chapters):
        text = chapter.text
        spans = []
        for pattern, order in ((DATE_DMY, "dmy"), (DATE_MDY, "mdy"), (DATE_ISO, "ymd"), (DATE_NUMERIC, "num")):
            for match in pattern.finditer(text):
                if any(start < match.end() and match.start() < end for start, end in spans):
                    continue
                spans.append((match.start(), match.end()))
                groups = match.groups()
                if order == "dmy":
                    day, month, year = int(groups[0]), _month(groups[1]), int(groups[2])
                elif order == "mdy":
                    month, day, year = _month(groups[0]), int(groups[1]), int(groups[2])
                elif order == "ymd":
                    year, month, day = (int(g) for g in groups)
                else:
                    first, second, year = (int(g) for g in groups)
                    day, month = (first, second) if day_first else (second, first)
                value = _valid_date(year, month, day, match.group(0), index, issues)
                found.append(DateMention(index, match.group(0), value, year))
                weekday = WEEKDAY_BEFORE.search(text[max(0, match.start() - 30):match.start()])
                if value is not None and weekday:
                    written = _weekday_index(weekday.group(1))
                    if written != value.weekday():
                        actual = WEEKDAYS_EN[value.weekday()].capitalize()
                        issues.append(Issue("weekday", "error",
                                            f'"{weekday.group(1)} {match.group(0)}" (chapter {index + 1}): that date '
                                            f"was a {actual}", [index]))
        for match in YEAR.finditer(text):
            if any(start <= match.start(1) < end for start, end in spans):
                continue
            found.append(DateMention(index, match.group(0), None, int(match.group(1))))
    return found


def _sort_key(mention: DateMention) -> tuple:
    return (mention.day.isoformat() if mention.day else f"{mention.year:04d}",)


def timeline_issues(dates: list[DateMention], chapter_count: int) -> list[Issue]:
    """Chapters whose earliest full date precedes the latest full date of the previous dated chapter."""
    issues = []
    previous_latest: date | None = None
    previous_chapter = -1
    for index in range(chapter_count):
        days = [m.day for m in dates if m.chapter == index and m.day is not None]
        if not days:
            continue
        if previous_latest is not None and min(days) < previous_latest:
            issues.append(Issue("timeline_back", "check",
                                f"chapter {index + 1} starts its dates on {min(days).isoformat()}, before "
                                f"{previous_latest.isoformat()} reached in chapter {previous_chapter + 1}: a flashback "
                                "(fine if intended and signalled) or a date mistake", [previous_chapter, index]))
        previous_latest, previous_chapter = max(days), index
    return issues


def _single_person(names: list[str], persons: set[str], aliases: dict[str, str]) -> str:
    people = {aliases.get(name, name) for name in names if aliases.get(name, name) in persons}
    return next(iter(people)) if len(people) == 1 else ""


def _aliases(entities: dict[str, dict]) -> dict[str, str]:
    """A first name alone -> the full name it starts, when only one full name starts with it."""
    full = [name for name, data in entities.items() if len(name.split()) > 1 and data["kind"] == "person"]
    aliases = {}
    for name in entities:
        if len(name.split()) == 1:
            owners = [f for f in full if f.split()[0] == name or f.split()[-1] == name]
            if len(owners) == 1:
                aliases[name] = owners[0]
    return aliases


def check(chapters: list[Chapter], characters: list[str] | None = None, day_first: bool = True) -> dict:
    """The continuity report: issues, timeline and entities."""
    entities = extract_entities(chapters, characters)
    issues = name_variants(entities)
    dates = extract_dates(chapters, issues, day_first)
    issues += timeline_issues(dates, len(chapters))
    aliases = _aliases(entities)
    persons = {name for name, data in entities.items() if data["kind"] in ("person", "name")}
    persons = {aliases.get(name, name) for name in persons}
    _mentions_list, per_sentence = _mentions(chapters)
    # the year of the story at each chapter: the latest year written so far (None until one is written)
    story_year: list[int | None] = []
    current = None
    for index in range(len(chapters)):
        years = [m.year for m in dates if m.chapter == index]
        if years:
            current = max(years)
        story_year.append(current)
    ages: dict[str, list[tuple[int, int]]] = defaultdict(list)
    births: dict[str, list[tuple[int, int]]] = defaultdict(list)
    looks: dict[tuple[str, str], list[tuple[str, int]]] = defaultdict(list)
    for index, chapter_sentences in enumerate(per_sentence):
        for sentence, names in chapter_sentences:
            person = _single_person(names, persons, aliases)
            if not person:
                continue
            for match in AGE.finditer(sentence):
                value = int(next(group for group in match.groups() if group))
                if 0 < value < 130:
                    ages[person].append((value, index))
            for match in BORN.finditer(sentence):
                births[person].append((int(match.group(1)), index))
            for feature, pattern in LOOKS:
                for match in pattern.finditer(sentence):
                    word = next(group for group in match.groups() if group).lower()
                    colour = COLOURS_EN.get(word) or COLOURS_IT.get(word) or word
                    looks[(person, feature)].append((colour, index))
    for person in sorted(set(ages) | set(births)):
        ranges = []                                      # (low, high, evidence)
        for year, index in births.get(person, []):
            ranges.append((year, year, f"born in {year} (chapter {index + 1})"))
        for value, index in ages.get(person, []):
            year = story_year[index]
            if year is not None:
                ranges.append((year - value - 1, year - value, f"{value} years old in {year} (chapter {index + 1})"))
        if ranges and max(low for low, _h, _e in ranges) > min(high for _l, high, _e in ranges):
            chapters_involved = sorted({index for _v, index in ages.get(person, [])} |
                                       {index for _y, index in births.get(person, [])})
            issues.append(Issue("age", "error", f"{person}: " + "; ".join(e for _l, _h, e in ranges) +
                                " — these cannot all be true", chapters_involved))
        elif len({value for value, _index in ages.get(person, [])}) > 1 and \
                any(story_year[index] is None for _value, index in ages.get(person, [])):
            where = "; ".join(f"{value} (chapter {index + 1})" for value, index in ages[person])
            issues.append(Issue("age", "check", f"{person} has different ages: {where} — check that enough time "
                                "passes between these chapters", sorted({i for _v, i in ages[person]})))
    for (person, feature), values in sorted(looks.items()):
        colours = Counter(colour for colour, _index in values)
        if len(colours) > 1:
            where = "; ".join(f"{colour} (chapter {index + 1})" for colour, index in values)
            issues.append(Issue("look", "check" if {"dark", "fair"} & set(colours) else "error",
                                f"{person}'s {feature}: {where}", sorted({index for _c, index in values})))
    timeline = [{"chapter": m.chapter + 1, "title": chapters[m.chapter].title, "text": m.text,
                 "date": m.day.isoformat() if m.day else str(m.year)} for m in dates]
    order = {"error": 0, "check": 1}
    issues.sort(key=lambda issue: (order[issue.severity], issue.kind, issue.chapters))
    return {"chapters": [{"number": i + 1, "title": c.title} for i, c in enumerate(chapters)],
            "issues": [issue.to_dict() for issue in issues],
            "timeline": timeline,
            "entities": {kind: sorted(([name, data["count"], [i + 1 for i in data["chapters"]]]
                                       for name, data in entities.items() if data["kind"] == kind),
                                      key=lambda item: -item[1])
                         for kind in ("person", "place", "name")},
            "ages": {person: [[value, index + 1] for value, index in values] for person, values in ages.items()},
            "looks": {f"{person} / {feature}": [[colour, index + 1] for colour, index in values]
                      for (person, feature), values in looks.items()}}
