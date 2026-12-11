"""
A claim about how the person slept, with nothing of today behind it (live 2026-11-01: an answer told the person they had
slept badly, from a memory two weeks old). A statement in the second person about his sleep or tiredness, when
neither his message nor the two before it speak of it, is not said as today's: one rewrite, then the sentence goes.
A question ("hai dormito?") and a condition ("se hai dormito poco") are not claims.
"""

from __future__ import annotations

import re
from typing import Any

from engine.memory.state_memories import HE_SPEAKS

PARTS = re.compile(r"((?<=[.!?])\s+|\n+)")
NOTE = ('[Stale memory] "{sentence}" states how the person slept or feels today, and nothing of today says so: an old '
        "memory is not today. Write the answer again without it, or ask him.")
# Multilingual data: second-person statements of sleep and tiredness
CLAIM = re.compile(r"(?<!\w)(?<!se )(?<!if )(?:(?:hai|avevi)\s+(?:\w+\s+)?(?:dormito|riposato)|"
                   r"ti sei\s+(?:\w+\s+)?svegliat\w+|sei\s+(?:\w+\s+)?stanc\w+|"
                   r"(?:you|you've|you have)\s+(?:\w+\s+)?(?:slept|rested)|"
                   r"(?:you're|you are)\s+(?:\w+\s+)?(?:tired|exhausted))(?!\w)", re.IGNORECASE)


def claims(loop: Any, text: str) -> list[str]:
    """The sentences of a chat answer that state his state with no source of today ([] = none)."""
    from engine.agents.loop.harness_announced import request_of

    config = getattr(loop, "_config", None)
    if not getattr(config, "stream_to_user", False) or getattr(config, "coding", True) or not text:
        return []
    turn = getattr(getattr(loop, "_ctx", None), "delegation", None)
    if HE_SPEAKS.search("\n".join([request_of(loop), *(getattr(turn, "earlier", None) or [])])):
        return []
    parts = (part.strip() for part in PARTS.split(text)[::2])
    return [part for part in parts if CLAIM.search(part) and not part.endswith("?")]


def note(sentences: list[str]) -> str:
    return NOTE.format(sentence=sentences[0].replace('"', "'")[:160])


def without_claims(text: str, sentences: list[str]) -> str:
    """The answer without those sentences (the text as it is when nothing else would stay)."""
    parts = PARTS.split(text)
    kept = [part for part in parts[::2] if part.strip() not in sentences]
    seps = [part for index, part in enumerate(parts[1::2]) if parts[index * 2].strip() not in sentences]
    joined = "".join(item for pair in zip(kept, [*seps, ""]) for item in pair).strip()
    return joined or text


__all__ = ["claims", "note", "without_claims"]
