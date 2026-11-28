"""
The summary checked against what it summarises (no model, no reasoning about meaning).

A summary is written by a small model and then taken for true at every turn. Live 2026-10-31 it listed four files that
never existed (packing_list.pdf for packing_checklist.md), and a stored path had a character of the chat's id dropped.
So, after a summary is written, every CHECKABLE token of it must appear in its source (the messages summarised and the
previous summary, or the disk for an absolute path). Checkable: file names and paths, dates, numbers with a unit,
capitalised names inside a sentence. A path whose file name is right and whose folders are not is cut to the name; any
other token that fails takes its clause with it, and a line left with nothing goes.

It checks tokens, not meaning: "Parigi rinviato" passes when Parigi is in the chat, whatever was said of it.
A check against confirmed memories was measured and not built (2026-10-31): over the 10 stored summaries (117 lines)
11 lines name something of the 12 confirmed memories, one also has a date, none disagrees and no line says postponed,
cancelled or the like, so no rule's precision can be measured; "rinviato" against "1 marzo - 30 maggio" needs meaning.
The same function cleans the summaries already stored when they are read (ShortTermMemory.get_summary): it depends only
on the text, the messages it covers and the disk, and a summary with nothing wrong comes back byte-identical.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Iterable

EXTENSIONS = (
    "pdf docx doc odt rtf xlsx xls ods csv tsv pptx ppt odp md txt log json jsonl yaml yml toml ini cfg xml html"
    " htm css js ts jsx tsx py ipynb sh bat ps1 jl cpp hpp java rs tex bib png jpg jpeg gif webp bmp tif tiff svg"
    " mp3 wav flac ogg m4a mp4 mov avi mkv webm mid midi zip tar gz tgz 7z rar sqlite sqlite3 db npy npz pkl pt onnx"
    " gguf stl gcode ics kml gpx fit epub"
).split()
_EXT = "|".join(sorted(EXTENSIONS, key=len, reverse=True))
_SEGMENT = r"[^\s`'\"()<>,;:*/]"
QUOTED_PATH = re.compile(rf"`((?:~|/)[^`\n]*\.(?:{_EXT}))`", re.IGNORECASE)
PATH = re.compile(rf"(?<![\w/.])(?:~|/)?(?:{_SEGMENT}+/)+{_SEGMENT}*\.(?:{_EXT})\b", re.IGNORECASE)
FILE_NAME = re.compile(rf"(?<![\w/.\-])[\w\-][\w.\-]*\.(?:{_EXT})\b(?![\-/])", re.IGNORECASE)

MONTHS: dict[str, int] = {}
SHORT_MONTHS: dict[str, int] = {}
for _number, _names in enumerate(("gennaio january", "febbraio february", "marzo march", "aprile april", "maggio may",
                                  "giugno june", "luglio july", "agosto august", "settembre september",
                                  "ottobre october", "novembre november", "dicembre december"), start=1):
    MONTHS.update(dict.fromkeys(_names.split(), _number))
    SHORT_MONTHS.update({name[:3]: _number for name in _names.split()})
_MONTH = "|".join(MONTHS)
ISO_DATE = re.compile(r"(?<!\d)\d{4}-(\d{2})-(\d{2})(?!\d)")
# Day above 12 only: 3/4 may be a fraction, 31/10 cannot
SLASH_DATE = re.compile(r"(?<![\d/.,])(1[3-9]|2\d|3[01])/(0?[1-9]|1[0-2])(?:/\d{2,4})?(?![\d/])")
DAY_MONTH = re.compile(rf"(?<![\w.,])(\d{{1,2}})(?:°|st|nd|rd|th)?\s(?:di\s)?({_MONTH})\b")
DAY_SHORT_MONTH = re.compile(rf"(?<![\w.,])(\d{{1,2}})-({'|'.join(SHORT_MONTHS)})\b")
MONTH_DAY = re.compile(rf"\b({_MONTH})\s(\d{{1,2}})(?:st|nd|rd|th)?(?![\w.,:°])")

UNITS = {"hour": "ore ora h hr hrs hour hours", "minute": "minuti minuto min mins minute minutes",
         "second": "secondi secondo sec secs second seconds", "day": "giorni giorno day days",
         "week": "settimane settimana week weeks", "month": "mesi mese month months", "year": "anni anno year years",
         "km": "km chilometri chilometro", "kg": "kg chili chilo", "euro": "€ euro eur",
         "pound": "£ sterline gbp pounds",
         "dollar": "$ dollari usd dollars", "percent": "% percento", "celsius": "°c gradi degrees celsius", "gb": "gb",
         "mb": "mb", "kb": "kb", "tb": "tb", "bpm": "bpm", "hz": "hz", "khz": "khz", "mhz": "mhz", "ghz": "ghz",
         "watt": "w watt", "kw": "kw"}
UNIT_FAMILY = {word: family for family, words in UNITS.items() for word in words.split()}
_UNIT = "|".join(sorted((re.escape(word) for word in UNIT_FAMILY), key=len, reverse=True))
_NUMBER = r"\d+(?:[.,]\d+)?"
NUMBER_UNIT = re.compile(rf"(?<![\w.,/:\-])(?:({_NUMBER})\s?-\s?)?({_NUMBER})\s?({_UNIT})(?![\w°])")
CURRENCY_FIRST = re.compile(rf"([£€$])\s?({_NUMBER})(?!\w)")
SPELLED = {"un": 1, "uno": 1, "una": 1, "one": 1, "due": 2, "two": 2, "tre": 3, "three": 3, "quattro": 4, "four": 4,
           "cinque": 5, "five": 5, "sei": 6, "six": 6, "sette": 7, "seven": 7, "otto": 8, "eight": 8, "nove": 9,
           "nine": 9, "dieci": 10, "ten": 10, "dodici": 12, "twelve": 12, "venti": 20, "twenty": 20}
SPELLED_UNIT = re.compile(rf"\b({'|'.join(SPELLED)})\s({_UNIT})\b")

# Spoken of a life (8 ore, 3 mesi) or money: only with the same unit. A measure can sit in a table whose header has the
# unit, so the number alone is enough for it
STRICT_UNITS = frozenset({"hour", "minute", "second", "day", "week", "month", "year", "euro", "pound", "dollar"})
NUMBER = re.compile(rf"(?<![\w.])({_NUMBER})(?![\w])")

# A capitalised word right after a lowercase word: a name, not the start of a sentence
NAME = re.compile(r"(?<=[a-zà-ÿ] )[A-ZÀ-Ý][a-zà-ÿ]{2,}(?![\w'’])")

LABEL = re.compile(r"\s*(?:[-*•]\s+)?(?:\*\*[^*\n]+\*\*\s*:?\s*|[^:\n*]{1,40}:\s+)?")
CLAUSE_END = re.compile(r"(;\s+|,\s+|(?<=[\w)])\.\s+)")
PARENTHESES = re.compile(r"\s*\([^()\n]*\)")
ACCENTS = re.compile("[\u0300-\u036f]")
HYPHENS = str.maketrans({"‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", " ": " ", " ": " "})


def fold(text: str) -> str:
    """The form tokens are compared in: lowercase, no accents, one kind of hyphen and of space."""
    return ACCENTS.sub("", unicodedata.normalize("NFKD", str(text or "").translate(HYPHENS).casefold()))


def _dates(folded: str) -> set[tuple[int, int]]:
    found = {(int(m[1]), int(m[2])) for m in ISO_DATE.finditer(folded)}
    found |= {(int(m[2]), int(m[1])) for m in SLASH_DATE.finditer(folded)}
    found |= {(MONTHS[m[2]], int(m[1])) for m in DAY_MONTH.finditer(folded)}
    found |= {(SHORT_MONTHS[m[2]], int(m[1])) for m in DAY_SHORT_MONTH.finditer(folded)}
    found |= {(MONTHS[m[1]], int(m[2])) for m in MONTH_DAY.finditer(folded)}
    return {(month, day) for month, day in found if 1 <= month <= 12 and 1 <= day <= 31}


def _value(number: str | int) -> str:
    return f"{float(str(number).replace(',', '.')):g}"


def _rounded(number: str) -> set[str]:
    """The number and the integers a summary may round it to (12.60 may be told as 12 or 13)."""
    value = float(number.replace(",", "."))
    return {f"{value:g}", f"{int(value)}", f"{round(value)}"}


def _quantities(folded: str) -> set[tuple[str, str]]:
    found = set()
    for match in NUMBER_UNIT.finditer(folded):
        family = UNIT_FAMILY[match[3]]
        found.add((_value(match[2]), family))
        if match[1]:
            found.add((_value(match[1]), family))
    found |= {(_value(m[2]), UNIT_FAMILY[m[1]]) for m in CURRENCY_FIRST.finditer(folded)}
    return found


@dataclass(frozen=True)
class Source:
    """What a summary may say: the folded text of its sources, their dates, quantities and bare numbers."""
    text: str
    dates: frozenset[tuple[int, int]]
    quantities: frozenset[tuple[str, str]]
    numbers: frozenset[str]

    def holds(self, value: str, family: str) -> bool:
        return (value, family) in self.quantities or (family not in STRICT_UNITS and value in self.numbers)


def source_of(texts: Iterable[str], days: Iterable[str] = ()) -> Source:
    """The check's source from its texts. days: ISO dates of the messages (they and the days around them are known)."""
    folded = fold("\n".join(texts))
    dates = _dates(folded)
    for day in {str(value)[:10] for value in days}:
        try:
            when = date.fromisoformat(day)
        except ValueError:
            continue
        dates |= {((when + timedelta(n)).month, (when + timedelta(n)).day) for n in (-1, 0, 1)}
    quantities = _quantities(folded)
    quantities |= {(_value(SPELLED[m[1]]), UNIT_FAMILY[m[2]]) for m in SPELLED_UNIT.finditer(folded)}
    numbers = {rounded for number in set(NUMBER.findall(folded)) for rounded in _rounded(number)}
    rounded_pairs = {(whole, family) for value, family in quantities for whole in _rounded(value)}
    return Source(folded, frozenset(dates), frozenset(quantities | rounded_pairs), frozenset(numbers))


