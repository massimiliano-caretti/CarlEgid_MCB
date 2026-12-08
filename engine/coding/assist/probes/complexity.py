"""
Growth of the running time with the input size, from the probe's timings (gap item 10: algorithms & complexity).

The probe script times the function at geometric sizes (best of several repetitions, garbage collector paused) in
CPU time where the platform counts it finely (probe_script.CLOCK). Here:
  - points below the timer's useful resolution (MIN_TIME_S) are ignored; a call that hit the time cap counts as a
    lower bound (the time it had spent, on the same clock) that can raise the exponents, never lower them; at least
    3 points are needed for a fit
  - the exponent is the least-squares slope of log(time) on log(n); a robust Theil-Sen slope (median of the pairwise
    slopes) is computed too and BOTH must reach the threshold before anything is flagged (noise never flags alone)
  - classification ~O(1) / O(log n) / O(n) / O(n log n) / O(n^2) / O(n^3) / exponential-ish (local slopes that keep
    rising steeply)
  - flagged when the exponent >= flag_exponent (1.7) AND the time extrapolated to a realistic size (target_n,
    100 000) exceeds max_s (1 s), or when even the smallest size did not finish within the cap
The message is one line with the typical fixes.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from statistics import median

from engine.coding.assist.probes.report import COMPLEXITY, WARNING, ProbeFinding

logger = logging.getLogger(__name__)

MIN_TIME_S = 2e-6                         # below this (per call, batched), timer noise and call overhead dominate
MIN_POINTS = 3
DEFAULT_TARGET_N = 100_000
DEFAULT_MAX_S = 1.0
DEFAULT_FLAG_EXPONENT = 1.7
FIXES = ("Typical fixes: set/dict instead of list membership tests, sort + two pointers instead of nested loops, "
         "''.join instead of += on strings in a loop, memoize repeated calls.")
CLASSES = [(0.15, "O(1)"), (0.45, "O(log n)"), (1.12, "O(n)"), (1.45, "O(n log n)"), (2.4, "O(n^2)"), (3.4, "O(n^3)")]


@dataclass
class GrowthFit:
    exponent: float | None = None         # least squares
    robust: float | None = None           # Theil-Sen
    label: str = ""                       # "O(n^2)", "" when unknown
    points: list[tuple[int, float, bool]] = field(default_factory=list)   # (n, seconds, lower bound) used
    too_fast: bool = False                # every size ran below the timer resolution

    @property
    def last(self) -> tuple[int, float, bool] | None:
        return self.points[-1] if self.points else None

    def extrapolate(self, target_n: int) -> float | None:
        if self.exponent is None or not self.points:
            return None
        n, seconds, _ = self.points[-1]
        if target_n <= n:
            return seconds
        return seconds * (target_n / n) ** max(self.exponent, 0.0)


def _least_squares(xs: list[float], ys: list[float]) -> float:
    mean_x, mean_y = sum(xs) / len(xs), sum(ys) / len(ys)
    spread = sum((x - mean_x) ** 2 for x in xs)
    return sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / spread if spread else 0.0


def _theil_sen(xs: list[float], ys: list[float]) -> float:
    slopes = [(ys[j] - ys[i]) / (xs[j] - xs[i]) for i in range(len(xs)) for j in range(i + 1, len(xs))
              if xs[j] != xs[i]]
    return median(slopes) if slopes else 0.0


def classify(exponent: float | None, local_slopes: list[float] | None = None) -> str:
    if exponent is None:
        return ""
    slopes = local_slopes or []
    if len(slopes) >= 2 and slopes[-1] > 3.0 and slopes[-1] > 2 * max(slopes[0], 0.5):
        return "exponential-ish"
    for limit, label in CLASSES:
        if exponent < limit:
            return label
    return "exponential-ish"


def fit_growth(points: list[dict], min_time: float = MIN_TIME_S) -> GrowthFit:
    """Fit of the probe's complexity points ([{"n", "s", "timeout"?, "raised"?}])."""
    usable = [(int(p["n"]), float(p["s"]), bool(p.get("timeout"))) for p in points
              if not p.get("raised") and p.get("s") is not None and p.get("n")]
    measured = [p for p in usable if p[1] >= min_time]
    fit = GrowthFit(points=measured, too_fast=len(measured) < MIN_POINTS and len(usable) >= MIN_POINTS)
    if len(measured) < MIN_POINTS:
        return fit
    xs = [math.log(n) for n, _, _ in measured]
    ys = [math.log(s) for _, s, _ in measured]
    fit.exponent = _least_squares(xs, ys)
    fit.robust = _theil_sen(xs, ys)
    exact = [i for i, point in enumerate(measured) if not point[2]]
    if MIN_POINTS <= len(exact) < len(measured):
        # A lower bound never lowers the growth: a call stopped by the wall-clock cap on a busy machine may have had
        # little CPU time (n=2048 at 0.046 s after 0.037 s at n=1024 made an O(n^2) function look O(n^1.7))
        exact_xs, exact_ys = [xs[i] for i in exact], [ys[i] for i in exact]
        fit.exponent = max(fit.exponent, _least_squares(exact_xs, exact_ys))
        fit.robust = max(fit.robust, _theil_sen(exact_xs, exact_ys))
    local = [(ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i]) for i in range(len(xs) - 1) if xs[i + 1] != xs[i]]
    fit.label = classify(fit.exponent, local)
    return fit


