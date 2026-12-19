"""
How a similarity score becomes an agent offer (engine/domains/framework/on_demand.py, rule 4; agent.similarity_offers).

A request is compared with every candidate agent and with a reference set (the built-in specialists' summaries): the
score of an agent counts only when it stands clearly above how similar the SAME request is to everything else. With
`calibrated` (the default) "clearly" is measured in robust deviations of the other scores (spread(): 1.4826 x the
median absolute deviation, leave-one-out), so the scale of the embedding model does not matter: bge-m3 puts an
everyday message at 0.50-0.60 against every agent, nomic-embed-text elsewhere, and the same deviations hold for both.
`legacy` = the fixed MARGIN over the median of every score, as before. The thresholds were measured on real
embeddings (scripts/dev/similarity_calibration.py; the fixture of its scores is tests/fixtures).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from operator import mul
from statistics import median
from typing import Any

MIN_SIMILARITY = 0.5                     # absolute floor of the cosine (same as the semantic tool selection)
MARGIN = 0.08                            # above the median of the reference scores by at least this much
# agent.similarity_offers (the calibrated defaults are in AgentSettings; these are the fallbacks for partial settings)
SIMILARITY_CALIBRATED, SIMILARITY_LEGACY = "calibrated", "legacy"
SIMILARITY_Z = 6.5                       # robust deviations (spread) of the other scores above their median
SIMILARITY_MIN_WORDS = 6                 # a shorter request is never offered by similarity alone
SIMILARITY_MAX_OFFERS = 2                # agents offered by similarity alone at most
SIMILARITY_DIRECTIVE_Z = 9.0             # a similarity offer this far above the median is "confident"
LEADING_MENTION = re.compile(r"(?:^|\s)@(?:agent:)?[\w-]+")


class Vector(list):
    """
    An embedding with its norm computed once: the cached descriptions and examples of the agents are compared with
    every request (about a hundred cosines a turn, 1024 values each with bge-m3, on the event loop), so the norm of
    each is taken when it is stored, not again at every turn. The floats are the same as computing it each time.
    """

    __slots__ = ("norm",)

    def __init__(self, values=()):
        super().__init__(values)
        self.norm = math.sqrt(sum(map(mul, self, self)))


def _norm(vector: list[float]) -> float:
    return vector.norm if isinstance(vector, Vector) else math.sqrt(sum(map(mul, vector, vector)))


def cosine(a: list[float], b: list[float]) -> float:
    """The cosine of two vectors, bit for bit sum(x * y) / (sqrt(sum(x * x)) * sqrt(sum(y * y))) (a Vector's norm read,
    a plain list's computed); 0.0 when one is all zeros."""
    dot = sum(map(mul, a, b))
    norm = _norm(a) * _norm(b)
    return dot / norm if norm else 0.0


def spread(scores: list[float]) -> float:
    """
    The spread of a request's scores, robust to the few agents it really matches: the median absolute deviation
    scaled to a standard deviation (1.4826 x MAD). A plain standard deviation is widened by the strong matches
    themselves, so two related agents that both fit a request (astronomy and astronautics) would hide each other.
    """
    if len(scores) < 2:
        return 0.0
    centre = median(scores)
    return 1.4826 * median(abs(score - centre) for score in scores)


@dataclass(frozen=True)
class SimilarityRule:
    """How a similarity score becomes an offer (agent.similarity_offers and its calibration settings)."""
    mode: str = SIMILARITY_CALIBRATED
    z: float = SIMILARITY_Z
    min_words: int = SIMILARITY_MIN_WORDS
    max_offers: int = SIMILARITY_MAX_OFFERS
    directive_z: float = SIMILARITY_DIRECTIVE_Z

    @classmethod
    def of(cls, settings: Any) -> "SimilarityRule":
        agent = getattr(settings, "agent", None)

        def number(name: str, default: float, kind: type = float) -> Any:
            try:
                value = kind(getattr(agent, name, default))
            except (TypeError, ValueError):
                return default
            return value if value >= 0 else default

        mode = str(getattr(agent, "similarity_offers", SIMILARITY_CALIBRATED) or SIMILARITY_CALIBRATED).strip().lower()
        return cls(SIMILARITY_LEGACY if mode == SIMILARITY_LEGACY else SIMILARITY_CALIBRATED,
                   number("similarity_offer_z", SIMILARITY_Z), number("similarity_min_words", SIMILARITY_MIN_WORDS, int),
                   number("similarity_max_offers", SIMILARITY_MAX_OFFERS, int),
                   number("similarity_directive_z", SIMILARITY_DIRECTIVE_Z))

    @property
    def legacy(self) -> bool:
        return self.mode == SIMILARITY_LEGACY

    def background(self, reference: list[float], score: float) -> list[float]:
        """
        The scores a candidate's score is compared with: the reference scores (legacy), else the same without the
        candidate's own score (leave-one-out: a strong match must not widen the spread it is measured against, so a
        small set of agents can still clear the bar).
        """
        if self.legacy:
            return reference
        rest = list(reference)
        if score in rest:
            rest.remove(score)
        return rest

    def margin(self, background: list[float]) -> float:
        """How far above the median a score must be: MARGIN (legacy), else z deviations of the background scores."""
        if self.legacy or len(background) < 2:
            return MARGIN
        return max(MARGIN, self.z * spread(background))

    def bar(self, background: list[float]) -> float:
        """The score to reach; nothing to compare with (a lone candidate, no reference texts) = never offered."""
        return max(MIN_SIMILARITY, median(background) + self.margin(background)) if background else math.inf

    def confident(self, score: float, background: list[float]) -> bool:
        """A similarity offer clear enough for a directive line / the harness's top-offer fallback (legacy: always)."""
        if self.legacy or len(background) < 2:
            return True
        return score >= median(background) + max(MARGIN, self.directive_z * spread(background))

    def too_short(self, text: str) -> bool:
        """A request with fewer than min_words words: similarity alone never offers it (calibrated mode)."""
        return not self.legacy and len(re.findall(r"\w+", LEADING_MENTION.sub(" ", text or ""))) < self.min_words
