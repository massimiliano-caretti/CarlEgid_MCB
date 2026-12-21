"""
Phase 6 of a chat turn: how it ended and the cleanup (engine/agents/chat/turn_phases/).

interrupted / failed record a stop (the user's, or the engine shutting down) or an error and tell the client;
cleanup ALWAYS runs, whatever phase the turn stopped in: the desktop's claim first (DESK: another chat may take the
desktop), the delegation record, the run's end, the model ticket, the turn outcome, the turn slot and the residency, the
usage, the workflow example of a verified coding turn, the strategy overrides' end, and the final "done" event.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from typing import TYPE_CHECKING

from engine.agents.away import turn as away_turn
from engine.agents.runs import task_store as runs, turn_cost
from engine.agents.chat import failure_note
from engine.agents.strategy import strategy_overrides
from engine.agents.tool_choice import workflow_examples
from engine.agents.chat.turn_phases.state import TurnState
from engine.core import stream_events
from engine.core.i18n import msg
from engine.agents.loop.remote_gate import RemoteModelRefused
from engine.llm.backends.interruptions import OllamaError
from engine.llm.backends.ollama_client import ContextOverflowError

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner

logger = logging.getLogger("engine.agents.chat.runner")       # the turn's own log lines keep their logger name


async def interrupted(runner: "ChatRunner", turn: TurnState) -> None:
    """The turn was cancelled: by the user (Stop) or by the engine shutting down (resumable at the next start)."""
    logger.info("Turn interrupted by the user (%s)", turn.conversation_id)
    turn.run_status = runs.INTERRUPTED if runner._shutting_down else runs.USER_STOP
    current = asyncio.current_task()
    if current is not None:
        runner._interrupted_turns.add(current)
    await turn.emit(stream_events.status(msg("Answer interrupted")))


async def failed(turn: TurnState, exc: Exception) -> None:
    """The turn raised: a context overflow (nothing was sent) or any other error. Both leave a message (failure_note)."""
    if isinstance(exc, RemoteModelRefused) or (isinstance(exc, OllamaError) and getattr(exc, "text", None)
                                               and not isinstance(exc, ContextOverflowError)):
        # Nothing was sent to a remote model (the chat's privacy rules), or the remote endpoint failed: its own text
        logger.warning("Turn stopped: %s", exc)
        turn.run_status, turn.run_detail, turn.run_error = runs.ERROR, f"{type(exc).__name__}: {exc}", exc
        await failure_note.store(turn, exc)
        await turn.emit(stream_events.error(exc.text))
        return
    if isinstance(exc, ContextOverflowError):
        # Nothing was sent (Ollama would have cut the start of the prompt): what is too large and what to do
        logger.warning("Turn stopped before sending: %s", exc)
        turn.run_status, turn.run_detail, turn.run_error = runs.ERROR, f"{type(exc).__name__}: {exc}", exc
        await failure_note.store(turn, exc)
        await turn.emit(stream_events.error(exc.text))
        return
    logger.exception("Error during the turn")
    turn.run_status, turn.run_detail, turn.run_error = runs.ERROR, f"{type(exc).__name__}: {exc}", exc
    await failure_note.store(turn, exc)
    await turn.emit(stream_events.error(f"{type(exc).__name__}: {exc}"))


async def cleanup(runner: "ChatRunner", turn: TurnState) -> None:
    services, request, conversation_id, residency = turn.services, turn.request, turn.conversation_id, turn.residency
    desktop = sys.modules.get("engine.tools.desktop.session")    # DESK: loaded only once a chat used the desktop
    if desktop is not None:
        try:
            desktop.turn_ended(conversation_id)        # the claim released: another chat may take the desktop
        except Exception:                              # never keeps the rest of the cleanup from running
            logger.exception("The desktop claim of %s was not released", conversation_id)
    if sys.modules.get("engine.tools.desktop.app_context") is not None:   # DESK-13: a chip-on chat's turn ran
        try:
            from engine.tools.desktop import note_commands
            await note_commands.after_turn(turn)       # its tokens for the chat's limit, a note the model proposed
        except Exception:
            logger.exception("The desktop notes of %s were not updated", conversation_id)
    runner._record_delegation(request, turn.recorder, turn.delegation_turn, conversation_id)
    await turn_cost.close(turn)                      # the checks' cost, in the run record before it ends
    runner._finish_run(turn.recorder, turn.loop, turn.run_status, turn.run_detail, turn.run_error)
    await runner._release_model(turn.model_ticket)
    if turn.slot_cap_token is not None:                   # 3a: the light slot's context cap ends with the turn
        from engine.llm.residency import parallel_slot
        parallel_slot.uncap_turn(turn.slot_cap_token)
        turn.slot_cap_token = None
    if turn.cpu_lane:                                    # 3a: the lane's model back to the GPU planning
        from engine.llm.residency import cpu_lane
        cpu_lane.release(turn.model.name)
    await runner._record_turn_outcome(request, turn.recorder, turn.loop, turn.run_status)   # model x task table, labels
    if turn.slot_taken and turn.model and turn.transcript is not None:
        runner._keep_window(turn.conversation_id, turn.model.name)
    if turn.slot_taken:
        runner._turn_slots.release()
        if residency:
            residency.turn_finished(turn.chat_model)
        planner_turn_end = getattr(services.memory_planner, "turn_closed", None)
        if planner_turn_end is not None:
            planner_turn_end(id(turn))                # the identity prepare opened it with (review 2026-10-29)
    runner._record_usage(request, conversation_id, turn.model, turn.loop, turn.coding_task, turn.started_at,
                         time.monotonic() - turn.started_clock)
    if turn.coding_task and workflow_examples.enabled(services.settings):
        # A coding turn that passed its verification: its compact workflow for similar requests later
        await workflow_examples.record_turn(services, runner.task_store, turn.recorder, request, turn.conversation,
                                            turn.coding_task, getattr(turn.model, "name", ""), turn.user_text,
                                            emit=turn.emit)
    strategy_overrides.end_turn(turn.turn_strategies)
    if turn.strategy_plan is not None:                            # LAB-2: the plan leaves the turn's scope
        from engine.agents.strategy.selector import plan as selector_plan
        selector_plan.end_turn(turn.strategy_plan)
    if request.mcp_servers:                               # a script's request servers leave the bridge (mcp_chat.py)
        from engine.integrations.mcp_chat import release as release_chat_servers
        await release_chat_servers(services, conversation_id)
    away_turn.notify(services, request, conversation_id)  # SG-9: new things wait for the return (bell, push; else nothing)
    await turn.emit(stream_events.done())