def _on_disk(path: str) -> bool:
    try:
        return Path(path).expanduser().exists()
    except (OSError, ValueError):
        return False


def _known_path(path: str, source: Source, exists: Callable[[str], bool]) -> bool:
    return fold(path) in source.text or (path[0] in "/~" and exists(path))


def _fixed_paths(line: str, source: Source, exists: Callable[[str], bool]) -> str:
    """The line with every path that is neither in the source nor on disk cut to its name, when the name is known."""

    def fix(match: re.Match) -> str:
        path = match[1] if match.lastindex else match[0]
        name = path.rsplit("/", 1)[-1]
        if not _known_path(path, source, exists) and fold(name) in source.text:
            return match[0].replace(path, name)
        return match[0]

    return PATH.sub(fix, QUOTED_PATH.sub(fix, line))


def failed_tokens(text: str, source: Source, exists: Callable[[str], bool] = lambda path: False) -> list[str]:
    """The tokens of a piece of a line that its source does not hold (paths with a known name are fixed before this)."""
    folded = fold(text)
    paths = [m[1] for m in QUOTED_PATH.finditer(text)] + [m[0] for m in PATH.finditer(text)]
    bad = [path for path in paths if not _known_path(path, source, exists)]
    bad += [m[0] for m in FILE_NAME.finditer(text) if fold(m[0]) not in source.text]
    bad += [f"{month:02d}-{day:02d}" for month, day in sorted(_dates(folded) - source.dates)]
    bad += [f"{value} {family}" for value, family in sorted(_quantities(folded)) if not source.holds(value, family)]
    bad += [m[0] for m in NAME.finditer(text) if fold(m[0]) not in source.text]
    return bad


