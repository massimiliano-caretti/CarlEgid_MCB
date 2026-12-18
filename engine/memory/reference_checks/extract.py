"""
The checkable references a memory names (SG-8): files and folders, functions and classes given with their file or
module, settings keys, programs and addresses. Pure: text in, references out; the shapes are the data of patterns.py.

    references(text, sections)   the references of a text, each with its span (where a stale mark goes), in order.
                                 `sections` are the top-level settings sections: a dotted name starting with one of
                                 them is a settings key, any other may be a module path. Overlaps are resolved in the
                                 order address > function > file > setting / module > program.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from engine.memory.reference_checks import patterns as p

URL, FILE, SYMBOL, SETTING, PROGRAM = "url", "file", "symbol", "setting", "program"
MAX_REFERENCES = 24                       # per memory: a long note is checked for its first references only


@dataclass(frozen=True)
class Reference:
    kind: str                 # url | file | symbol | setting | program
    ref: str                  # as written (a path, "file.py:name", "a.b.c", a key, a program, an address)
    start: int                # its span in the text; a stale mark goes after `end` (after the closing backtick)
    end: int
    path: str = ""            # file: the path; symbol: its file ("" = `module` holds it)
    name: str = ""            # symbol: the function / class; setting: the key; program: its name
    module: str = ""          # symbol given as a dotted module path ("engine.memory.turn_recall")
    value: str | None = None  # setting: the value the memory states (None = none stated)
    strong: bool = False      # setting: the value follows "=" or ":" or is quoted (a string is compared only then)
    named: bool = False       # setting: backticked or near a settings word (a key the schema lacks is stale only then)
    quoted: bool = False      # written between backticks
    tail: str = ""            # file: the words after an unquoted absolute path ("PYTHON CODE": a name with spaces)


# --------------------------------------------------------------------------- #
# Spans: backticks and the parts already taken by a reference
# --------------------------------------------------------------------------- #

class _Taken:
    def __init__(self) -> None:
        self.spans: list[tuple[int, int]] = []

    def free(self, start: int, end: int) -> bool:
        return all(end <= first or start >= last for first, last in self.spans)

    def take(self, start: int, end: int) -> None:
        self.spans.append((start, end))


def _quoted_end(text: str, start: int, end: int) -> tuple[bool, int]:
    """(between backticks, the end after the closing one)."""
    if start > 0 and text[start - 1] == "`":
        close = text.find("`", end)
        if close != -1 and "\n" not in text[end:close]:
            return True, close + 1
    return False, end


def _trimmed(text: str, start: int, end: int, trailing: str) -> int:
    while end > start and text[end - 1] in trailing:
        end -= 1
    return end


# --------------------------------------------------------------------------- #
# The detectors, in priority order
# --------------------------------------------------------------------------- #

def _urls(text: str, taken: _Taken, found: list[Reference]) -> None:
    for match in p.URL.finditer(text):
        end = _trimmed(text, match.start(), match.end(), p.URL_TRAILING)
        if text[match.start():end].count(")") > text[match.start():end].count("("):    # "(see http://x/a)"
            end = text.rindex(")", match.start(), end)
        quoted, mark_end = _quoted_end(text, match.start(), end)
        found.append(Reference(URL, text[match.start():end], match.start(), mark_end, quoted=quoted))
        taken.take(match.start(), end)
    for match in p.EMAIL.finditer(text):
        taken.take(match.start(), match.end())


def _symbols(text: str, taken: _Taken, found: list[Reference]) -> None:
    for pattern in (p.SYMBOL_IN_FILE, p.SYMBOL_NEAR_FILE):
        for match in pattern.finditer(text):
            if not taken.free(match.start(), match.end()):
                continue
            name = next(match.group(g) for g in ("name", "n1", "n2", "n3") if g in match.re.groupindex and match.group(g))
            path = match.group("path")
            if name.lower() in p.IN_WORDS or name.lower() in p.SYMBOL_WORDS:
                continue
            quoted, end = _quoted_end(text, match.start(), match.end())
            found.append(Reference(SYMBOL, f"{path}:{name}", match.start(), end, path=path, name=name, quoted=quoted))
            taken.take(match.start(), match.end())


def _is_path(raw: str, quoted: bool) -> bool:
    """A relative candidate is a path when it has a file extension, starts with ./ or ../, or is backticked."""
    segments = [segment for segment in raw.split("/") if segment not in ("", ".", "..")]
    if len(segments) < 2 or any(p.DIGITS.match(segment) for segment in segments):
        return False                                        # "1/2", "24/7", "2026/12/18"
    return quoted or raw.startswith(("./", "../")) or bool(p.FILE_EXTENSION.search(segments[-1]))


def _paths(text: str, taken: _Taken, found: list[Reference]) -> None:
    for match in p.BACKTICKS.finditer(text):               # `~/My Docs/a file.txt`: the whole span, spaces included
        inner = match.group(1)
        if inner.startswith(p.WHOLE_PATH_STARTS) and " -" not in inner and taken.free(match.start(), match.end()):
            found.append(Reference(FILE, inner.rstrip("/") or inner, match.start(1), match.end(), path=inner,
                                   quoted=True))
            taken.take(match.start(), match.end())
    shapes = [(p.ABSOLUTE_PATH, False), (p.HOME_PATH, False), (p.RELATIVE_PATH, True)]
    if os.name == "nt":
        shapes.insert(0, (p.WINDOWS_PATH, False))
    for pattern, relative in shapes:
        for match in pattern.finditer(text):
            start, end = match.start(), _trimmed(text, match.start(), match.end(), p.PATH_TRAILING)
            raw = text[start:end]
            if not raw.strip("/~.") or not taken.free(start, end):
                continue
            quoted, mark_end = _quoted_end(text, start, end)
            if relative and not _is_path(raw, quoted):
                continue
            tail = "" if quoted or relative or not text[end:end + 1].isspace() else text[end:end + p.TAIL_CHARS]
            found.append(Reference(FILE, raw, start, mark_end, path=raw, quoted=quoted, tail=tail))
            taken.take(start, end)


def _setting_value(text: str, end: int) -> tuple[str | None, bool]:
    match = p.SETTING_VALUE.match(text, end)
    if not match:
        return None, False
    quoted = next((match.group(g) for g in ("q1", "q2", "q3") if match.group(g) is not None), None)
    value = quoted if quoted is not None else match.group("bare").rstrip(".,;:!?")
    return value, quoted is not None or match.group("link") in p.STRONG_LINKS


def _sentence_around(text: str, start: int, end: int, reach: int = 60) -> str:
    """The words around a span, within its sentence (at most `reach` characters on each side)."""
    before = text[max(0, start - reach):start]
    cuts = list(p.SENTENCE_END.finditer(before))
    if cuts:
        before = before[cuts[-1].end():]
    after = text[end:end + reach]
    cut = p.SENTENCE_END.search(after)
    return before + text[start:end] + (after[:cut.start()] if cut else after)


def _dotted(text: str, sections: frozenset[str], taken: _Taken, found: list[Reference]) -> None:
    for match in p.DOTTED.finditer(text):
        start, end = match.start(), match.end()
        key = match.group("key")
        if not taken.free(start, end):
            continue
        quoted, mark_end = _quoted_end(text, start, end)
        first, last = key.split(".", 1)[0], key.rsplit(".", 1)[1]
        if first in sections:
            if last.lower() in p.NOT_SETTING_ENDINGS:
                continue
            window = _sentence_around(text, start, mark_end)
            value, strong = _setting_value(text, mark_end if quoted else end)
            found.append(Reference(SETTING, key, start, mark_end, name=key, value=value, strong=strong, quoted=quoted,
                                   named=quoted or bool(p.SETTING_WORDS.search(window))))
        elif (quoted or match.group("call")) and key.count(".") >= 1 and last.lower() not in p.NOT_SETTING_ENDINGS:
            module, name = key.rsplit(".", 1)
            found.append(Reference(SYMBOL, key, start, mark_end, name=name, module=module, quoted=quoted))
        else:
            continue
        taken.take(start, end)


def _programs(text: str, taken: _Taken, found: list[Reference]) -> None:
    for match in p.BACKTICKS.finditer(text):
        inner = match.group(1).strip()
        if not taken.free(match.start(), match.end()) or not inner:
            continue
        tokens = inner.split()
        window = text[max(0, match.start() - p.PROGRAM_WINDOW):match.end() + p.PROGRAM_WINDOW]
        flagged = len(tokens) > 1 and tokens[1].startswith("-")              # `ffmpeg -i in.mp4`
        before = text[max(0, match.start() - p.PROGRAM_WINDOW):match.start()]
        if p.SYMBOL_BEFORE.search(before):                                    # "the function `recall`"
            continue
        said = p.PROGRAM_WORDS.search(window.replace(match.group(0), " ")) or p.PROGRAM_VERB_BEFORE.search(before)
        if (flagged or said) and _program_name(tokens[0]):
            name_start = match.start() + 1 + match.group(1).index(tokens[0])
            found.append(Reference(PROGRAM, tokens[0], name_start, match.end(), name=tokens[0], quoted=True))
            taken.take(match.start(), match.end())
    for pattern in p.PROGRAM_PHRASES:
        for match in pattern.finditer(text):
            name = match.group("name").rstrip(".,;:")
            start = match.start("name")
            if _program_name(name) and taken.free(start, start + len(name)):
                quoted, end = _quoted_end(text, start, start + len(name))
                found.append(Reference(PROGRAM, name, start, end, name=name, quoted=quoted))
                taken.take(start, start + len(name))


def _program_name(name: str) -> bool:
    return bool(p.PROGRAM_NAME.match(name)) and name.lower() not in p.NOT_PROGRAMS and not name.isdigit()


# --------------------------------------------------------------------------- #
# The extractor
# --------------------------------------------------------------------------- #

_ANY = re.compile(r"[/`~]|https?:|[A-Za-z_]\.[A-Za-z_]|\b(?:program|command|comando|programma|commande|programa|"
                  r"Programm|Befehl)", re.IGNORECASE)


def references(text: str, sections: frozenset[str] = frozenset()) -> tuple[Reference, ...]:
    """The checkable references of `text`, in the order they are written (at most MAX_REFERENCES)."""
    if not text or not _ANY.search(text):
        return ()
    taken, found = _Taken(), []
    _urls(text, taken, found)
    _symbols(text, taken, found)
    _paths(text, taken, found)
    _dotted(text, sections, taken, found)
    _programs(text, taken, found)
    found.sort(key=lambda reference: reference.start)
    unique, seen = [], set()
    for reference in found:
        if (reference.kind, reference.ref, reference.value) not in seen:
            seen.add((reference.kind, reference.ref, reference.value))
            unique.append(reference)
    return tuple(unique[:MAX_REFERENCES])


__all__ = ["FILE", "MAX_REFERENCES", "PROGRAM", "Reference", "SETTING", "SYMBOL", "URL", "references"]
