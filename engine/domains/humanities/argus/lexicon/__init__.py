"""
The lexicons of the deterministic layer (en.py, it.py) compiled into matchers, and the length-preserving fold the
matchers read (lower case, accents and typographic quotes folded, ONE output character per input character, so a
match on the folded text has the same offsets in the original).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import cache
from types import ModuleType

from engine.domains.humanities.argus.lexicon import en, it

LANGUAGES: dict[str, ModuleType] = {"en": en, "it": it}
QUOTE_MARKS = {"’": "'", "‘": "'", "“": '"', "”": '"', "«": '"', "»": '"',
               "′": "'", "´": "'", "`": "'"}


def fold(text: str) -> str:
    """Lower case without accents, quotes made plain; len(fold(t)) == len(t) always."""
    out = []
    for char in text:
        if char in QUOTE_MARKS:
            out.append(QUOTE_MARKS[char])
            continue
        base = unicodedata.normalize("NFD", char)[0] if char.isalpha() else char
        low = base.lower()
        out.append(low if len(low) == 1 else base)
    return "".join(out)


def _pattern(item: str) -> str:
    if item.startswith("re:"):
        return item[3:]
    words = [re.escape(fold(word)) for word in item.split()]
    return r"\s+".join(words)


def compile_items(items) -> re.Pattern | None:
    """One alternation of whole-word phrases / regexes, longest first; None when empty."""
    parts = sorted((_pattern(item) for item in items if item), key=len, reverse=True)
    if not parts:
        return None
    return re.compile(r"(?<![\w])(?:" + "|".join(parts) + r")(?![\w])")


@dataclass(frozen=True)
class Matchers:
    language: str
    markers: dict[str, re.Pattern]
    emotive: re.Pattern
    emotive_valence: dict[str, int]
    euphemisms: re.Pattern
    dysphemisms: re.Pattern
    module: ModuleType


@cache
def matchers(language: str) -> Matchers:
    module = LANGUAGES.get(language, en)
    markers = {name: pattern for name, items in module.MARKERS.items()
               if (pattern := compile_items(items)) is not None}
    valence = {fold(word): value for word, value in module.EMOTIVE.items()}
    return Matchers(language if language in LANGUAGES else "en", markers, compile_items(module.EMOTIVE),
                    valence, compile_items(module.EUPHEMISMS), compile_items(module.DYSPHEMISMS), module)


def detect_language(text: str) -> str:
    """"it" or "en" by stopword hits (the two first-class languages); "en" when undecided."""
    words = re.findall(r"[a-z]+", fold(text[:20_000]))
    if not words:
        return "en"
    scores = {code: sum(1 for word in words if word in set(module.STOPWORDS)) for code, module in LANGUAGES.items()}
    return "it" if scores["it"] > scores["en"] else "en"


__all__ = ["LANGUAGES", "Matchers", "compile_items", "detect_language", "fold", "matchers"]
