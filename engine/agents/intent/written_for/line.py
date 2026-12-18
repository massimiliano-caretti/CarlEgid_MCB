"""
The "Written for" line itself (SG-10): "Scritto per: il team." in the person's language, written once, outside the
piece. Recognised in every language CarlEgid speaks, also dressed in Markdown ("**Scritto per:** il team").
"""

from __future__ import annotations

import re
from functools import lru_cache

from engine.agents.intent.written_for.cues import LINE, LINE_PREFIXES
from engine.core.i18n import cue_phrases, localized, msg

MAX_AUDIENCE = 120                    # an audience is a few words: a longer "line" is a sentence of the piece


@lru_cache(maxsize=1)
def pattern() -> re.Pattern:
    """The line in any language: its prefix ("Written for:", "Scritto per:"; a cue list, so no whole catalog is
    parsed), then the audience."""
    words = {prefix.rstrip(" :：") for prefix in cue_phrases(LINE_PREFIXES)}
    alternatives = "|".join(sorted((r"\s+".join(map(re.escape, w.split())) for w in words if w), key=len,
                                   reverse=True))
    return re.compile(rf"^[\s>*_#\-]*(?:{alternatives})\s*[*_]*\s*[:：][*_]*\s*"
                      rf"(?P<audience>[^\n]{{1,{MAX_AUDIENCE}}}?)[\s*_.。]*$", re.IGNORECASE)


def line(audience: str, language: str) -> str:
    """The line for `audience`, in `language` (the person's)."""
    return localized(msg(LINE, audience=" ".join(str(audience or "").split()).rstrip(".")), language)


def found(text: str, head: int = 0) -> tuple[int, str] | None:
    """(index of the line among text.splitlines(), its audience) of the first line in `text`; None = none. head > 0:
    only the first `head` non-empty lines are looked at (the line of an answer stands first)."""
    seen = 0
    for index, row in enumerate(str(text or "").splitlines()):
        if not row.strip():
            continue
        hit = pattern().match(row)
        if hit:
            return index, hit.group("audience").strip(" *_.")
        seen += 1
        if head and seen >= head:
            return None
    return None


def first_audience(text: str) -> str:
    """The audience of the line that opens `text` ("" = it does not open with one): an earlier answer's piece."""
    hit = found(text, head=1)
    return hit[1] if hit else ""


__all__ = ["MAX_AUDIENCE", "first_audience", "found", "line", "pattern"]
