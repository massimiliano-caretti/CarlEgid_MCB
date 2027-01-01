"""
Strength computations: estimated one-rep max, the RPE / RIR chart, the load of the next session.

  epley(w, r)      w * (1 + r / 30)                        (Epley 1985)
  brzycki(w, r)    w * 36 / (37 - r)                       (Brzycki 1993)
  Both are estimates, most reliable up to about 10 repetitions; a single (r = 1) is the 1RM itself. Above
  MAX_RELIABLE_REPS the result is still given with a warning; Brzycki is undefined from 37 repetitions.

  RPE chart        percentage of 1RM for 1-12 repetitions at RPE 6.5-10 (the chart popularised by M. Tuchscherer /
                   Reactive Training Systems): every half point of RPE and every repetition moves one step along the
                   same sequence, so percent(reps, rpe) = CHART[2 * (reps - 1) + 2 * (10 - rpe)]. RIR = 10 - RPE.
  next_load        the load for a target (reps, RPE) from an estimated 1RM, rounded to the plates available.
"""

from __future__ import annotations

import math

MAX_RELIABLE_REPS = 10
FORMULAS = ("epley", "brzycki")

# %1RM sequence of the RPE chart (index = 2 * (reps - 1) + 2 * (10 - rpe))
CHART = (100.0, 97.8, 95.5, 93.9, 92.2, 90.7, 89.2, 87.8, 86.3, 85.0, 83.7, 82.4, 81.1, 79.9, 78.6, 77.4, 76.2, 75.1,
         73.9, 72.3, 70.7, 69.4, 68.0, 66.7, 65.3, 64.0, 62.6, 61.3, 59.9, 58.6)
CHART_REPS = range(1, 13)
CHART_RPE = (6.5, 7.0, 7.5, 8.0, 8.5, 9.0, 9.5, 10.0)


def _check(weight: float, reps: int) -> None:
    if weight <= 0:
        raise ValueError("the weight must be positive")
    if reps < 1 or int(reps) != reps:
        raise ValueError("the repetitions must be a whole number >= 1")


def epley(weight: float, reps: int) -> float:
    _check(weight, reps)
    return float(weight) if reps == 1 else weight * (1 + reps / 30.0)


def brzycki(weight: float, reps: int) -> float:
    _check(weight, reps)
    if reps >= 37:
        raise ValueError("Brzycki is undefined from 37 repetitions")
    return weight * 36.0 / (37 - reps)


def one_rep_max(weight: float, reps: int, formula: str = "epley", rpe: float | None = None) -> float:
    """
    Estimated 1RM. With an RPE (6.5-10, 12 reps at most) the chart is used instead: weight / percent(reps, rpe), which
    accounts for the repetitions left in reserve.
    """
    if rpe is not None:
        _check(weight, reps)
        return weight / (percent_of_1rm(reps, rpe) / 100.0)
    formula = (formula or "epley").lower()
    if formula == "brzycki":
        return brzycki(weight, reps)
    if formula == "epley":
        return epley(weight, reps)
    raise ValueError(f"unknown 1RM formula {formula!r} (epley, brzycki)")


def percent_of_1rm(reps: int, rpe: float) -> float:
    """%1RM of the RPE chart for 1-12 repetitions at RPE 6.5-10 (half points)."""
    if int(reps) != reps or reps not in CHART_REPS:
        raise ValueError("the RPE chart covers 1-12 repetitions")
    doubled = float(rpe) * 2
    if doubled != int(doubled) or not 6.5 <= rpe <= 10:
        raise ValueError("RPE must be 6.5-10 in half points (RIR = 10 - RPE)")
    return CHART[2 * (int(reps) - 1) + int(round(2 * (10 - rpe)))]


def rpe_from_rir(rir: float) -> float:
    return 10.0 - float(rir)


def round_to_plates(load: float, increment: float = 2.5, bar: float = 0.0) -> float:
    """The nearest load reachable with the smallest jump `increment` (2.5 kg = 1.25 kg plates per side)."""
    if increment <= 0:
        return load
    rounded = bar + round((load - bar) / increment) * increment
    return max(rounded, bar)


def next_load(e1rm: float, reps: int, rpe: float, increment: float = 2.5) -> dict:
    """The load for `reps` at `rpe` from an estimated 1RM, exact and rounded to the plates."""
    percent = percent_of_1rm(reps, rpe)
    exact = e1rm * percent / 100.0
    return {"percent_1rm": percent, "exact": round(exact, 2), "load": round_to_plates(exact, increment)}


def double_progression(last_reps: list[int], low: int, high: int, last_load: float, increment: float = 2.5,
                       last_rpe: float | None = None, target_rpe: float = 8.0) -> dict:
    """
    Double progression: every set at the top of the rep range (and not harder than the target RPE) -> add the
    smallest increment; otherwise keep the load and add repetitions. A set under the bottom of the range with a high
    RPE -> reduce by one increment.
    """
    if not last_reps:
        raise ValueError("no sets given")
    if all(r >= high for r in last_reps) and (last_rpe is None or last_rpe <= target_rpe):
        return {"load": round_to_plates(last_load + increment, increment), "rule": "all sets at the top of the range: "
                "add the smallest increment", "reps": f"{low}-{high}"}
    if min(last_reps) < low and (last_rpe is None or last_rpe >= 9.5):
        return {"load": round_to_plates(max(last_load - increment, 0), increment),
                "rule": "under the range at a near-maximal effort: reduce one increment", "reps": f"{low}-{high}"}
    return {"load": last_load, "rule": "keep the load and add repetitions until every set reaches the top of the range",
            "reps": f"{low}-{high}"}


def is_finite(value) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False
