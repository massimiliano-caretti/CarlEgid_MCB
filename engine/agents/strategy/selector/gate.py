"""
The turn's strategy plan in a context variable, and the gate an extra agent asks before it starts (LAB-2).

delegate_task, delegate_parallel and arena (run) ask extra_agent_refusal(): "" = run as before, else the reason the
extra agent does not run, returned to the model as the tool's failure ("do the work yourself"). It refuses only when
lab.strategy_selector is on, in the main agent of a coding turn whose plan measured that the agent's marginal gain does
not pay its cost (scoring.pays) and the turn does not explore it. team_task asks the user every time: his yes is his
choice, so it is measured and never refused here. Off, the cost is one attribute read.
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
    services: SettingsView | None = getattr(context, "services", None)   # a bare context (a test, a tool alone)
    if not enabled(getattr(services, "settings", None)) or getattr(context, "agent_label", None):
        return ""
    plan = _PLAN.get()
    verdict = plan.agents.get(dimension) if plan is not None else None
    if verdict is None or not verdict.blocked:
        return ""
    plan.note_refusal(dimension, verdict)
    return (f"not started: on this computer, the coding turns of {plan.model} measured {verdict.reason}. Do the work "
            "yourself with your own tools.")
