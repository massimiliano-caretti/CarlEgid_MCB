"""
How much blueprint a coding request deserves: a deterministic choice among three sizes, from the features the turn's
difficulty estimate already reads (engine/agents/strategy/difficulty.request_features) and its effort.

    direct   no blueprint: the existing acceptance-first note asks for one acceptance test, nothing is drafted
    light    needs + scenarios + proofs (one model call), no steps graph
    full     needs + scenarios + proofs + steps with order and files (two model calls), waves for parallel work

The thresholds are numbers, so a choice can be measured and argued (phase C pairs them with the current pipeline):

    direct  when ANY: effort "fast"; a follow-up of a few words; a question; a traceback (a bug with its evidence:
            reproduce it, a blueprint adds nothing); prose under DIRECT_MAX_WORDS words with at most one file named,
            at most one step, no large / wide change, and not COMPLEX_MIN_WORDS words or more with the complex-task
            words (difficulty.COMPLEX_PATTERNS)
    full    when ANY (and not direct): a large change ("refactor", "migrate", "rewrite" ...) or a wide scope ("every
            file", "the whole project" ...); FULL_MIN_STEPS enumerated steps or more; FULL_MIN_FILES files named or
            more; prose of FULL_MIN_WORDS words or more at effort deep / heavy
    light   everything else

A blueprint already active in the chat keeps its size unless the request grows it (light -> full, never back).
Pure: no I/O, no model.
"""

from __future__ import annotations

import re

from dataclasses import dataclass, field

DIRECT, LIGHT, FULL = "direct", "light", "full"
SIZES = (DIRECT, LIGHT, FULL)
DIRECT_MAX_WORDS = 40
COMPLEX_MIN_WORDS = 25                  # a short request with the complex-task words of difficulty.py is still light
FULL_MIN_STEPS = 4
FULL_MIN_FILES = 3
FULL_MIN_WORDS = 120
DEEP_EFFORTS = ("deep", "heavy")


@dataclass(frozen=True)
class Sizing:
    size: str
    reasons: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict:
        return {"size": self.size, "reasons": list(self.reasons)}


MECHANICAL = re.compile(r"\b(?:renam\w*|rinomin\w*|move|mv|sposta\w*|umbenenn\w*|renombr\w*|renomm\w*)\b", re.I)


def size_of(features: dict, effort: str = "normal", current: str = "", text: str = "") -> Sizing:
    """The size for a request's features (difficulty.request_features) at an effort; `current`: the active size."""
    words = int(features.get("words") or 0)
    files = int(features.get("files") or 0)
    steps = int(features.get("steps") or 0)
    broad = bool(features.get("large_change") or features.get("wide_scope"))
    direct = [reason for reason, hit in (
        ("fast effort", effort == "fast"),
        ("follow-up", bool(features.get("follow_up"))),
        ("question", bool(features.get("question")) and not features.get("coding_words")),
        ("traceback", bool(features.get("traceback"))),
        # a mechanical rename or move has nothing to specify: its proof is the tests that already exist (measured
        # 2026-11-07: a light blueprint turned a 17-step rename into 52 steps)
        ("mechanical rename or move", bool(MECHANICAL.search(text or "")) and not broad),
        ("small request", words < DIRECT_MAX_WORDS and files <= 1 and steps <= 1 and not broad
         and not (features.get("complex_words") and words >= COMPLEX_MIN_WORDS))) if hit]
    full = [reason for reason, hit in (
        ("large or wide change", broad),
        (f"{steps} steps", steps >= FULL_MIN_STEPS),
        (f"{files} files", files >= FULL_MIN_FILES),
        (f"{words} words at {effort}", words >= FULL_MIN_WORDS and effort in DEEP_EFFORTS)) if hit]
    if current in (LIGHT, FULL):                       # an active blueprint grows, never shrinks
        if current == LIGHT and full:
            return Sizing(FULL, tuple(full))
        return Sizing(current, ("active blueprint",))
    if direct:
        return Sizing(DIRECT, tuple(direct))
    if full:
        return Sizing(FULL, tuple(full))
    return Sizing(LIGHT, ("several needs, few files",))


__all__ = ["DIRECT", "DIRECT_MAX_WORDS", "FULL", "FULL_MIN_FILES", "FULL_MIN_STEPS", "FULL_MIN_WORDS", "LIGHT",
           "SIZES", "Sizing", "size_of"]
