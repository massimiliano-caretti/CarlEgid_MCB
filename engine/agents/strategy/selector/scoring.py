"""
The selector's score and its decisions (pure: entries in, decisions out).

Score of an arm = VERIFIED SOLUTIONS PER HOUR, LAB-1's metric (engine/agents/lab/metric.py, engine/agents/replay/
suite.py report): verified turns / (the seconds of every counted turn / 3600). A turn counts when it was a costed coding
turn of data/solution_costs.json (accepted = a change whose last test run passed: verified by code; failed = anything
else that tried, its seconds in the denominator); no-change and interrupted turns are outside. A turn whose problem
came back after delivery (EV-7: "reopened", engine/agents/runs/delivery_outcome.py) counts as not verified, its seconds
still in the denominator; an explicit acceptance does not make an unverified turn verified (verification is by code).

An arm replaces the old behaviour's arm (the baseline) only on evidence, as harness auto does
(engine/agents/strategy/harness_choice.py):
  1. both arms have at least `needed` counted turns (the model card's threshold);
  2. the candidate's rate per hour is higher by a one-sided exact test of two Poisson rates (conditional on the
     verified turns of both, the candidate's count is binomial with its share of the hours): p < RATE_ALPHA;
  3. quality is never traded for speed: the baseline's pass rate (verified / counted turns) is not higher by the
     one-sided Fisher exact test of harness_choice (p >= RATE_ALPHA).
Anything short of it keeps the baseline. An EXTRA AGENT (delegation, arena) runs only when its marginal gain pays its
cost: with both arms measured, the turns that used it must score at least as many verified solutions per hour as the
turns that did not (pays); without the measurement it runs as before.

These are observational counts (the requests of the arms differ), as harness auto's: the bounded exploration
(plan.py) is what keeps every arm measured.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable

from engine.agents.strategy.harness_choice import RATE_ALPHA, fisher_one_sided
from engine.agents.strategy.selector.arms import COMPARED

ACCEPTED, FAILED = "accepted", "failed"           # engine/agents/runs/solution_cost.py outcomes (costed)
REOPENED = "reopened"                             # engine/agents/runs/delivery_outcome.py (after delivery)


# --------------------------------------------------------------------------- #
# Buckets
# --------------------------------------------------------------------------- #

@dataclass
class ArmScore:
    """The counted turns of one arm: verified, all, and their seconds."""
    arm: str
    turns: int = 0
    verified: int = 0
    seconds: float = 0.0

    @property
    def per_hour(self) -> float | None:
        """Verified solutions per hour (LAB-1's metric); None before a second was counted."""
        return round(self.verified / (self.seconds / 3600), 2) if self.seconds > 0 else None

    @property
    def rate(self) -> float | None:
        return self.verified / self.turns if self.turns else None

    def line(self) -> str:
        if not self.turns:
            return f"{self.arm}: no turns measured"
        return (f"{self.arm}: {self.verified}/{self.turns} verified in {self.seconds / 3600:.2f} h "
                f"({self.per_hour} per hour)")

    def brief(self) -> dict:
        return {"arm": self.arm, "turns": self.turns, "verified": self.verified, "seconds": round(self.seconds, 1),
                "per_hour": self.per_hour}


def buckets(entries: Iterable[dict[str, Any]]) -> dict[str, dict[str, ArmScore]]:
    """dimension -> arm -> score, from solution-cost entries carrying their "arms" (the compared arms only)."""
    found: dict[str, dict[str, ArmScore]] = {dimension: {} for dimension in COMPARED}
    for entry in entries:
        outcome = entry.get("outcome")
        if outcome not in (ACCEPTED, FAILED):
            continue
        seconds = max(0.0, float(entry.get("seconds") or 0.0))
        for dimension, arm in (entry.get("arms") or {}).items():
            if arm not in COMPARED.get(dimension, ()):
                continue
            score = found[dimension].setdefault(arm, ArmScore(arm))
            score.turns += 1
            score.verified += outcome == ACCEPTED and entry.get("after_delivery") != REOPENED
            score.seconds += seconds
    return found


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #

def poisson_one_sided(count: int, hours: float, other_count: int, other_hours: float) -> float:
    """
    One-sided exact test of two Poisson rates: the probability, with the same rate per hour for both, that the first
    arm has at least `count` of the verified turns given the verified turns of both (binomial with its share of the
    hours). 1.0 without hours or verified turns.
    """
    total = count + other_count
    if total == 0 or hours <= 0 or other_hours <= 0:
        return 1.0
    share = hours / (hours + other_hours)
    log_share, log_rest = math.log(share), math.log1p(-share)
    log_total = math.lgamma(total + 1)
    tail = sum(math.exp(log_total - math.lgamma(k + 1) - math.lgamma(total - k + 1) + k * log_share
                        + (total - k) * log_rest) for k in range(count, total + 1))
    return min(1.0, tail)


def beats(candidate: ArmScore, baseline: ArmScore, needed: int) -> tuple[bool, str, dict]:
    """(candidate wins, why, evidence): the module docstring's three conditions."""
    evidence = {"candidate": candidate.brief(), "baseline": baseline.brief(), "min_samples": needed,
                "rate_alpha": RATE_ALPHA}
    if candidate.turns < needed or baseline.turns < needed:
        return False, f"not enough samples ({needed} turns of each arm needed)", evidence
    p_hour = poisson_one_sided(candidate.verified, candidate.seconds / 3600, baseline.verified, baseline.seconds / 3600)
    p_rate = fisher_one_sided(baseline.verified, baseline.turns, candidate.verified, candidate.turns)
    evidence.update(p_per_hour=round(p_hour, 4), p_baseline_rate_higher=round(p_rate, 4))
    if p_hour >= RATE_ALPHA:
        return False, f"same verified solutions per hour within the noise (p = {p_hour:.2f})", evidence
    if p_rate < RATE_ALPHA:
        return False, f"faster but fewer verified solutions (baseline pass rate higher, p = {p_rate:.3f})", evidence
    return True, (f"{candidate.per_hour} against {baseline.per_hour} verified solutions per hour "
                  f"(p = {p_hour:.3f} < {RATE_ALPHA})"), evidence


# --------------------------------------------------------------------------- #
# Decisions
# --------------------------------------------------------------------------- #

@dataclass
class Pick:
    """The arm of one dimension for a turn."""
    dimension: str
    arm: str
    baseline: str
    reason: str
    explored: bool = False
    evidence: dict = field(default_factory=dict)

    @property
    def changed(self) -> bool:
        return self.arm != self.baseline

    def as_dict(self) -> dict:
        return {"dimension": self.dimension, "arm": self.arm, "baseline": self.baseline, "reason": self.reason,
                "explored": self.explored, "evidence": self.evidence}


def best_arm(dimension: str, scores: dict[str, ArmScore], baseline: str, allowed: Iterable[str], barred: set[str],
             needed: int) -> Pick:
    """The arm measured better than the baseline (the best per hour among those that beat it), else the baseline."""
    base = scores.get(baseline) or ArmScore(baseline)
    winners: list[tuple[float, str, str, dict]] = []
    reasons: list[str] = []
    for arm in allowed:
        if arm == baseline:
            continue
        if arm in barred:
            reasons.append(f"{arm}: failed the lab's regression gate")
            continue
        candidate = scores.get(arm) or ArmScore(arm)
        wins, why, evidence = beats(candidate, base, needed)
        reasons.append(f"{arm}: {why}")
        if wins:
            winners.append((candidate.per_hour or 0.0, arm, why, evidence))
    if winners:
        _, arm, why, evidence = max(winners)
        return Pick(dimension, arm, baseline, why, evidence=evidence)
    return Pick(dimension, baseline, baseline, "; ".join(reasons) or "the only allowed arm",
                evidence={"baseline": base.brief()})


def pays(scores: dict[str, ArmScore], used: str, unused: str, needed: int) -> tuple[bool | None, str, dict]:
    """(the extra agent pays its cost: None = not measured enough, why, evidence)."""
    with_it, without = scores.get(used) or ArmScore(used), scores.get(unused) or ArmScore(unused)
    evidence = {"used": with_it.brief(), "unused": without.brief(), "min_samples": needed}
    if with_it.turns < needed or without.turns < needed or with_it.per_hour is None or without.per_hour is None:
        return None, f"not enough samples ({needed} turns with and without it needed)", evidence
    if with_it.per_hour >= without.per_hour:
        return True, (f"{with_it.per_hour} verified solutions per hour with it, {without.per_hour} without"), evidence
    return False, (f"{with_it.per_hour} verified solutions per hour with it against {without.per_hour} without: "
                   f"its gain does not pay its cost"), evidence
