"""
A review fix round that cannot fit the turn's time left is not started (P2-10, 2026-10-25). Measured: the final
review of a 300 s benchmark turn found something at 293 s and sent a fix round that the budget cut 7 s later,
discarding a passing fix's answer. The round is estimated as FIX_ROUND_STEPS steps of the turn's model at its measured
speed (strategy_budget.Speeds.step_s) and judged by the same gate as the heavy verification steps (heavy_gate: kept
when it fits its share of the time left; unknown speed or no budget = as before).
"""

from __future__ import annotations

FIX_ROUND_STEPS = 2              # an edit and a test run at least


def fix_round_late(loop) -> str:
    """"" = the fix round may start; else why it is skipped (for the card's skipped lines)."""
    from engine.agents.strategy import strategy_budget

    budget = strategy_budget.gate(loop)
    speeds = budget.speeds() if budget is not None else None
    if speeds is None:
        return ""
    return budget.heavy_gate("fix_round", FIX_ROUND_STEPS * speeds.step_s())
