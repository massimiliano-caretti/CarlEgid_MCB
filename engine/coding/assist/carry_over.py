"""
Escalation carry-over (agent.escalation_carry_over): a chat whose earlier coding turn was handed to a bigger model
starts its next turns on that model for 3 h (escalation.remember_escalation / carried_model), when it is still
installed and can run here; otherwise the remembered model is forgotten and the turn goes on as chosen.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from engine.coding.assist import loop_hooks
from engine.coding.assist.escalation import CARRIED_REASON, carried_model, carry_over_on, forget_escalation
from engine.coding.assist.model_profile import setting

if TYPE_CHECKING:
    from engine.agents.loop.agent_loop import AgentLoop

logger = logging.getLogger(__name__)


async def resume_escalation(loop: "AgentLoop") -> None:
    """
    Before the first step of a coding turn: the chat's earlier turn was handed to a bigger model, so this one starts
    on it (escalation.carried_model) when it can still run here; otherwise the turn goes on as chosen.
    """
    try:
        await _resume(loop)
    except Exception as exc:                     # a help: the turn goes on with the chosen model
        logger.warning("Carried escalation not applied: %s", exc)


async def _resume(loop: "AgentLoop") -> None:
    session = loop.assist
    if session is None or getattr(session, "carry_checked", False):
        return
    session.carry_checked = True
    state = session.escalation
    if not carry_over_on(session.settings) or not state.enabled or state.escalated:
        return
    conversation_id = getattr(loop._ctx, "conversation_id", "") or ""
    name = carried_model(conversation_id, loop._config.model.name)
    if not name:
        return
    services = loop._services
    try:
        installed = await services.models.list_models()
    except Exception as exc:
        logger.warning("Carried escalation: models not listed: %s", exc)
        return
    target = next((model for model in installed if getattr(model, "name", "") == name), None)
    allow_offload = bool(setting(session.settings, "escalation_allow_offload", True))
    if target is None or not await loop_hooks._can_run(services, target, allow_offload):
        forget_escalation(conversation_id)
        return
    state.reason = CARRIED_REASON.format(model=name)
    await loop.switch_model(target, state.reason)
    state.mark_escalated(target.name)
    session.use_model(target)
