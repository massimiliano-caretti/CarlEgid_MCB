"""
The selector's score and its decisions (pure: entries in, decisions out).

Score of an arm = VERIFIED SOLUTIONS PER HOUR, LAB-1's metric (engine/agents/lab/metric.py, engine/agents/replay/
suite.py report): verified turns / (the seconds of every counted turn / 3600). A turn counts when it was a costed coding
turn of data/solution_costs.json (accepted = a change whose last test run passed: verified by code; failed = anything
else that tried, its seconds in the denominator); no-change and interrupted turns are outside. A turn whose problem
came back after delivery (EV-7: "reopened", engine/agents/runs/delivery_outcome.py) counts as not verified, its seconds
still in the denominator; an explicit acceptance does not make an unverified turn verified (verification is by code).

An arm replaces the old behaviour's arm (the baseline) only by the lab's one decision rule (LAB-2c,
engine/agents/lab/decision_rule.py: quality first, then speed), the same for beats() and pays():
  0. a paired lab A/B of the arm whose newest verdict is keep or no_gain (ledger_feed.py: allow by evidence; an arm
     never tested is never chosen);
  1. its observed pass rate is at least the baseline's;
  2. non-inferiority: the one-sided 95% upper bound of p_base - p_cand is below 0.05 (Newcombe);
  3. only then a higher rate per hour, by the one-sided exact test of two Poisson rates, at fixed looks only (the first
     8, 16, 32 ... turns of each arm) with its alpha split over the looks and the COMPARISONS the plan makes;
  4. after the switch, a CUSUM on the chosen arm's later outcomes: an alarm reverts it (a lost case at the last release
     gate reverts every measured pick too).
Anything short of it keeps the baseline. An EXTRA AGENT (delegation, arena) is refused only when NOT using it wins by
the same rule against using it (pays); without the measurement it runs as before.

These are observational counts (the requests of the arms differ): step 0's paired A/B is what makes the comparison
fair; the bounded exploration (plan.py) keeps every allowed arm measured.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from engine.agents.lab import decision_rule as rule
from engine.agents.strategy.selector.arms import ARENA, COMPARED, DELEGATION, HARNESS, PLAN, ROUTE, SEARCH

ACCEPTED, FAILED = "accepted", "failed"           # engine/agents/runs/solution_cost.py outcomes (costed)
REOPENED = "reopened"                             # engine/agents/runs/delivery_outcome.py (after delivery)
DECIDED = (ROUTE, HARNESS, SEARCH, PLAN, DELEGATION, ARENA)    # the dimensions a plan decides
COMPARISONS = sum(len(COMPARED[d]) - 1 for d in DECIDED)       # candidate arms x dimensions: the alpha's split (7)
poisson_one_sided = rule.poisson_one_sided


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
    outcomes: list = field(default_factory=list)      # (verified, seconds) of each counted turn, oldest first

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
            verified = outcome == ACCEPTED and entry.get("after_delivery") != REOPENED
            score.turns += 1
            score.verified += verified
            score.seconds += seconds
            score.outcomes.append((verified, seconds))
    return found


# --------------------------------------------------------------------------- #
# The rule
# --------------------------------------------------------------------------- #

def beats(candidate: ArmScore, baseline: ArmScore, needed: int, *, proven: bool = False, proven_note: str = "",
          comparisons: int = COMPARISONS) -> tuple[bool, str, dict]:
    """(candidate wins, why, evidence): steps 0-3 of the lab's rule (module docstring)."""
    verdict = rule.decide(candidate, baseline, needed=needed, evidence=proven, evidence_note=proven_note,
                          comparisons=comparisons)
    numbers = dict(verdict.numbers)
    at_look = {key: numbers.pop(key) for key in ("candidate", "baseline") if key in numbers}
    evidence = {"candidate": candidate.brief(), "baseline": baseline.brief(), "step": verdict.step, **numbers,
                **({"at_look": at_look} if at_look else {})}
    return verdict.allowed, verdict.reason, evidence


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
             needed: int, *, proven: Iterable[str] = (), revert: str = "", comparisons: int = COMPARISONS) -> Pick:
    """The arm the rule lets replace the baseline (the best per hour among those it lets), else the baseline. proven:
    the arms a paired lab A/B kept (step 0); revert: why every measured pick goes back to its baseline ("" = none)."""
    base = scores.get(baseline) or ArmScore(baseline)
    if revert:
        return Pick(dimension, baseline, baseline, f"kept: {revert} (measured picks reverted)",
                    evidence={"baseline": base.brief(), "reverted": revert})
    proven = set(proven)
    winners: list[tuple[float, str, str, dict]] = []
    reasons: list[str] = []
    for arm in allowed:
        if arm == baseline:
            continue
        if arm in barred:
            reasons.append(f"{arm}: failed the lab's regression gate")
            continue
        candidate = scores.get(arm) or ArmScore(arm)
        wins, why, evidence = beats(candidate, base, needed, proven=arm in proven,
                                    proven_note=f"no paired lab A/B kept {dimension} {arm} (keep or no_gain needed)",
                                    comparisons=comparisons)
        if wins:
            reverted, because = rule.watch(candidate, evidence.get("look"))
            if reverted:
                wins, why, evidence = False, because, {**evidence, "reverted": because}
        reasons.append(f"{arm}: {why}")
        if wins:
            winners.append((candidate.per_hour or 0.0, arm, why, evidence))
    if winners:
        _, arm, why, evidence = max(winners)
        return Pick(dimension, arm, baseline, why, evidence=evidence)
    reverted = [r for r in reasons if ": reverted:" in r]
    return Pick(dimension, baseline, baseline, "; ".join(reasons) or "the only allowed arm",
                evidence={"baseline": base.brief(), **({"reverted": "; ".join(reverted)} if reverted else {})})


def pays(scores: dict[str, ArmScore], used: str, unused: str, needed: int, *, proven: bool = False, revert: str = "",
         comparisons: int = COMPARISONS) -> tuple[bool | None, str, dict]:
    """(the extra agent pays its cost: None = not measured enough, why, evidence). It is refused (False) only when
    working WITHOUT it wins by the rule against working with it: the same steps as beats(), "unused" the candidate."""
    with_it, without = scores.get(used) or ArmScore(used), scores.get(unused) or ArmScore(unused)
    evidence = {"used": with_it.brief(), "unused": without.brief(), "min_samples": needed}
    if with_it.turns < needed or without.turns < needed or with_it.per_hour is None or without.per_hour is None:
        return None, f"not enough samples ({needed} turns with and without it needed)", evidence
    if revert:
        return True, f"runs: {revert} (measured picks reverted)", {**evidence, "reverted": revert}
    wins, why, numbers = beats(without, with_it, needed, proven=proven, comparisons=comparisons,
                               proven_note="no paired lab A/B kept working without it (keep or no_gain needed)")
    evidence.update({k: v for k, v in numbers.items() if k not in ("candidate", "baseline")})
    if wins:
        reverted, because = rule.watch(without, numbers.get("look"))
        if reverted:
            return True, f"runs: {because}", {**evidence, "reverted": because}
        return False, (f"{with_it.per_hour} verified solutions per hour with it against {without.per_hour} without, "
                       f"quality no worse: its gain does not pay its cost ({why})"), evidence
    return True, f"runs: {why}", evidence