def _checked_line(line: str, source: Source, exists: Callable[[str], bool]) -> str:
    """The line without what fails; "" when nothing of it is left. A label ("- **Open Problems**:") is not checked."""
    text = _fixed_paths(line, source, exists)
    label = LABEL.match(text)[0]
    body = text[len(label):]
    if not failed_tokens(body, source, exists):
        return text
    trimmed = PARENTHESES.sub(lambda m: "" if failed_tokens(m[0], source, exists) else m[0], body)
    pieces = CLAUSE_END.split(trimmed)
    kept = ""
    for clause, end in zip(pieces[::2], pieces[1::2] + [""]):
        if clause.strip() and not failed_tokens(clause, source, exists):
            kept += clause + end
    kept = kept.rstrip(" ,;.")
    if not kept:
        return ""
    return label + kept + ("." if body.rstrip().endswith(".") else "")


LIST_ITEM = re.compile(r"\s*[-*•]\s")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _orphans(lines: list[str], kept: list[str]) -> set[int]:
    """Headings ("- **Files**:") whose items were all removed: the indented lines or, for a plain heading, the list."""
    orphans = set()
    for index, line in enumerate(lines):
        if not kept[index] or not line.rstrip().rstrip("*").endswith(":"):
            continue
        items = []
        for following in range(index + 1, len(lines)):
            other = lines[following]
            deeper = _indent(other) > _indent(line)
            if not other.strip() or not (deeper or (LIST_ITEM.match(other) and not LIST_ITEM.match(line))):
                break
            items.append(following)
        if items and not any(kept[item] for item in items):
            orphans.add(index)
    return orphans


def checked_summary(summary: str, source: Source, exists: Callable[[str], bool] = _on_disk) -> str:
    """The summary with what its source does not hold removed: unchanged, byte by byte, when nothing fails."""
    if not source.text.strip():
        return str(summary or "")                # the messages are gone: nothing to check against
    lines = str(summary or "").split("\n")
    kept = [_checked_line(line, source, exists) if line.strip() else line for line in lines]
    orphans = _orphans(lines, kept)
    result = [text for index, (line, text) in enumerate(zip(lines, kept))
              if index not in orphans and (text or not line.strip())]
    return "\n".join(result).strip() if result != lines else str(summary or "")
