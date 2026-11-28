"""
The VERBATIM gate (pass 3a, docs/ARGUS.md section 3): a quote a model wrote is located in the source text by code.

  locate(quote, text, near=0) -> Quote | None
      exact       the quote occurs as written: its offsets (the occurrence nearest `near`, e.g. the chunk start)
      normalised  it occurs once whitespace runs, typographic quotes / apostrophes / dashes and case are folded:
                  offsets mapped back to the ORIGINAL text through a position map (the caller downgrades it)
      None        anything else (paraphrase, translation, an invented sentence): the claim is not evidence
  An ellipsis inside a quote ("a ... b") is accepted when each part is found in order within 300 characters; the
  span then covers both parts.
"""

from __future__ import annotations

import re

from engine.domains.humanities.argus.findings import EXACT, NORMALISED, Quote

MIN_CHARS = 3
DASHES = {"–": "-", "—": "-", "−": "-"}
QUOTE_CHARS = {"’": "'", "‘": "'", "“": '"', "”": '"', "«": '"', "»": '"', "`": "'"}
ELLIPSIS = re.compile(r"\s*(?:\.\.\.|…|\[\.\.\.\]|\(\.\.\.\))\s*")


def _normal_map(text: str) -> tuple[str, list[int]]:
    """The normalised text and, for each of its characters, the offset in the original."""
    out: list[str] = []
    positions: list[int] = []
    previous_space = True
    for index, char in enumerate(text):
        char = QUOTE_CHARS.get(char, DASHES.get(char, char))
        if char.isspace():
            if previous_space:
                continue
            char, previous_space = " ", True
        else:
            previous_space = False
        out.append(char.lower())
        positions.append(index)
    return "".join(out), positions


def _strip(quote: str) -> str:
    return quote.strip().strip("\"'“”«»‘’").strip()


def _nearest(text: str, needle: str, near: int) -> int:
    best, start = -1, text.find(needle)
    while start >= 0:
        if best < 0 or abs(start - near) < abs(best - near):
            best = start
        start = text.find(needle, start + 1)
    return best


def _exact(quote: str, text: str, near: int) -> Quote | None:
    start = _nearest(text, quote, near)
    return Quote(quote, start, start + len(quote), EXACT) if start >= 0 else None


def _normalised(quote: str, text: str, near: int, mapped: tuple[str, list[int]] | None = None) -> Quote | None:
    folded, positions = mapped or _normal_map(text)
    needle, _ = _normal_map(quote)
    needle = needle.strip()
    if len(needle) < MIN_CHARS:
        return None
    near_folded = next((i for i, p in enumerate(positions) if p >= near), 0)
    start = _nearest(folded, needle, near_folded)
    if start < 0:
        return None
    first, last = positions[start], positions[start + len(needle) - 1] + 1
    return Quote(text[first:last], first, last, NORMALISED)


def locate(quote: str, text: str, near: int = 0, mapped: tuple[str, list[int]] | None = None) -> Quote | None:
    """The quote's exact span in `text` (see the module docstring), or None."""
    quote = _strip(str(quote or ""))
    if len(quote) < MIN_CHARS or not text:
        return None
    parts = [part for part in ELLIPSIS.split(quote) if part.strip()]
    if len(parts) > 1:
        return _with_ellipsis(parts, text, near, mapped)
    return _exact(quote, text, near) or _normalised(quote, text, near, mapped)


def _with_ellipsis(parts: list[str], text: str, near: int, mapped) -> Quote | None:
    first = locate(parts[0], text, near, mapped)
    if first is None:
        return None
    cursor, end, match = first.end, first.end, first.match
    for part in parts[1:]:
        window = text[cursor:cursor + 300]
        found = locate(part, window, 0)
        if found is None:
            return None
        end, cursor = cursor + found.end, cursor + found.end
        match = NORMALISED if found.match == NORMALISED else match
    return Quote(text[first.start:end], first.start, end, match)


def normal_map(text: str) -> tuple[str, list[int]]:
    """The position map of a whole text, computed once per analysis and passed to locate()."""
    return _normal_map(text)
