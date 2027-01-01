"""
Thinking on the delegation step (agent.delegation_step_thinking, OFF by default until its A/B).

The step in which the model must hand the task to an agent is a DECISION step (which agent, with what task): the kind
of step adaptive thinking turns thinking on for in coding turns (engine/agents/loop/adaptive_thinking.py). In
conversation turns thinking is off at normal effort, and the small models that fail the hand-off narrate the
delegation ("Delega in corso...") instead of calling delegate_task. With the setting on, the FIRST step of a turn
gets think=True when:

  - the user's message explicitly asks for an agent (harness_delegation.explicit_request: "usa l'agente di
    matematica", "ask the physics agent", "@physics"), or
  - the Agent Gate decided tier A for the turn (DelegationTurn.gate_tier == "A"),

and the model supports thinking (Ollama's capability, model_families.thinking_supported). That step only: the later
steps keep the turn's own decisions. Never in a delegated run (the sub-agent has no agent to choose), never with the
fast effort (the user's choice wins, as in adaptive thinking), never when delegate_task is not offered to the turn,
never on a model without the capability.

Prompt-cache contract: think is a request option, not prompt text. The messages of the step are byte-identical with
the setting on or off (adaptive_thinking.py explains why the cached prefix survives a switch of the flag).
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

TOOL = "delegate_task"
TIER_A = "A"
REASON_REQUEST = "the user asked for an agent"
REASON_GATE = "agent gate tier A"


def enabled(settings: Any) -> bool:
    value = getattr(getattr(settings, "agent", None), "delegation_step_thinking", False)
    if isinstance(value, str):
        return value.strip().lower() in ("true", "on", "yes", "1")
    return bool(value)


def _known_names(loop: Any) -> frozenset[str]:
    """The agents the user may name: those the Agent Gate offered to the turn and every agent usable in the turn."""
    from engine.agents.loop.capability_check import known_agents
    from engine.domains.framework.agent_gate import offers_of

    names = set(offers_of(loop, include_builtin=True))
    try:
        names.update(name for name, _ in known_agents(loop))
    except Exception as exc:                     # a help: never a reason to fail the turn
        logger.debug("Agents not read for the delegation-step thinking: %s", exc)
    return frozenset(names)


def wanted(loop: Any, first_step: bool) -> str:
    """The reason to think on this step ("" = none): see the module docstring."""
    if not first_step or not enabled(getattr(loop._services, "settings", None)):
        return ""
    ctx = loop._ctx
    if getattr(ctx, "delegation_depth", 0) or str(getattr(ctx, "effort", "normal") or "normal") == "fast":
        return ""
    if TOOL not in (getattr(loop, "_tools", {}) or {}):
        return ""
    turn = getattr(ctx, "delegation", None)
    if str(getattr(turn, "gate_tier", "") or "").upper() == TIER_A:
        return REASON_GATE
    text = str(getattr(loop, "echo_request", "") or getattr(loop, "_request_text", "") or "")
    if not text.strip():
        return ""
    from engine.agents.loop.harness_delegation import explicit_request

    return REASON_REQUEST if explicit_request(text, _known_names(loop)) else ""
