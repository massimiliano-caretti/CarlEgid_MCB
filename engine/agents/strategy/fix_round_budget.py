"""
A review fix round that cannot fit the turn's time left is not started (P2-10, 2026-10-25). Measured: the final
review of a 300 s benchmark turn found something at 293 s and sent a fix round that the budget cut 7 s later,
discarding a passing fix's answer. The round is estimated as FIX_ROUND_STEPS steps of the turn's model at its measured
speed (strategy_budget.Speeds.step_s) and judged by the same gate as the heavy verification steps (heavy_gate: kept
when it fits its share of the time left; unknown speed or no budget = as before). Whatever the speed, no round starts
when only the closing step fits in the caller's time budget (turn_deadline.py): the answer already written stays.
"""

from __future__ import annotations

FIX_ROUND_STEPS = 2              # an edit and a test run at least
MIN_ROUND_S = 15.0               # ... on any model: less than this before the closing step is not a round


def out_of_time(loop) -> str:
    """"" = one more round of the loop may start; else why not. Only a caller's time budget says no."""
    from engine.agents.strategy import turn_deadline

    limit = turn_deadline.limit(loop, float("inf"), least=MIN_ROUND_S)
    return turn_deadline.not_started("Fix round", loop) if limit.too_short else ""


def fix_round_late(loop) -> str:
    """"" = the fix round may start; else why it is skipped (for the card's skipped lines)."""
    from engine.agents.strategy import strategy_budget

    if late := out_of_time(loop):
        return late
    budget = strategy_budget.gate(loop)
    speeds = budget.speeds() if budget is not None else None
    if speeds is None:
        return ""
    return budget.heavy_gate("fix_round", FIX_ROUND_STEPS * speeds.step_s())
