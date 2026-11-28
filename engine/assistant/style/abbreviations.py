"""
Abbreviations a sentence never ends at (a talk of 24 November 2026, 16:46: a century "a. C." was split at its "a."
by the talks' sentence patterns, a check cut the first piece and the line went out with a sentence starting
"C. », ..."). Every sentence pattern of the talks and of the speech checks reads the text masked: the dots of an
abbreviation become ONE DOT LEADER (U+2024: one character, so every span holds on the original text), the pattern
runs on that, and its matches are read back on the text itself (`safe`).

  NAMES      a title before a name ("sig.", "dott.", "S.", "Mr.", "Dr.", "St.", "Mme.", "Sra.", "Hr.") and a Latin or
             inline one ("cfr.", "e.g.", "p.es.", "z.B.", "т.е."): never an end while a word follows on its line
  NUMBERS    a reference before a number ("pag. 3", "n. 5", "vol. 2", "art. 7", "ca. 1300", "No. 5", "Nr. 4")
  TRAILING   one that may close a sentence ("a.C.", "d. C.", "ecc.", "etc.", "B.C.", "a.m.", "usw.", "v. Chr.",
             "av. J.-C.", "т.д.", "н. э."): its inner dots never end one, its last only before a capital or the end
  and every listed one before a lower-case word or a figure, and any dot run followed (past closing quotes or
  brackets) by a comma, semicolon or colon: never an end ("«... a. C. », devo ...")

  mask(text)            the text, same length, with those dots made U+2024
  safe(pattern)         the sentence pattern reading the masked text: finditer / findall / split / search / match
                        give the original text's pieces
  last_end(text, limit) the index of the last sentence end (". ", "! ", "? ") within `limit`, -1 when none

Pure text, no model; Italian, English, French, Spanish, German, Portuguese and Russian (Japanese and Chinese end a
sentence with their own marks, which no abbreviation uses).
"""

from __future__ import annotations

import functools
import re
import sys

LEADER = "․"

NAMES = (
    # Italian
    "sig", "sigg", "sig.ra", "sig.na", "dott", "dott.ssa", "prof", "prof.ssa", "ing", "avv", "arch", "geom", "mons",
    "gent", "gent.mo", "gent.ma", "egr", "spett", "ill.mo", "S", "SS", "cfr", "p.es", "c.a",
    # English
    "Mr", "Mrs", "Ms", "Mx", "Dr", "Prof", "St", "Mt", "Ft", "Rev", "Hon", "Capt", "Lt", "Sgt", "cf", "vs", "e.g",
    "i.e",
    # French, Spanish, Portuguese
    "M", "MM", "Mme", "Mmes", "Mlle", "Mlles", "Mgr", "Ste", "p.ex", "Sr", "Sres", "Sra", "Sras", "Srta", "Dra",
    "Dña", "Ud", "Uds", "Vd", "Vds", "p.ej", "Exmo", "Exma", "V.Exa",
    # German
    "Hr", "Hrn", "Fr", "z.B", "d.h", "u.a", "vgl", "bzw", "evtl", "ggf", "inkl", "sog", "s.o", "s.u",
    # Russian
    "т.е", "т.к", "см", "проф", "акад", "ул", "им",
)
NUMBERS = ("pag", "pagg", "p", "pp", "n", "nr", "num", "vol", "art", "fig", "tab", "cap", "sez", "ca", "No", "Nos",
           "ch", "núm", "pág", "Nr", "Bd", "Abs", "стр", "рис", "ок")
TRAILING = ("a.C", "d.C", "a.c", "d.c", "ecc", "etc", "ss", "sec", "B.C", "A.D", "B.C.E", "a.m", "p.m", "Jr", "Inc", "Ltd", "Co",
            "av. J.-C", "apr. J.-C", "env", "aprox", "approx", "usw", "v. Chr", "n. Chr", "u.Ä", "т.д", "т.п", "н. э",
            "до н. э", "гг", "г")


def _entry(word: str) -> str:
    """One abbreviation as a pattern: its inner dots may take a space ("a. C."), a lower-case head a capital too."""
    parts = [part.strip() for part in word.split(".")]
    head = parts[0]
    if head[:1].islower():
        head_pattern = f"[{re.escape(head[0])}{re.escape(head[0].upper())}]{re.escape(head[1:])}"
    else:
        head_pattern = re.escape(head)
    return r"\.\s?".join([head_pattern] + [re.escape(part) for part in parts[1:]])


def _group(words: tuple) -> str:
    return "|".join(_entry(word) for word in sorted(set(words), key=len, reverse=True))


# the abbreviation, its own last dot included; never inside a word nor right after a dot ("x.p." is no "p."); a word
# with no dot within its first letters is passed over at once (the alternatives are tried only before a dot)
ABBREVIATION = re.compile(rf"(?<![\w.])(?=[^\W\d_]{{1,8}}\.|до\s)(?:(?P<trailing>{_group(TRAILING)})|(?P<numbers>{_group(NUMBERS)})|"
                          rf"(?P<names>{_group(NAMES)}))\.")
