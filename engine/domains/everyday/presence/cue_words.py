"""
The cue lists of the person's words in EVERY language of the interface (TODO_PERSONALITY R15.4, "multilingual cues"):
the one reader that turns a marked English list of phrases plus its translations in every catalog into a matching
pattern. Presence owns the reading of the user's words (tone.py here; the self's rules in
engine/assistant/personality -- corrections.py, others_words.py, play_words.py -- read their lists through this
module too). Pure: no I/O beyond reading the language catalogs once; no model.

A CUE LIST is ONE English string of phrases separated by "|", marked with mark() (scripts/i18n/extract_i18n.py collects it
into interface/i18n/keys.json); each catalog (interface/i18n/<code>.json, one per language of interface/js/i18n/index.js) translates it into
that language's own phrases, also separated by "|". The list read is the UNION of the English phrases and of every
catalog's: a message may be written in any language, whatever the interface's. A catalog without the key adds
nothing (the English phrases still hold).

PHRASE SYNTAX (the same for every language)
    words separated by spaces      any run of white space matches between them
    a final "*"                    a word prefix ("sogn*": sogno, sognato...)
    a word in parentheses "(so)"   an optional word, never the last one ("i'm (so) sad": "i'm sad", "i'm so sad")
    an apostrophe                  matches ' and ’ (write "i'm" and "im" apart when both are meant)
The match is case-insensitive; an alphabetic end of a phrase is matched on a word boundary, a Chinese / Japanese one
as a plain substring (no spaces between words there; Korean Hangul as well, its particles join the word).

WHAT IS OURS: the lists are a lower bound of each cue (a missed phrase only means nothing happens) and every list is
checked against everyday sentences that are NOT the cue, per language (tests/unit/domains/everyday/presence).
"""

from __future__ import annotations

import re
from functools import lru_cache

from engine.core.i18n import _catalog, catalog_codes

SEPARATOR = "|"
NEVER = r"(?!x)x"


def codes() -> tuple[str, ...]:
    """The catalog languages (English is the source and needs none)."""
    return catalog_codes()


def _normal(phrase: str) -> str:
    return " ".join(str(phrase or "").replace("’", "'").replace("‘", "'").lower().split())


def _split(text: str) -> list[str]:
    return [phrase for phrase in (_normal(item) for item in str(text or "").split(SEPARATOR)) if phrase]


@lru_cache(maxsize=256)
def by_language(key: str) -> dict[str, tuple[str, ...]]:
    """The phrases of a cue list per language: {"en": the source's, <code>: that catalog's} (empty ones left out)."""
    found = {"en": tuple(_split(key))}
    for code in codes():
        phrases_of = tuple(_split(_catalog(code).get(key, "")))
        if phrases_of:
            found[code] = phrases_of
    return found


@lru_cache(maxsize=256)
def phrases(key: str) -> tuple[str, ...]:
    """Every phrase of a cue list (English first, then the catalogs in order), without duplicates."""
    found: list[str] = []
    for items in by_language(key).values():
        found += [phrase for phrase in items if phrase not in found]
    return tuple(found)


def _alphabetic(char: str) -> bool:
    return char.isalnum() and not ("⺀" <= char <= "鿿" or "぀" <= char <= "ヿ" or "가" <= char <= "힯"
                                   or "豈" <= char <= "﫿")


def _word(word: str) -> str:
    return re.escape(word).replace("'", "['’]")


def alternative(phrase: str) -> str:
    """The regular expression of one phrase (see PHRASE SYNTAX)."""
    prefix = phrase.endswith("*")
    words = phrase.rstrip("*").split()
    if not words:
        return NEVER
    body = ""
    for index, word in enumerate(words):
        last = index == len(words) - 1          # the last word is never optional (it would end the phrase on a gap)
        optional = not last and len(word) > 2 and word.startswith("(") and word.endswith(")")
        text = _word(word[1:-1] if optional else word)
        body += f"(?:{text}\\s+)?" if optional else text if last else text + r"\s+"
    plain = phrase.rstrip("*").replace("(", "").replace(")", "")
    start = r"(?<!\w)" if _alphabetic(plain[0]) else ""
    end = r"\w*" if prefix else (r"(?!\w)" if _alphabetic(plain[-1]) else "")
    return start + body + end


@lru_cache(maxsize=256)
def source(key: str) -> str:
    """One group "(?:...)" of every phrase of a cue list, the longest first (never matches when the list is empty)."""
    found = sorted(set(phrases(key)), key=len, reverse=True)
    return "(?:" + ("|".join(alternative(phrase) for phrase in found) if found else NEVER) + ")"


@lru_cache(maxsize=256)
def pattern(key: str, start: bool = False) -> re.Pattern:
    """The compiled cue list (case-insensitive); `start`: only at the start of the text (after white space)."""
    return re.compile((r"^\s*" if start else "") + source(key), re.IGNORECASE)


def search(key: str, text: str, start: bool = False) -> bool:
    """The text holds a phrase of the cue list (`start`: at its start)."""
    return bool(pattern(key, start).search(str(text or "")))


def found(key: str, text: str) -> list[str]:
    """The phrases of the cue list found in the text, as written there, in order."""
    return [match.group(0) for match in pattern(key).finditer(str(text or ""))]


__all__ = ["codes", "by_language", "phrases", "alternative", "source", "pattern", "search", "found"]
