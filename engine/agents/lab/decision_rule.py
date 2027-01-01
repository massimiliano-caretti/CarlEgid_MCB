"""
The lab's one decision rule (LAB-2c, Q15-1): when a measured arm may replace the old behaviour (its baseline).
QUALITY FIRST, THEN SPEED. Shared by the strategy selector (engine/agents/strategy/selector/scoring.py: beats and
pays) and the verdicts of the trial wrappers (scripts/trials, OFF-Q), so no caller decides with a rule of its own.

  0  evidence         an arm other than the baseline only with a paired lab A/B whose newest verdict is keep or
                      no_gain (allow by evidence: an arm never tested is never chosen; the caller says whether it has
                      one: engine/agents/strategy/selector/ledger_feed.py for the selector, the paired trial itself
                      for a trial wrapper)
  1  pass rate        the candidate's observed pass rate is at least the baseline's
  2  non-inferiority  the one-sided 95% upper bound of p_base - p_cand is below DELTA = 0.05, pre-registered here
                      (Newcombe's hybrid score interval: Wilson bounds of each rate, method 10 of Newcombe 1998)
  3  speed            only then, verified solutions per hour: the one-sided exact test of two Poisson rates
                      (conditional binomial), at FIXED LOOKS only. A sequential caller (the selector) gives every arm's
                      outcomes in order; the rule reads the first L of each arm, L the largest look reached
                      (needed x 1, 2, 4 ... 64: 8, 16, 32, 64, 128, 256, 512 at the model card's 8), and the test's
                      alpha is ALPHA split over the looks and the comparisons (arms x dimensions, Bonferroni). So the
                      decision only changes at a look, and a test re-run on every turn switches at most ALPHA of the
                      time when nothing differs (optional stopping). Steps 1 and 2 read the same look. A fixed design
                      (a trial wrapper: n pre-registered) has one look, the n it planned
  4  watch            after a switch, a one-sided Bernoulli CUSUM on the chosen arm's outcomes past the look that
                      decided: its pass rate falling CUSUM_DROP below the decided one raises an alarm, and the caller
                      reverts to the baseline (a line in its ledger)

Pure: numbers in, a Verdict out; stdlib only (math, statistics), nothing at start-up imports it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Sequence

RULE = "LAB-2c"
DELTA = 0.05                  # the non-inferiority margin on the pass rate (pre-registered, never tuned on data)
NI_ALPHA = 0.05               # one-sided 95% upper bound of p_base - p_cand
ALPHA = 0.05                  # the family-wise error of the per-hour test, split over looks x comparisons
LOOK_DOUBLINGS = 7            # looks at needed x 1, 2, 4, 8, 16, 32, 64 (data/solution_costs.json keeps 1000 entries)
CUSUM_DROP = 2 * DELTA        # the fall of the pass rate the watch is tuned to detect
CUSUM_H = math.log(1000)      # alarm threshold: on average at least 1000 turns between false alarms (Lorden)

EVIDENCE, SAMPLES, PASS_RATE, NON_INFERIORITY, PER_HOUR, OK = (
    "evidence", "samples", "pass_rate", "non_inferiority", "per_hour", "ok")


@dataclass(frozen=True)
class Counts:
    """One arm's counted turns: verified, all, their seconds, and (sequential callers) each outcome in order as
    (verified, seconds) pairs."""
    turns: int
    verified: int
    seconds: float
    outcomes: tuple[tuple[bool, float], ...] = ()

    @classmethod
    def of(cls, arm: Any) -> "Counts":
        """From any object with turns / verified / seconds (and optionally outcomes)."""
        if isinstance(arm, cls):
            return arm
        return cls(int(arm.turns), int(arm.verified), float(arm.seconds), tuple(getattr(arm, "outcomes", ()) or ()))

    @property
    def rate(self) -> float | None:
        return self.verified / self.turns if self.turns else None

    def first(self, n: int) -> "Counts":
        """The first n outcomes (the arm as it was at a look); itself without the outcomes."""
        if not self.outcomes or n >= len(self.outcomes):
            return self
        kept = self.outcomes[:n]
        return Counts(n, sum(1 for ok, _ in kept if ok), sum(s for _, s in kept), kept)


@dataclass
class Verdict:
    """The rule's answer: allowed (the candidate replaces the baseline), the step that decided, why, the numbers."""
    allowed: bool
    step: str
    reason: str
    numbers: dict = field(default_factory=dict)

    def line(self) -> str:
        """One line citing the rule's numbers (a trial wrapper's verdict line)."""
        n = self.numbers
        parts = [f"{RULE} rule: {'switch' if self.allowed else 'keep the baseline'} ({self.step})"]
        if "candidate" in n:
            parts.append(f"pass {n['candidate']['verified']}/{n['candidate']['turns']} vs "
                         f"{n['baseline']['verified']}/{n['baseline']['turns']}")
        if "ni_upper" in n:
            parts.append(f"NI upper {n['ni_upper']:.3f} vs delta {DELTA}")
        if "p_per_hour" in n:
            parts.append(f"per hour p {n['p_per_hour']:.4f} vs alpha {n['alpha_test']:.4f}")
        if "look" in n:
            parts.append(f"look {n['look']}")
        return "; ".join(parts)


# --------------------------------------------------------------------------- #
# The statistics (written here: no dependency)
# --------------------------------------------------------------------------- #

@lru_cache(maxsize=64)
def z_of(alpha: float) -> float:
    """The standard normal quantile 1 - alpha."""
    from statistics import NormalDist

    return NormalDist().inv_cdf(1.0 - alpha)


