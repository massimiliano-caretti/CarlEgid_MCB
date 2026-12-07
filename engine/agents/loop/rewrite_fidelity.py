"""
A rewrite of the person's text that changes what it says (agent.answer_rewrite_fidelity_check, on).

Live 2026-11-23 23:41 (the owner's chat in the main person's space, the local 27B): asked for an original rewrite of a
paragraph of his thesis, she turned "diversi casi applicativi" into "due principali assi" -- a count the text never
gave -- and the impersonal "è stata sviluppata" into "ho sviluppato". A rewrite keeps the claims, the counts and the
voice of its source unless the person asks for another.

THE RULE (rules only, Italian and English): the person's message asks for a rewrite (REWRITE) and carries the text,
SOURCE_MIN characters or more; the answer's sentences that rewrite it (OVERLAP content stems of the source or more)
  numbers    hold a number the source never has (digits, or a count word of COUNT_WORDS: "due", "three"), or
  voice      speak in the first person (singular or plural: "ho sviluppato", "abbiamo", "my") where the source has
             none, or leave out a first person the source speaks in throughout (MIN_FIRST of its forms or more);
her own words before and after the rewrite are not read; the voice is left alone when the person names one ("in
prima persona", "impersonale"). One rewrite naming the change, never a replacement by code. Without a hit nothing changes.
"""

from __future__ import annotations

import re
from typing import Any
from engine.assistant.style.abbreviations import safe

SOURCE_MIN = 300
OVERLAP = 3
MIN_FIRST = 2
STEM = 5
_I = re.IGNORECASE
# Multilingual user-input data: a request to write a text again
REWRITE = re.compile(r"(?<!\w)(?:riscriv\w*|riscr\w{0,3}ttur\w*|riformul\w*|parafras\w*|rielabor\w*|riscrittur\w*|"
                     r"rewrite|rewrit\w*|rephras\w*|paraphras\w*|reword\w*)(?!\w)", _I)
VOICE_ASKED = re.compile(r"(?<!\w)(?:prima\s+persona|terza\s+persona|impersonal\w*|forma\s+passiva|first\s+person|"
                         r"third\s+person|passive\s+voice)(?!\w)", _I)
COUNT_WORDS = {"due", "tre", "quattro", "cinque", "sette", "otto", "nove", "dieci", "undici", "dodici", "venti",
               "cento", "mille", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "twelve",
               "twenty", "hundred", "thousand"}
NUMBER = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)?(?![\w])|(?<!\w)(?:" + "|".join(sorted(COUNT_WORDS)) + r")(?!\w)", _I)
LIST_MARK = re.compile(r"^\s*\d+[.)]\s+", re.MULTILINE)
FIRST = re.compile(r"(?<![\w'’])(?:(?i:io|ho\s+(?:\w+\s+)?\w+(?:at|ut|it|tt|st|ss|rs)[oaie]|mi\s+sono|sono\s+stat[oa]|mio|"
                   r"mia|miei|mie|abbiamo|nostr[oaie]|my|we|our)|I['’](?:ve|m|d|ll)|I\s+(?:am|was|have|had|will|"
                   r"would|can|could|did|developed|built|made|wrote|designed|created|implemented|proposed?|showed|"
                   r"presented|used|found|think|believe))(?![\w'’])")      # "i dati" an article, "I anno" a numeral
# A dot between two digits ends no sentence: "1.250 campioni", "91.4%" split there read as the numbers "1" and "91"
# (F009 corpus 2026-12-01: every faithful rewrite of a text with such a number was noted)
SENTENCE = safe(re.compile(r"(?:\d\.(?=\d)|[^.!?\n])+[.!?]*"))
WORD = re.compile(r"[a-zà-ÿ]{5,}")
NOTE = ("[System note] This is a rewrite of the person's text: keep its claims, its counts and its voice unless they "
        "asked for another. Your rewrite {problems}. Write the same rewrite again with only that fixed.")


def _stems(text: str) -> set[str]:
    return {word[:STEM] for word in WORD.findall((text or "").lower())}


def source_of(request: str) -> str:
    """The text the person asks to rewrite ("" when the message asks for no rewrite or carries no text)."""
    if not REWRITE.search(request or ""):
        return ""
    head, colon, tail = (request or "").partition(":")
    source = tail if colon and len(tail) >= SOURCE_MIN else request or ""
    return source if len(source) >= SOURCE_MIN else ""


def _rewritten(answer: str, source: str) -> str:
    """The answer's part that rewrites the source: from its first sentence holding OVERLAP content stems of the source
    to its last one (her own words before and after it, "Ecco una riscrittura...", left out)."""
    own = _stems(source)
    pieces = [piece.group(0) for piece in SENTENCE.finditer(LIST_MARK.sub(" ", answer or ""))]
    hits = [index for index, piece in enumerate(pieces) if len(_stems(piece) & own) >= OVERLAP]
    return " ".join(pieces[hits[0]:hits[-1] + 1]) if hits else ""


def changes(answer: str, request: str) -> list[str]:
    """What the rewrite changes, in words for the note ([] when it is faithful or is no rewrite)."""
    source = source_of(request)
    body = _rewritten(answer, source) if source else ""
    if not body:
        return []
    out = []
    known = {match.group(0).lower().replace(",", ".") for match in NUMBER.finditer(source)}
    added = [match.group(0) for match in NUMBER.finditer(body) if match.group(0).lower().replace(",", ".") not in known]
    if added:
        out.append(f'says "{added[0]}" where the text gives no such number')
    if not VOICE_ASKED.search(request):
        mine, theirs = FIRST.findall(body), FIRST.findall(source)
        if mine and not theirs:
            out.append(f'speaks in the first person ("{" ".join(mine[0].split())}") where the text is impersonal')
        elif len(theirs) >= MIN_FIRST and not mine:
            out.append("leaves out the first person the text speaks in")
    return out


def note(loop: Any, text: str) -> str:
    from engine.agents.loop.delivery_check import applies
    from engine.agents.loop.harness_announced import request_of

    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(agent, "answer_rewrite_fidelity_check", True) or not applies(loop):
        return ""
    found = changes(text, request_of(loop))
    return NOTE.format(problems=" and ".join(found)) if found else ""


__all__ = ["NOTE", "changes", "note", "source_of"]
