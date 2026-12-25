"""
The time limit of a command in a turn with a real deadline (the caller's time budget: API, benchmark, delegated run).

The normal limits (agent.command_timeout_s, 900 s for the tests) are longer than such a turn, so one endless loop took
all of it: v2/16 on 2026-12-25 spent its last 217 of 300 s in one script and ended without an answer, the edit it had
already made never tested. Here a command may use a share of the time left and the model is told what happened, with
time to correct it. A turn without a deadline (every normal chat) keeps the limits as they are.
"""

from __future__ import annotations

from typing import Any

SCRIPT_SHARE, TESTS_SHARE = 0.4, 0.5         # of the seconds left (longest useful script recorded: 48 s of a 300 s turn)
FLOOR_S = 30.0
STOPPED = ("[Stopped after {limit} s, a share of the time this turn has left ({left} s now): it did not end by itself. An "
           "endless loop is the usual cause (check what makes the loop stop); otherwise use a smaller input.]")


def seconds_left(context: Any) -> float | None:
    """Seconds left of the caller's time budget (None = the turn has no real deadline)."""
    budget = getattr(context, "strategy_budget", None)
    if budget is None or getattr(budget, "budget_source", "") != "request":
        return None
    try:
        return float(budget.remaining()) if float(getattr(budget, "budget_s", 0) or 0) > 0 else None
    except Exception:
        return None


def limit(context: Any, default: float, share: float = SCRIPT_SHARE) -> float:
    """The command's limit: `default`, or the share of the time left when that is shorter."""
    left = seconds_left(context)
    return default if left is None else min(default, max(FLOOR_S, left * share))


def stopped_note(context: Any, code: int, used: float, default: float) -> str:
    """The line for a command stopped by the shorter limit ("" otherwise); code -1 is the sandbox's time limit."""
    left = seconds_left(context)
    if code != -1 or used >= default or left is None:
        return ""
    return STOPPED.format(limit=round(used), left=round(left))


__all__ = ["SCRIPT_SHARE", "TESTS_SHARE", "limit", "seconds_left", "stopped_note"]