def wilson(x: int, n: int, z: float) -> tuple[float, float]:
    """Wilson score interval of x successes in n at quantile z ((0, 1) without trials)."""
    if n <= 0:
        return 0.0, 1.0
    p, z2 = x / n, z * z
    centre = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def newcombe_upper(x_base: int, n_base: int, x_cand: int, n_cand: int, alpha: float = NI_ALPHA) -> float:
    """One-sided (1 - alpha) upper bound of p_base - p_cand by Newcombe's hybrid score method (Wilson bounds)."""
    if n_base <= 0 or n_cand <= 0:
        return 1.0
    z = z_of(alpha)
    p_base, p_cand = x_base / n_base, x_cand / n_cand
    _, upper_base = wilson(x_base, n_base, z)
    lower_cand, _ = wilson(x_cand, n_cand, z)
    return (p_base - p_cand) + math.sqrt((upper_base - p_base) ** 2 + (p_cand - lower_cand) ** 2)


@lru_cache(maxsize=4096)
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


def looks(needed: int) -> tuple[int, ...]:
    """The fixed looks of a sequential comparison: needed x 1, 2, 4 ..."""
    first = max(1, int(needed))
    return tuple(first * 2 ** k for k in range(LOOK_DOUBLINGS))


def look_of(n_candidate: int, n_baseline: int, needed: int) -> int | None:
    """The largest look both arms reached (None before the first)."""
    reached = [look for look in looks(needed) if look <= min(n_candidate, n_baseline)]
    return reached[-1] if reached else None


def alpha_per_test(comparisons: int, sequential: bool = True) -> float:
    """ALPHA split over the looks (sequential) and the comparisons."""
    return ALPHA / ((LOOK_DOUBLINGS if sequential else 1) * max(1, int(comparisons)))


# --------------------------------------------------------------------------- #
# The rule
# --------------------------------------------------------------------------- #

def _brief(arm: Counts) -> dict:
    return {"turns": arm.turns, "verified": arm.verified, "seconds": round(arm.seconds, 1)}


def decide(candidate: Any, baseline: Any, *, needed: int, evidence: bool, evidence_note: str = "",
           comparisons: int = 1, sequential: bool = True) -> Verdict:
    """Steps 0-3 of the module docstring. candidate / baseline: Counts or any object with turns, verified, seconds
    (and outcomes for a sequential caller)."""
    cand, base = Counts.of(candidate), Counts.of(baseline)
    numbers: dict[str, Any] = {"rule": RULE, "delta": DELTA, "min_samples": needed}
    if not evidence:
        return Verdict(False, EVIDENCE, evidence_note or "no paired lab A/B kept it (keep or no_gain needed)", numbers)
    if cand.turns < needed or base.turns < needed:
        numbers.update(candidate=_brief(cand), baseline=_brief(base))
        return Verdict(False, SAMPLES, f"not enough samples ({needed} turns of each arm needed)", numbers)
    look = look_of(cand.turns, base.turns, needed) if sequential else min(cand.turns, base.turns)
    if sequential:
        cand, base = cand.first(look), base.first(look)
    alpha = alpha_per_test(comparisons, sequential)
    numbers.update(look=look, candidate=_brief(cand), baseline=_brief(base), alpha_test=round(alpha, 6))
    if (cand.rate or 0.0) < (base.rate or 0.0):
        return Verdict(False, PASS_RATE, f"lower pass rate ({cand.verified}/{cand.turns} against "
                                         f"{base.verified}/{base.turns}): quality is never traded for speed", numbers)
    upper = newcombe_upper(base.verified, base.turns, cand.verified, cand.turns)
    numbers["ni_upper"] = round(upper, 4)
    if upper >= DELTA:
        return Verdict(False, NON_INFERIORITY, f"quality not shown non-inferior (upper bound of the pass-rate loss "
                                               f"{upper:.3f} >= {DELTA})", numbers)
    p_hour = poisson_one_sided(cand.verified, cand.seconds / 3600, base.verified, base.seconds / 3600)
    numbers["p_per_hour"] = round(p_hour, 6)
    if p_hour >= alpha:
        return Verdict(False, PER_HOUR, f"same verified solutions per hour within the noise (p = {p_hour:.4f} >= "
                                        f"{alpha:.4f} at look {look})", numbers)
    return Verdict(True, OK, f"quality non-inferior (loss bound {upper:.3f} < {DELTA}) and more verified solutions "
                             f"per hour (p = {p_hour:.4f} < {alpha:.4f} at look {look})", numbers)


def cusum(outcomes: Sequence[bool], p0: float, p1: float, h: float = CUSUM_H) -> tuple[int | None, float]:
    """One-sided Bernoulli CUSUM for a fall of the pass rate from p0 to p1 < p0: (index of the first alarm or None,
    the highest statistic)."""
    p0, p1 = min(0.99, max(0.01, p0)), min(0.98, max(0.005, p1))
    if p1 >= p0:
        return None, 0.0
    up, down = math.log((1 - p1) / (1 - p0)), math.log(p1 / p0)
    statistic = peak = 0.0
    for index, ok in enumerate(outcomes):
        statistic = max(0.0, statistic + (down if ok else up))
        peak = max(peak, statistic)
        if statistic > h:
            return index, peak
    return None, peak


def watch(chosen: Any, look: int | None) -> tuple[bool, str]:
    """Step 4: (revert, why) from the chosen arm's outcomes past the look that decided."""
    arm = Counts.of(chosen)
    if not look or not arm.outcomes or len(arm.outcomes) <= look:
        return False, ""
    decided = arm.first(look).rate or 0.0
    alarm, peak = cusum([ok for ok, _ in arm.outcomes[look:]], decided, decided - CUSUM_DROP)
    if alarm is None:
        return False, ""
    return True, (f"reverted: its pass rate fell after the switch (CUSUM {peak:.2f} > {CUSUM_H:.2f} at turn "
                  f"{look + alarm + 1}, decided at {decided:.2f})")