def _duration(seconds: float) -> str:
    if seconds < 1:
        return f"{seconds:.2g} s"
    if seconds < 120:
        return f"{seconds:.0f} s"
    if seconds < 7200:
        return f"{seconds / 60:.0f} min"
    if seconds < 172_800:
        return f"{seconds / 3600:.0f} h"
    return "days"


def complexity_findings(target: dict, result: dict | None, *, target_n: int = DEFAULT_TARGET_N,
                        max_s: float = DEFAULT_MAX_S,
                        flag_exponent: float = DEFAULT_FLAG_EXPONENT) -> tuple[list[ProbeFinding], str]:
    """(findings, one-line summary) of one target's complexity run."""
    if not result:
        return [], ""
    plan = target.get("complexity") or {}
    params = ", ".join(plan.get("params") or []) or "the input"
    points = result.get("points") or []
    fit = fit_growth(points)
    label = plan.get("label") or target["id"]
    first = points[0] if points else None
    if first and first.get("timeout") and len(points) == 1:
        text = (f"{label}: one call with n={first['n']} (size of {params}) did not finish within "      # the wall cap
                f"{_duration(float(first.get('cap') or first['s']))}. {FIXES}")
        return [ProbeFinding(COMPLEXITY, WARNING, target["id"], text, label)], f"growth: n={first['n']} too slow"
    if fit.exponent is None:
        if fit.too_fast:
            return [], "growth: too fast to measure at these sizes"
        raised = next((p for p in points if p.get("raised")), None)
        return [], (f"growth: not measured ({raised['raised']} at n={raised['n']})" if raised else "growth: not measured")
    first_n, last = fit.points[0][0], fit.last
    summary = f"growth ~{fit.label} (exponent {fit.exponent:.2f}, n={first_n}..{last[0]})"
    extrapolated = fit.extrapolate(target_n) or 0.0
    steep = min(fit.exponent, fit.robust if fit.robust is not None else fit.exponent) >= flag_exponent
    if not steep or extrapolated <= max_s:
        return [], summary
    bound = ">= " if last[2] else ""
    text = (f"{label}: ~{fit.label} growth in {params} (exponent {fit.exponent:.1f} on n={first_n}..{last[0]}; "
            f"{bound}{_duration(last[1])} at n={last[0]}, ~{_duration(extrapolated)} estimated at n={target_n}). "
            f"{FIXES}")
    return [ProbeFinding(COMPLEXITY, WARNING, target["id"], text, label)], summary
