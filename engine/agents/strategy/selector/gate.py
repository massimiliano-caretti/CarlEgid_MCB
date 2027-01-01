"""
The turn's strategy plan in a context variable, and the gate an extra agent asks before it starts (LAB-2).

delegate_task, delegate_parallel, arena (run) and team_task ask extra_agent_refusal(): "" = run as before, else the
reason the extra agent does not run, returned to the model as the tool's failure ("do the work yourself"). It refuses
only in the main agent of a coding turn with a plan: with lab.strategy_selector on, when the plan measured that the
agent's marginal gain does not pay its cost (scoring.pays) and the turn does not explore it; or when the lab's A/B
forces the arm "unused" (lab.strategy_force, plan.py; only scripts/eval/lab_ab.py's isolated engine sets it). The
selector itself never refuses team_task: it asks the user every time, his yes is his choice. Without a plan (the
switch off, the default), the cost is one context-variable read.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any

from engine.core.service_views import SettingsView

_PLAN: ContextVar[Any] = ContextVar("carlegid_strategy_plan", default=None)


def enabled(settings: Any) -> bool:
    """lab.strategy_selector (off by default)."""
    return bool(getattr(getattr(settings, "lab", None), "strategy_selector", False))


def current() -> Any:
    """The plan of the running turn (plan.TurnPlan), None outside a planned coding turn."""
    return _PLAN.get()


def install(plan: Any) -> Any:
    """The plan becomes the turn's (the token resets it)."""
    return _PLAN.set(plan)


def uninstall(token: Any) -> None:
    """Leaves the turn's scope. Never raises."""
    if token is None:
        return
    try:
        _PLAN.reset(token)
    except (ValueError, RuntimeError):            # another context (a resumed task): the task ends anyway
        _PLAN.set(None)


def extra_agent_refusal(context: Any, dimension: str) -> str:
    """Why the extra agent `dimension` (delegation | arena) does not run in this turn ("" = it runs)."""
    plan = _PLAN.get()
    if plan is None or getattr(context, "agent_label", None):
        return ""
    services: SettingsView | None = getattr(context, "services", None)   # a bare context (a test, a tool alone)
    forced = dimension in (getattr(plan, "forced", None) or {})
    if not forced and not enabled(getattr(services, "settings", None)):
        return ""
    verdict = plan.agents.get(dimension)
    if verdict is None or not verdict.blocked:
        return ""
    plan.note_refusal(dimension, verdict)
    if forced:
        return f"not started: {verdict.reason}. Do the work yourself with your own tools."
    return (f"not started: on this computer, the coding turns of {plan.model} measured {verdict.reason}. Do the work "
            "yourself with your own tools.")
