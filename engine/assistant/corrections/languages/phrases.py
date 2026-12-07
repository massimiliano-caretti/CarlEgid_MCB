"""
The cue lists of the corrections' other languages (TODO_LIST R28.5), compiled once, in the notation of the
self-claim cue lists (self_claim_words.py), so a native reader checks one notation everywhere:

  phrases separated by "|"; words separated by spaces (any run of white space matches); a final "*" = a word prefix
  ("enrhumé*"); "{name}" = the other speaker's name (a phrase with it is skipped when no name is known); matched without
  case on the normalized text (lower case, typographic apostrophes as ASCII, the same length, so offsets hold); on
  word boundaries for the alphabetic languages, as plain substrings for Chinese and Japanese.

A cue list may also be a compiled pattern, matched on the text as written (German's formal "Sie", told by its capital
letter), or a tuple of lists and patterns (any of them). EXCEPT lists cancel a match they overlap ("mourir de rire").
Pure text, no model.
"""

from __future__ import annotations

import re
from functools import lru_cache

from engine.assistant.language.self_claim_words import normalized

SEPARATOR = "|"
CJK = frozenset({"zh", "ja"})                    # written without spaces between words: substrings, no boundaries
NEVER = re.compile(r"(?!x)x")


def split(source: str) -> tuple[str, ...]:
    """The phrases of a list, normalized and deduplicated, in their order."""
    found: list[str] = []
    for phrase in str(source or "").split(SEPARATOR):
        phrase = " ".join(normalized(phrase).split())
        if phrase.rstrip("*") and phrase not in found:
            found.append(phrase)
    return tuple(found)


def _word(word: str, name: str) -> str:
    return re.escape(name).join(re.escape(part) for part in word.split("{name}"))


def _alternative(phrase: str, bounded: bool, name: str) -> str:
    stem, spelled = phrase.endswith("*"), phrase.rstrip("*").replace("{name}", name)
    body = r"\s+".join(_word(word, name) for word in phrase.rstrip("*").split())
    start = r"(?<!\w)" if bounded and spelled[0].isalnum() else ""
    end = r"\w*" if stem else (r"(?!\w)" if bounded and spelled[-1].isalnum() else "")
    return start + body + end


@lru_cache(maxsize=512)
def compiled(source: str, language: str, name: str = "") -> re.Pattern:
    """One alternation of a list, longest phrases first (the lists are short: a trie buys nothing here)."""
    name = normalized(name).strip()
    phrases = [phrase for phrase in split(source) if name or "{name}" not in phrase]
    if not phrases:
        return NEVER
    bounded = language not in CJK
    return re.compile("|".join(_alternative(phrase, bounded, name) for phrase in sorted(phrases, key=len,
                                                                                        reverse=True)))


def _sources(source) -> tuple:
    if source is None:
        return ()
    return tuple(source) if isinstance(source, tuple) else (source,)


def find(source, text: str, language: str, name: str = "") -> list[re.Match]:
    """Every match of a list (or of a pattern, on the text as written), in the text's own offsets."""
    plain, out = normalized(text), []
    for one in _sources(source):
        if isinstance(one, re.Pattern):
            out += list(one.finditer(text or ""))
        elif one:
            out += list(compiled(one, language, name).finditer(plain))
    return sorted(out, key=lambda match: match.start())


def kept(source, text: str, language: str, name: str = "", exceptions=None) -> list[re.Match]:
    """The matches of a list that no exception overlaps."""
    found = find(source, text, language, name)
    if not found or not exceptions:
        return found
    spans = [(match.start(), match.end()) for match in find(exceptions, text, language, name)]
    return [match for match in found if not any(start < match.end() and match.start() < end for start, end in spans)]


def hit(source, text: str, language: str, name: str = "", exceptions=None) -> bool:
    return bool(kept(source, text, language, name, exceptions))


__all__ = ["CJK", "NEVER", "compiled", "find", "hit", "kept", "split"]
