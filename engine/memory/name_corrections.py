"""
A confirmed correction of a name wins over its older spellings when memories are shown to the model.

Audit 2026-10-31: user-travel-plan-oct-31-updated-project still says "Gïulia" while the confirmed user-sister-<name>
says "si chiama Giulia (non Gïulia)". Only the text given to the model changes, never the stored memory, and only for
a confirmed memory writing "Right (non Wrong)" of two capitalised, nearly equal words: "Claudia (non Marta)" corrects
nothing, and a different ending or first letter is another name.
"""

from __future__ import annotations

import difflib
import re
import unicodedata

_CORRECTED = re.compile(r"([^\W\d_]{3,})(?:\s*\(|,\s*)(?:non|not|nicht|pas|no)\s+([^\W\d_]{3,})")
MIN_LIKENESS = 0.85           # a transposed pair of letters 0.86; Maria/Marta 0.8 are two people


def _folded(word: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", word.lower()) if not unicodedata.combining(c))


def _same_name(right: str, wrong: str) -> bool:
    a, b = _folded(right), _folded(wrong)
    if a == b:
        return right != wrong
    return a[0] == b[0] and a[-1] == b[-1] and difflib.SequenceMatcher(None, a, b).ratio() >= MIN_LIKENESS


def corrections_in(memories: list[dict]) -> dict[str, str]:
    """{wrong spelling: right one} from the confirmed memories."""
    found: dict[str, str] = {}
    for memory in memories:
        if memory.get("confirmed", 1):
            for right, wrong in _CORRECTED.findall(str(memory.get("content") or "")):
                if right[0].isupper() and wrong[0].isupper() and _same_name(right, wrong):
                    found[wrong] = right
    return found


def corrected(text: str, names: dict[str, str]) -> str:
    """The text with the right spellings; a text that states the correction itself stays as written."""
    if not names or not text or corrections_in([{"content": text}]):
        return text
    for wrong, right in names.items():
        text = re.sub(rf"(?<!\w){re.escape(wrong)}(?!\w)", right, text)
    return text


def with_corrected_names(memories: list[dict], names: dict[str, str]) -> list[dict]:
    """Copies of the memories with the right spellings (the search's dicts are left alone)."""
    if not names:
        return memories
    return [{**memory, "content": corrected(str(memory.get("content") or ""), names),
             "description": corrected(str(memory.get("description") or ""), names)} for memory in memories]


__all__ = ["corrected", "corrections_in", "with_corrected_names"]
