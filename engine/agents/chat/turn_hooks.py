"""
Message and turn hooks of a chat turn (engine/coding/workspace/project_hooks.py: prompt_submit, chat_start, turn_stop).

  at_turn_start   chat_start (first message of the chat, informational) then prompt_submit: a failing (or blocking,
                  or "continue": false) prompt_submit hook stops the turn before the model sees the message; returns
                  the reason. The hooks' JSON additionalContext lines go to `notes`: the loop adds them as step notes
  at_turn_stop    turn_stop after the final answer when the agent loop did not run them already (it runs them before
                  its final answer, where a "block" can make the turn go on: engine/agents/loop/tool_hooks.py)

Without hooks for these events nothing runs and nothing is emitted: the turn is unchanged. The hooks never see
the model's prompt; only their explicit additionalContext reaches it, appended as step notes.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from engine.core import stream_events
from engine.core.i18n import msg
from engine.core.service_views import ToolTurn

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

REPORT_STATUS_CHARS = 600                 # characters of a hook report shown in the status line


async def _run(services: ToolTurn, context: "ToolContext", event: str, env: dict | None,
               data: dict | None = None):
    from engine.coding.workspace.hook_events import EventResult, run_event
    from engine.coding.workspace.project_hooks import load_hooks

    try:
        hook_set = load_hooks(services, context)
        if hook_set is None or not hook_set.for_event(event):
            return EventResult()
        return await run_event(services, context, hook_set, event, env, data)
    except asyncio.CancelledError:
        raise
    except Exception as exc:                              # the hooks are a help: never break the turn
        logger.warning("%s hooks failed: %s", event, exc)
        return EventResult(report=f"[project hooks not run: {type(exc).__name__}: {exc}]")


async def at_turn_start(services: ToolTurn, context: "ToolContext", user_text: str, first_message: bool,
                        notes: list | None = None) -> str:
    """
    chat_start (first message only) and prompt_submit hooks; returns the reason the turn is stopped ("" = go on).
    notes: receives the additionalContext lines of the hooks (step notes of the turn).
    """
    from engine.coding.workspace.hook_events import prompt_env
    from engine.coding.workspace.project_hooks import CHAT_START, PROMPT_SUBMIT

    env = prompt_env(user_text)
    try:
        # A chat in worktree mode: the setup of the copy declared in CarlEgid.md, left pending when it started
        from engine.coding.workspace.copy_setup import run_pending_chat_setup
        await run_pending_chat_setup(services, context)
    except asyncio.CancelledError:
        raise
    except Exception as exc:                              # a help: never break the turn
        logger.warning("Setup of the chat worktree failed: %s", exc)
    if first_message:
        started = await _run(services, context, CHAT_START, env, {"source": "startup", "prompt": user_text})
        if started.report:
            await context.emit(stream_events.status(started.report[:REPORT_STATUS_CHARS]))
        if notes is not None:
            notes += started.context
    submitted = await _run(services, context, PROMPT_SUBMIT, env, {"prompt": user_text})
    if submitted.passed:
        if submitted.report:
            await context.emit(stream_events.status(submitted.report[:REPORT_STATUS_CHARS]))
        if notes is not None:
            notes += submitted.context
        return ""
    reason = submitted.stop or submitted.blocked or submitted.failure or submitted.report
    return msg("Message stopped by a prompt_submit hook:\n{report}", report=reason)


async def at_turn_stop(services: ToolTurn, context: "ToolContext", already_ran: bool = False) -> None:
    """turn_stop hooks after the final answer (unless the loop ran them): their report is shown, nothing changes."""
    from engine.coding.workspace.project_hooks import TURN_STOP

    if already_ran:
        return
    stopped = await _run(services, context, TURN_STOP, None, {"stop_hook_active": False})
    if stopped.report:
        await context.emit(stream_events.status(stopped.report[:REPORT_STATUS_CHARS]))
