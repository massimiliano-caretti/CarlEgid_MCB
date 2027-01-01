"""
Near variants of the examples (agent.near_variant_checks: off | auto = small models | on; OFF until a GPU run).

Coding failures of 2026-12-23/24 (docs/research/2026-12-24-coding-failure-analysis.md, "visible tests green, hidden
test fails", 5 of 48): the model makes the visible example pass and inputs of the same class stay wrong. Every recorded
fix of the text task mapped exactly the three special letters of the visible test. At the end of the turn the changed
functions are run on close neighbours of the examples they already have (request, tests), before and after the turn,
and what stands out is told to the model ONCE. No model call, no expected value made up.

  examples.py        the calls of the request and of the tests, with their stated result (ast, plain values only)
  values.py          source text <-> value <-> the probe script's JSON spec; variant_script.py rebuilds dates, decimals
  letters.py         other letters of the example's Unicode class, and the fate of a letter in the result
  neighbours.py      n-1, n+1, 0, empty, one item, one more, other order, other month ends
  judge.py           the relations that make a variant worth a line, and what is left out because correct code does it
  run.py             targets, one sandboxed run (the runtime probes' script and rules), observations, note

What the other checks do not see: property_checks needs a property stated in words ("sorted", "never raises");
kept_behaviour_check needs a request that keeps the results; the edge cases of the probes report crashes on inputs made
from the types, with no example to compare with. A wrong VALUE on a neighbour of the example is seen by none of them.

    note = await end_note(loop, session, changes)       # assist/loop_hooks.turn_end_gate: [] or one blocking note
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SETTING = "near_variant_checks"
MAX_RUNS = 2                             # per turn: again after new edits, as long as nothing was said
ACT_S = 45.0                             # the model needs this much after the check to fix, test and answer


def active(loop: Any) -> bool:
    """The setting is on for the turn's model, on a verified turn that may run code. Never raises."""
    try:
        from engine.llm.catalogue.model_profile import on_for_size
        agent = getattr(getattr(loop._services, "settings", None), "agent", None)
        if not on_for_size(agent, SETTING, getattr(loop._config, "model", None), default="off"):
            return False
        return bool(loop._ctx.computer_access) and \
            getattr(loop._ctx, "verification_level", "standard") in ("standard", "thorough")
    except Exception as exc:                              # a help: the turn as before
        logger.debug("near_variant_checks not evaluated: %s", exc)
        return False


def enough_time(loop: Any) -> bool:
    """The check and one fix after it fit before the closing answer (True without a deadline)."""
    from engine.agents.strategy import turn_deadline
    from engine.coding.assist.probes.near_variants.run import BUDGET_S, START_S
    return not turn_deadline.limit(loop, BUDGET_S + START_S + ACT_S, least=BUDGET_S + START_S + ACT_S).too_short


async def end_note(loop: Any, session: Any, changes: list[tuple[Path, str | None]]) -> list[str]:
    """[note] when a near variant stands out, once per turn; [] otherwise. Never raises."""
    state = loop.__dict__.setdefault("_near_variants", {"runs": 0, "said": False})
    if state["said"] or state["runs"] >= MAX_RUNS or session.root is None or not active(loop):
        return []
    try:
        if not any(Path(path).suffix == ".py" for path, _old in changes) or not enough_time(loop):
            return []
        from engine.coding.assist.probes.near_variants.run import check
        from engine.coding.verification.request_checks import request_of
        state["runs"] += 1
        report = await check(loop._ctx, session.root, changes, request_of(loop))
        loop._trace.event("near_variants", report.not_run or f"{report.calls} calls on {len(report.functions)} "
                          f"function(s), {len(report.observations)} to tell", problem=False)
        note = report.note()
        state["said"] = bool(note)
        return [note] if note else []
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Near-variant check not run: %s", exc, exc_info=True)
        return []


__all__ = ["active", "end_note", "enough_time"]
