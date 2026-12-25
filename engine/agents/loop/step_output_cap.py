"""
The output of one step under a real deadline (agent.step_output_cap: off | auto | on, auto = small models).

Night trial 2026-12-20 (docs/research/2026-12-21-ca0-new3arm-forensics.md), v2/18 on qwen3.5:9b: the fourth step wrote
7,833 tokens in 4 min 20 s (the Ollama journal: n_tokens 10,104 -> 17,937 at ~29 tokens/s) and the 300 s budget ended
inside it. Ollama does not stream the body of a tool call, so the loop saw 38 tokens and nothing to judge; the steps
send no num_predict (reply reserve, engine/llm/context/context_builder/reserve.py), so nothing stopped it.

When the turn has the caller's real time budget (TurnBudget with budget_source "request": the bench, an automation,
a delegated run with a deadline), one step may write at most `agent.step_output_time_share` of the time left, at the
turn's measured writing speed:

    num_predict <= max(FLOOR_TOKENS, seconds left x share x tokens per second), and never more than the seconds left
                   (but the turn's last moment, turn_deadline.last_s) allow at that speed: with 10 s left the floor
                   of 1,024 tokens was a step of 34 s. A call that fits the time left is never cut by the floor.

A step cut there ends with done_reason "length": its tool calls are not run and the model is told to repeat them smaller
(robustness._reject_truncated_calls); the boost of that path is bounded by the same cap. No deadline, no measured speed,
or a smaller num_predict already set: the options are unchanged. Replayed on the 155 recorded steps of the trial with
the default share 0.6: no completed step would have been cut (the closest, v2/13's 4,622-token test file at 290 s left,
used 80% of its cap; at share 0.5 it used 96%, too close), and v2/18's step would have stopped after ~4,900 tokens
(~170 s) with ~95 s of the budget left.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_SHARE = 0.6               # agent.step_output_time_share: the most of the time left one step may write
FLOOR_TOKENS = 1024               # never below: a short edit or a final answer still fits
MIN_MEASURED_TOKENS = 200         # the turn's own speed counts from this many written tokens
LEAST_TOKENS = 64                 # a limit always lets the model write something


def _agent(loop: Any) -> Any:
    return getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)


def enabled(loop: Any) -> bool:
    """agent.step_output_cap for the turn's model (auto = small models); never raises."""
    try:
        from engine.llm.catalogue.model_profile import on_for_size
        return on_for_size(_agent(loop), "step_output_cap", getattr(getattr(loop, "_config", None), "model", None))
    except Exception:
        return False


def deadline_left(loop: Any) -> float | None:
    """Seconds left of the caller's real time budget (None = no deadline)."""
    from engine.agents.strategy import turn_deadline

    return turn_deadline.left(loop)


def writing_speed(loop: Any) -> float | None:
    """Tokens per second the model writes: this turn's own measure, else the stored one of the model (None = unknown)."""
    written, seconds = int(getattr(loop, "output_tokens", 0) or 0), float(getattr(loop, "eval_seconds", 0.0) or 0.0)
    if written >= MIN_MEASURED_TOKENS and seconds > 0:
        return written / seconds
    budget = getattr(loop, "strategy_budget", None)
    try:
        speeds = budget.speeds() if budget is not None else None
        rate = float(getattr(speeds, "gen_tps", 0) or 0)
    except Exception:
        rate = 0.0
    return rate if rate > 0 else None


def limit(left_s: float, tokens_per_s: float, share: float = DEFAULT_SHARE, last_s: float = 0.0) -> int:
    """The most tokens one step may write with left_s seconds left (last_s of them kept) at tokens_per_s."""
    wanted = max(FLOOR_TOKENS, int(max(0.0, left_s) * max(0.0, share) * tokens_per_s))
    return max(LEAST_TOKENS, min(wanted, int(max(0.0, left_s - last_s) * tokens_per_s)))


def current_limit(loop: Any, share: float) -> tuple[int, float, float] | None:
    """(the next step's limit, seconds left, tokens per second); None without a deadline or a measured speed."""
    from engine.agents.strategy import turn_deadline

    left = deadline_left(loop)
    rate = writing_speed(loop) if left is not None else None
    if left is None or rate is None:
        return None
    return limit(left, rate, share, turn_deadline.last_s(turn_deadline.budget_of(loop))), left, rate


def apply(loop: Any, options: dict) -> dict:
    """The options of the next step with the cap (a copy), or the same options when it does not apply."""
    if not enabled(loop):
        return options
    if deadline_left(loop) is None:
        return options
    try:
        share = float(getattr(_agent(loop), "step_output_time_share", DEFAULT_SHARE))
    except (TypeError, ValueError):
        share = DEFAULT_SHARE
    if share <= 0:
        return options
    found = current_limit(loop, share)
    if found is None:
        return options
    cap, left, rate = found
    current = options.get("num_predict")
    if isinstance(current, int) and 0 < current <= cap:
        return options
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        try:
            trace.event("step_output_cap", f"num_predict {cap}: {round(left)} s left x {share:g} x "
                                           f"{rate:.1f} tokens/s", problem=False, cap=cap)
        except Exception as exc:
            logger.debug("Step output cap not traced: %s", exc)
    return {**options, "num_predict": cap}


__all__ = ["DEFAULT_SHARE", "FLOOR_TOKENS", "apply", "current_limit", "deadline_left", "enabled", "limit", "writing_speed"]
