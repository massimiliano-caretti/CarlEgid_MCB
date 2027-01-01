"""
The cue lists of the other languages (words.py), compiled once, in the notation of the self-claim cue lists
(self_claim_words.py), so a native reader checks one notation everywhere:

  phrases separated by "|"; words separated by spaces (any run of white space matches); a final "*" = a word prefix;
  matched without case on the normalized text (lower case, typographic apostrophes as ASCII); on word boundaries for
  the alphabetic languages, as plain substrings for Chinese and Japanese.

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


def _alternative(phrase: str, bounded: bool) -> str:
    stem, spelled = phrase.endswith("*"), phrase.rstrip("*")
    body = r"\s+".join(re.escape(word) for word in spelled.split())
    start = r"(?<!\w)" if bounded and spelled[0].isalnum() else ""
    end = r"\w*" if stem else (r"(?!\w)" if bounded and spelled[-1].isalnum() else "")
    return start + body + end


@lru_cache(maxsize=64)
def compiled(source: str, language: str) -> re.Pattern:
    """One alternation of a list, longest phrases first (the lists are short: a trie buys nothing here)."""
    phrases = split(source)
    if not phrases:
        return NEVER
    bounded = language not in CJK
    return re.compile("|".join(_alternative(phrase, bounded) for phrase in sorted(phrases, key=len, reverse=True)))


def hit(source: str | None, text: str, language: str) -> bool:
    return bool(source) and compiled(source, language).search(normalized(text)) is not None


__all__ = ["CJK", "NEVER", "compiled", "hit", "split"]
