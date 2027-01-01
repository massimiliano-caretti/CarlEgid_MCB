"""
Work before the first step of a coding turn, capped against the request's time budget (agent.pre_step_budget_share).

In the v2 benchmark it took 61-222 s, up to 25% of a task's budget, and every over-budget task failed. With a share
set and a request that has a time budget (the benchmark, an automation), the deterministic work runs first (the failing
test, the ranking of the localization), each within what is left, and the model's side questions (requirements,
symbol picks, spec inference, safe mode) run only while at least MIN_MODEL_S of the share is left. No budget = no cap.
"""

from __future__ import annotations

import time

MIN_MODEL_S = 20.0            # a side question of the turn's model takes about this much, at least
MIN_DETERMINISTIC_S = 5.0     # a step with a time limit always gets this much


def deadline(share: float, time_budget_s: float | None, started: float | None) -> float | None:
    """When pre-step work must end (time.monotonic), None without a share or a budget."""
    if not share or share <= 0 or not time_budget_s or time_budget_s <= 0:
        return None
    return (started if started is not None else time.monotonic()) + share * time_budget_s


def active(loop) -> bool:
    return getattr(loop, "pre_step_deadline", None) is not None


def seconds_left(loop) -> float | None:
    limit = getattr(loop, "pre_step_deadline", None)
    return None if limit is None else limit - time.monotonic()


def limited(loop, seconds: float) -> float:
    """A step's time limit, within what is left of the cap (never under MIN_DETERMINISTIC_S)."""
    left = seconds_left(loop)
    return seconds if left is None else max(MIN_DETERMINISTIC_S, min(seconds, left))


def allows_model(loop, step: str) -> bool:
    """Whether a side question of the turn's model still fits; a skipped one is recorded in the trace."""
    left = seconds_left(loop)
    if left is None or left >= MIN_MODEL_S:
        return True
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        trace.event("pre_step_skipped", f"{step}: {max(left, 0):.0f} s left of the pre-step cap", problem=False)
    return False