WORD_AFTER = re.compile(r"[ \t]*[\"'«“(]*[^\W_]")
DIGIT_AFTER = re.compile(r"[ \t]*\d")
LOWER_AFTER = re.compile(r"[ \t]*[\"'«“(]*[a-zà-ÿа-я]")
PUNCT_AFTER = re.compile(r"[ \t]*[»”\"’')\]]*[ \t]*[,;:]")
DOTS_BEFORE_PUNCT = re.compile(r"[.…]+(?=[ \t]*[»”\"’')\]]*[ \t]*[,;:])")


def _masked(match: re.Match) -> str:
    """The abbreviation with its inner dots masked, and its last one when no sentence can end there."""
    text, body, end = match.string, match.group(0), match.end()
    inner = body[:-1].replace(".", LEADER)
    last = bool(match.group("names") and WORD_AFTER.match(text, end) or LOWER_AFTER.match(text, end)
                or DIGIT_AFTER.match(text, end) or PUNCT_AFTER.match(text, end))
    return inner + (LEADER if last else ".")


@functools.lru_cache(maxsize=1024)
def mask(text: str) -> str:
    """The text, same length, with the dots no sentence ends at made U+2024 (see the docstring)."""
    if not text or ("." not in text and "…" not in text):
        return text or ""
    masked = ABBREVIATION.sub(_masked, text)
    return DOTS_BEFORE_PUNCT.sub(lambda found: LEADER * len(found.group(0)), masked)


class _Read:
    """A match of the masked text read on the original one (same spans)."""

    __slots__ = ("_match", "string")

    def __init__(self, match: re.Match, text: str):
        self._match, self.string = match, text

    def group(self, *names):
        if len(names) > 1:
            return tuple(self.group(name) for name in names)
        start, end = self._match.span(*names)
        return None if start < 0 else self.string[start:end]

    def __getitem__(self, name):
        return self.group(name)

    def groups(self, default=None):
        return tuple(default if value is None else value
                     for value in (self.group(index) for index in range(1, self._match.re.groups + 1)))

    def groupdict(self, default=None):
        return {name: default if self.group(name) is None else self.group(name) for name in self._match.re.groupindex}

    def start(self, *names) -> int:
        return self._match.start(*names)

    def end(self, *names) -> int:
        return self._match.end(*names)

    def span(self, *names) -> tuple[int, int]:
        return self._match.span(*names)

    @property
    def re(self):
        return self._match.re

    @property
    def lastindex(self):
        return self._match.lastindex

    def __bool__(self) -> bool:
        return True


class SafePattern:
    """A sentence pattern that never ends a sentence at an abbreviation (`safe`)."""

    def __init__(self, compiled: re.Pattern):
        self.compiled = compiled
        self.pattern, self.flags, self.groups = compiled.pattern, compiled.flags, compiled.groups

    def finditer(self, text: str, pos: int = 0, endpos: int = sys.maxsize):
        text = text or ""
        return (_Read(match, text) for match in self.compiled.finditer(mask(text), pos, endpos))

    def findall(self, text: str, pos: int = 0, endpos: int = sys.maxsize) -> list:
        found = []
        for match in self.finditer(text, pos, endpos):
            found.append(match.group(0) if not self.groups else match.group(1) if self.groups == 1
                         else match.groups(""))
        return found

    def split(self, text: str, maxsplit: int = 0) -> list:
        text, out, last = text or "", [], 0
        for count, match in enumerate(self.compiled.finditer(mask(text)), 1):
            out.append(text[last:match.start()])
            out += [None if match.start(index) < 0 else text[match.start(index):match.end(index)]
                    for index in range(1, self.groups + 1)]
            last = match.end()
            if maxsplit and count >= maxsplit:
                break
        out.append(text[last:])
        return out

    def search(self, text: str, pos: int = 0, endpos: int = sys.maxsize):
        found = self.compiled.search(mask(text or ""), pos, endpos)
        return _Read(found, text or "") if found else None

    def match(self, text: str, pos: int = 0, endpos: int = sys.maxsize):
        found = self.compiled.match(mask(text or ""), pos, endpos)
        return _Read(found, text or "") if found else None


def safe(pattern: re.Pattern | str, flags: int = 0) -> SafePattern:
    """`pattern` (compiled or not) as a SafePattern."""
    return SafePattern(re.compile(pattern, flags) if isinstance(pattern, str) else pattern)


def last_end(text: str, limit: int) -> int:
    """The index of the last sentence end (". ", "! ", "? ") within `limit` chars, -1 when none."""
    cut = mask(text or "")[:limit]
    return max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))


__all__ = ["LEADER", "NAMES", "NUMBERS", "SafePattern", "TRAILING", "last_end", "mask", "safe"]
