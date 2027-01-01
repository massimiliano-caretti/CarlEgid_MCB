"""
"Try N approaches" from the composer: the request runs as an Arena instead of a normal turn.

Before, the arena started only when the model chose the `arena` tool (phrases like "try several approaches"). With the
composer control the user asks for it explicitly: ChatTurnRequest.arena_attempts = N (2-4). The chat runner calls
run_if_requested() once its turn slot is taken (the attempts use the GPU like any turn):

  1. the user message is saved as usual;
  2. the conditions are checked: an open code project, computer access (not a network user, not turned off by the
     project's preset), the project's toolbox allowing the arena, a model with tools; when one is missing the reason is
     shown and the request runs as a normal turn (nothing is lost);
  3. engine/agents/arena_runner.run_arena runs the N attempts one after another, each in its own isolated copy of the
     project (worktree), scores them (tests, lint, diff size, judge, cross tests, automatic pick);
  4. the answer is the Arena card (time, tests, diff of every attempt, the winner marked) plus a one-line summary.
     NOTHING is applied: the user applies an attempt from the card, after the usual permission dialog and with a
     restore point (routes_arena.py).

arena_attempts 0 (the default, and every client that does not send it): this module does nothing.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from engine.core import stream_events
from engine.core.i18n import msg

logger = logging.getLogger(__name__)


def requested_attempts(request: Any) -> int:
    """Attempts asked from the composer (0 = no arena); clamped to the arena's range."""
    try:
        value = int(getattr(request, "arena_attempts", 0) or 0)
    except (TypeError, ValueError):
        return 0
    if value < 2:
        return 0
    from engine.agents.specialists.arena_runner import clamp_attempts
    return clamp_attempts(value)


async def _model_name(runner, request) -> str | None:
    """The model of the attempts: the one chosen in the chat, or the agent model for "auto"; it must use tools."""
    services = runner._services
    name = request.model if request.model and request.model != "auto" else None
    if name is None:
        router = getattr(services, "router", None)
        name = getattr(router, "agent_model", None) or services.settings.ollama.default_model
    model = await services.models.get(name)
    return model.name if model is not None and getattr(model, "has_tools", False) else None


def summary_line(record, elapsed_s: float) -> str:
    """Model-facing record of the arena in the chat (plain English, like the tool results): what to pick from."""
    best = next((a for a in record.attempts if a.number == (record.auto_pick or 0)), None) or \
        (record.ranking()[0] if record.attempts else None)
    if record.status != "ready" or best is None:
        return (f"[Arena] {len(record.attempts)} approaches were tried in isolated copies of the project "
                f"({elapsed_s:.0f} s); no attempt produced usable changes. The project is unchanged.")
    from engine.coding.strategies.arena import tests_words
    tests = tests_words(best, compact=True)
    problem = record.not_eligible(best)
    label = (f"No attempt passed the mandatory checks, so none is validated; the closest, attempt {best.number}, is "
             f"partial and not verified ({problem}; " if problem else f"Best: attempt {best.number} (")
    return (f"[Arena] {len(record.attempts)} approaches were tried in isolated copies of the project "
            f"({elapsed_s:.0f} s). {label}score {best.score:.0f}, {tests}, {best.diff_lines} diff "
            f"lines). Nothing is applied until the user picks an attempt on the Arena card.")


async def run_if_requested(runner, request, conversation: dict, emit) -> bool:
    """Runs the turn as an arena when the composer asked for it; False = run the normal turn (nothing was saved)."""
    attempts = requested_attempts(request)
    if not attempts or request.regenerate or request.edit_message_id or request.resume:
        return False
    services = runner._services
    conversation_id = conversation["id"]
    from engine.agents.tool_choice import toolbox

    policy = toolbox.policy_for_conversation(services, conversation)
    project_root = None if request.restricted else runner._code_folder(conversation)
    arena_tool = services.tools.get("arena")
    reason = None
    from engine.core.platform import agents_block

    if agents_block.blocked_for(request.user_id):           # the Agents button is red: no attempts (sub-agents)
        reason = msg("Agents are blocked (the red Agents button): answering normally")
    elif request.restricted or not request.computer_access or toolbox.blocks(policy, "computer_access"):
        reason = msg("Try N approaches needs computer access: answering normally")
    elif project_root is None:
        reason = msg("Try N approaches needs an open code project: answering normally")
    elif arena_tool is None or (policy is not None and policy.refusal(arena_tool)):
        reason = msg("The project's tools do not include the arena: answering normally")
    model_name = None if reason else await _model_name(runner, request)
    if not reason and model_name is None:
        reason = msg("No model with tools for the attempts: answering normally")
    if reason:
        await emit(stream_events.status(reason))
        return False

    from engine.agents.specialists.arena_runner import run_arena
    from engine.coding.strategies.arena import arena_card
    from engine.tools.framework.base import ToolContext

    user_text = runner._record_user_message(request, conversation_id)
    await emit(stream_events.history(services.conversations.list_messages(conversation_id), full=False))
    context = ToolContext(conversation_id=conversation_id, model_name=model_name, services=services, emit=emit,
                          computer_access=True, user_id=request.user_id, restricted=False, project_root=project_root)
    context.language = request.language or ""
    await emit(stream_events.status(msg("Arena: preparing {count} isolated copies of the project", count=attempts)))
    started = time.monotonic()
    record = await run_arena(context, user_text, attempts)
    elapsed = time.monotonic() - started
    card = arena_card(record)
    message = services.conversations.add_message(conversation_id, "assistant", summary_line(record, elapsed),
                                                 attachments=[card], model=model_name)
    await emit(stream_events.attachment(card))
    await emit(stream_events.message_end(message))
    logger.info("Arena from the composer: %s attempts, %s, %.0f s", attempts, record.status, elapsed)
    return True
