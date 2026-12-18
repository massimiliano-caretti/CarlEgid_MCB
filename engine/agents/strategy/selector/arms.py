"""
The strategies the selector chooses (dimensions), their arms, and the arms a finished coding turn ran with.

Measurement only, on every coding turn whatever lab.strategy_selector says: finalize marks the route, the search and
heavy mode (mark_turn, a run part), and the end of the turn adds the harness profile and the extra agents the model
called (turn_arms). The entry of data/solution_costs.json keeps them (engine/agents/runs/solution_cost.py), so the
selector has data the day it is switched on.

  route       normal | deep: an automatic effort estimated "normal" and kept, or raised to deep by the selector;
              estimated_<effort> (the estimate said otherwise) and explicit (the user chose) are never compared
  harness     full | lean (engine/agents/strategy/harness_profile.py)
  search      none | best_of_n | tree_search: the extra attempts after the turn (best_of_n.py, tree_search.py)
  heavy       on | off: the judged final answer (heavy_mode.py, only at an effort the user chose)
  delegation  used | unused: delegate_task / delegate_parallel called by the model
  team        used | unused: team_task (asks the user every time: measured, never gated)
  arena       used | unused: arena called by the model
  plan        direct | plan_first: no file written before update_todos holds the plan (the plan gate of
              engine/coding/strategies/procedure_gates.py, in the turn itself: no extra model call) or the edits
              straight away; explicit = the user chose plan mode (the "Plan first" switch, an approved plan), never
              compared. The procedure gates mark it on the loop (plan_arm), what the turn really ran with
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

PART = "strategy_arms"

ROUTE, HARNESS, SEARCH, HEAVY = "route", "harness", "search", "heavy"
DELEGATION, TEAM, ARENA = "delegation", "team", "arena"
PLAN = "plan"
DIRECT, PLAN_FIRST = "direct", "plan_first"
NORMAL, DEEP, EXPLICIT = "normal", "deep", "explicit"
FULL, LEAN = "full", "lean"                                   # engine/agents/strategy/harness_profile.py
NONE, BEST_OF_N, TREE_SEARCH = "none", "best_of_n", "tree_search"
ON, OFF = "on", "off"
USED, UNUSED = "used", "unused"

# The extra agents: the tool names of each (the loop's tool log)
AGENT_TOOLS: dict[str, tuple[str, ...]] = {DELEGATION: ("delegate_task", "delegate_parallel"), TEAM: ("team_task",),
                                           ARENA: ("arena",)}
# The arms each dimension compares (an arm outside these is recorded and never scored)
COMPARED: dict[str, tuple[str, ...]] = {ROUTE: (NORMAL, DEEP), HARNESS: (FULL, LEAN),
                                        SEARCH: (NONE, BEST_OF_N, TREE_SEARCH), HEAVY: (OFF, ON),
                                        DELEGATION: (UNUSED, USED), TEAM: (UNUSED, USED), ARENA: (UNUSED, USED),
                                        PLAN: (DIRECT, PLAN_FIRST)}


def route_arm(decision: Any, effort: str) -> str:
    """The route arm of a turn: its automatic estimate (None = the user chose the effort) and the effort it ran at."""
    estimated = str(getattr(decision, "effort", "") or "")
    if not estimated:
        return EXPLICIT
    if estimated == NORMAL and effort in (NORMAL, DEEP):
        return effort
    return f"estimated_{estimated}"


def plan_arm(*, user_plan: bool, planned: bool) -> str:
    """The plan arm of a coding turn: the user's plan mode, else the plan gate applied or not."""
    return EXPLICIT if user_plan else PLAN_FIRST if planned else DIRECT


def mark_turn(recorder: Any, *, route: str, search: str, heavy: bool) -> None:
    """finalize: what the turn ran with (a run part read at the end of the turn). Never raises."""
    try:
        recorder.set_part(PART, {ROUTE: route, SEARCH: search, HEAVY: ON if heavy else OFF})
    except Exception as exc:
        logger.debug("Strategy arms not marked: %s", exc)


def agents_used(loop: Any) -> dict[str, str]:
    """used | unused per extra agent, from the loop's tool log ((name, ok) pairs)."""
    names = {name for name, _ in (getattr(loop, "tool_log", None) or [])}
    return {dimension: USED if names.intersection(tools) else UNUSED for dimension, tools in AGENT_TOOLS.items()}


def turn_arms(recorder: Any, loop: Any, profile: str) -> dict[str, str]:
    """Every arm of a finished coding turn: the finalize part, the harness profile, the extra agents and the plan."""
    part = recorder.part(PART) if recorder is not None and hasattr(recorder, "part") else None
    arms = {key: str(value) for key, value in (part or {}).items() if isinstance(value, str)}
    arms[HARNESS] = profile or FULL
    arms.update(agents_used(loop))
    plan = getattr(loop, "plan_arm", None)
    if isinstance(plan, str) and plan:
        arms[PLAN] = plan
    return arms
