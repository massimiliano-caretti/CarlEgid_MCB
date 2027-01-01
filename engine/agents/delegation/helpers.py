"""
Nested delegation to declared helper agents, depth 1 (I190, D54; supersedes the "no nested delegation" clause of D50).

A domain agent lists the agents it may call in `DomainAgent.can_call` (e.g. biology -> bioinformatics; the science
agents -> julia). With agent.nested_delegation on, its run gets a delegate_task whose `agent` enum lists ONLY those
helpers (built per run, never visible to the main agent). The helper runs one level deeper (ToolContext.delegation_depth
2) and never gets delegation tools itself; its steps come from the caller's remaining budget and are charged back to
the caller (AgentLoop.external_steps), so the turn's time and context ceilings hold. The owner's
agent.domain_agents_disabled and the network-user rules still apply to the helper; Julia is offered only when the
user's Julia is found; the agent that delegated THIS run is never one of its helpers (no A -> B -> A). Which helper a
run's task belongs to, and the budget of helper calls per run, are the Agent Gate's (engine/domains/framework/agent_gate.py
open_run, helper_refusal). Off = the domain agents' runs are byte-identical to before (no delegation tool at all).
"""

from __future__ import annotations

import copy
import logging
from typing import Any

logger = logging.getLogger(__name__)

MAX_DEPTH = 1                                    # a delegated agent may delegate once more; its helpers never
NOT_HELPERS = frozenset({"explorer"})            # the explorer is the main agent's explore tool, not a specialist (D49)
HELPER_DESCRIPTION = (
    "Hands a self-contained part of YOUR task to a helper agent ({names}) that computes it with its own tools and "
    "returns a report. Use it only for what your own tools cannot do; its steps count against your budget."
)


def helper_problems(agents: list) -> list[str]:
    """Problems of the can_call declarations of a set of agents ([] = valid): unknown names, self, cycles."""
    from engine.agents.specialists.specialists import SPECIALISTS

    names = {agent.name for agent in agents}
    calls = {agent.name: tuple(getattr(agent, "can_call", ()) or ()) for agent in agents}
    problems = []
    for name, helpers in calls.items():
        for helper in helpers:
            if helper == name:
                problems.append(f"{name} lists itself in can_call")
            elif helper in NOT_HELPERS or (helper not in names and helper not in SPECIALISTS):
                problems.append(f"{name}: unknown helper {helper!r}")
            elif name in calls.get(helper, ()):
                problems.append(f"{name} and {helper} call each other")
    return problems


def _julia_found(settings: Any) -> bool:
    try:
        from engine.domains.computing.julia.runtime import find_julia
        return bool(find_julia(settings))
    except Exception:
        return False


def helpers_for(agent: Any, context: Any) -> list[str]:
    """The helpers a run of `agent` started from `context` may call ([] = no delegation tool in its run)."""
    from engine.agents.delegation.options import nested_enabled
    from engine.domains.framework import registry
    from engine.agents.specialists.specialists import SPECIALISTS

    services = getattr(context, "services", None)
    settings = getattr(services, "settings", None)
    declared = tuple(getattr(agent, "can_call", ()) or ())
    if not declared or not nested_enabled(settings) or int(getattr(context, "delegation_depth", 0) or 0) >= MAX_DEPTH:
        return []
    restricted = bool(getattr(context, "restricted", False))
    user_id = getattr(context, "user_id", None)
    caller = str(getattr(context, "agent_label", "") or "")       # the agent whose run delegates this one
    allowed = []
    for name in declared:
        if name == agent.name or name in NOT_HELPERS or (caller and name == caller):
            continue
        helper = registry.get(name)
        if helper is not None:
            if not registry.usable(helper, settings, restricted, user_id):
                continue
            if name == "julia" and not _julia_found(settings):
                continue
        elif name not in SPECIALISTS:
            continue
        allowed.append(name)
    return allowed


def helper_tool(names: list[str]) -> Any:
    """A delegate_task for one run whose enum lists only these helpers (no isolated work: the caller owns the tree)."""
    from engine.tools.orchestration.delegation import DelegateTaskTool

    tool = DelegateTaskTool()
    schema = copy.deepcopy(DelegateTaskTool.input_schema)
    schema["properties"]["agent"] = {"type": "string", "enum": list(names)}   # fixed for the agent's runs
    schema["properties"].pop("isolated", None)
    tool.input_schema = schema
    tool.description = HELPER_DESCRIPTION.format(names=", ".join(names))
    return tool


def helper_allowed(context: Any, agent: str) -> bool:
    """A delegation from a delegated agent's run goes only to its declared helpers."""
    depth = int(getattr(context, "delegation_depth", 0) or 0)
    if depth == 0:
        return True
    return depth <= MAX_DEPTH and agent in tuple(getattr(context, "delegation_helpers", ()) or ())


def remaining_steps(parent_loop: Any) -> int | None:
    """
    Steps the caller has left for a helper (None = no caller loop). 0 when the caller's budget is spent: a new helper
    call is then refused (budget_refusal), never granted one more step beyond the declared limit.
    """
    if parent_loop is None:
        return None
    config = getattr(parent_loop, "_config", None)
    total = int(getattr(config, "max_steps", 0) or 0)
    used = int(getattr(parent_loop, "steps", 0) or 0) + int(getattr(parent_loop, "external_steps", 0) or 0)
    return max(0, total - used)


def budget_refusal(context: Any, agent: str) -> str:
    """Why a helper call cannot start: the caller's step budget is spent ("" = steps are left, or no caller loop)."""
    if remaining_steps(getattr(context, "delegation_loop", None)) == 0:
        return (f"{agent}: your step budget is used up (your own steps plus your helpers' steps reached the limit of "
                "this run): no helper can start. Finish with what you have")
    return ""


def repeat_refusal(context: Any, agent: str) -> str:
    """Why this agent is not asked again in a chat turn: it came back incomplete or not accepted ("" = it may run).
    The main run then closes with what it has (engine/agents/loop/chat_budget.py)."""
    from engine.agents.delegation.outcome import FINISHED, STEP_LIMIT, STUCK, TIME_LIMIT

    turn = getattr(context, "delegation", None)
    if getattr(turn, "chat_turn", False) is not True or int(getattr(context, "delegation_depth", 0) or 0):
        return ""
    failed = {str(o.get("agent")) for o in turn.outcomes if o.get("status") in (STEP_LIMIT, STUCK, TIME_LIMIT)
              or (o.get("status") == FINISHED and o.get("accepted") is False)}
    if not failed:
        return ""
    from engine.agents.specialists.specialist_runner import near_agent

    if agent not in failed and near_agent(agent, context) not in failed:
        return ""
    turn.must_answer = True
    return (f"{agent} already came back without a complete result in this turn and is not asked again: answer the user "
            "now with what you have and say plainly what is missing")


def charge(parent_loop: Any, steps: int) -> None:
    """The helper's steps count against the caller's budget."""
    if parent_loop is not None and steps > 0:
        parent_loop.external_steps = int(getattr(parent_loop, "external_steps", 0) or 0) + int(steps)
