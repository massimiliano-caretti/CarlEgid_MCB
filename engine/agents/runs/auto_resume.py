"""
A message cut by a restart is answered at the next start, unasked (a message that reaches the
engine seconds before a restart stops it would stay "interrupted" until the person asks to continue). A guarded restart
(/api/chat-active empty) cannot close that gap: a message may arrive between the check and the stop.

WHICH TURNS (all of it): a turn (never a job) found interrupted at this start (turn_journal.recover: a crash or a
clean shutdown), cut at most RECENT_S ago, that had not called any tool yet (no last tool, no tool call or result in
the chat after its request: nothing with side effects can be half done), whose request is at most MAX_REQUEST_CHARS long, in a chat with no message of the person
after it (a newer message is answered by its own turn) and not busy now.

HOW: DELAY_S after the start (the models warm up first), as the [Continue] button does: a resume turn with the
interrupted turn's own options (TurnJournal.prepare_resume). Nobody is watching it, so a permission it asks is
denied (the scheduler's rule for unattended turns); the answer lands in the chat, the interface shows it on its next
look (a live page reattaches to a running turn). Never for a user whose runs are held ("Stop everything of mine",
engine/core/platform/agents_block.py held_for): his [Continue] card waits for him. Off with ENABLED = False.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from typing import Any

from engine.core.service_views import ToolTurn

logger = logging.getLogger(__name__)

ENABLED = True
RECENT_S = 30 * 60.0              # a message cut longer ago than this waits for the person's "Continue"
MAX_REQUEST_CHARS = 600           # a short message: a question, a greeting, never a long brief
DELAY_S = 20.0                    # after the start: the main model warms up first (warm_up.background_startup)


def _epoch(iso: str | None) -> float | None:
    try:
        return datetime.fromisoformat(str(iso)).timestamp() if iso else None
    except ValueError:
        return None


def candidates(journal: Any, conversations: Any, recovered: list[dict], now: float | None = None) -> list[dict]:
    """The journal rows of the recovered turns to answer unasked (see WHICH TURNS)."""
    now = time.time() if now is None else now
    chosen = []
    for item in recovered or []:
        if item.get("kind") != "turn":
            continue
        found = _candidate(journal, conversations, item, now)
        if found is not None:
            chosen.append(found)
    return chosen


def _candidate(journal: Any, conversations: Any, item: dict, now: float) -> dict | None:
    """The journal row of one recovered turn when it is to be answered unasked, else None."""
    row = journal._turn_row(item["conversation_id"])
    if row is None or row["last_tool"]:
        return None
    cut = _epoch(row["interrupted_at"] or row["updated_at"])
    text = str(row["request_text"] or "").strip()
    if cut is None or now - cut > RECENT_S or not text or len(text) > MAX_REQUEST_CHARS:
        return None
    after = [message for message in conversations.list_messages(row["conversation_id"])
             if int(message["seq"]) > int(row["request_seq"] or 0)]
    if any(message["role"] in ("user", "tool") or message.get("tool_calls") for message in after):
        return None                                    # written over, or a tool was called: never unasked
    return dict(row)


async def _answer(services: ToolTurn, runner: Any, row: dict) -> None:
    from engine.agents.chat.request import ChatTurnRequest
    from engine.core import stream_events

    from engine.core.platform import agents_block

    conversation_id = row["conversation_id"]
    if runner.is_busy(conversation_id) or runner.journal._turn_row(conversation_id) is None:
        return                                         # the person pressed Continue meanwhile
    if agents_block.held_for(row["user_id"]):
        return                                         # his runs are held: the [Continue] card waits for him
    options = json.loads(row["options"] or "{}")
    user = services.users.get(row["user_id"]) if row["user_id"] else None
    request = ChatTurnRequest(conversation_id=conversation_id, message="", resume=True, user_id=row["user_id"],
                              user_display_name=user["display_name"] if user else None,
                              computer_access=bool(options.get("computer_access", True)),
                              restricted=bool(options.get("restricted", False)))
    logger.info("Answering the message cut by the restart in chat %s", conversation_id)
    async for sse in runner.stream_turn(request):
        event = stream_events.from_sse(sse)
        if event.get("type") == "permission_request":        # nobody is watching: never an approval
            services.permissions.resolve(event["request_id"], "deny")


async def answer_later(services: ToolTurn, runner: Any, rows: list[dict], delay: float = DELAY_S) -> None:
    await asyncio.sleep(delay)
    for row in rows:
        try:
            await _answer(services, runner, row)
        except Exception as exc:                              # the [Continue] card is still there
            logger.warning("The cut message of chat %s was not answered: %s", row.get("conversation_id"), exc)


def schedule(services: ToolTurn, runner: Any, recovered: list[dict]) -> asyncio.Task | None:
    """At engine start, after recover_interrupted_work: the task answering the cut messages (None = nothing to do)."""
    if not ENABLED or runner is None:
        return None
    try:
        scheduler = getattr(services, "scheduler", None)
        if scheduler is not None:                             # a scheduled run due again takes up its own chat
            from engine.assistant.scheduler.cut_runs import due_chats
            taken = due_chats(scheduler.tasks)
            recovered = [item for item in recovered or [] if item.get("conversation_id") not in taken]
        rows = candidates(runner.journal, services.conversations, recovered)
    except Exception as exc:
        logger.warning("Cut messages not looked at: %s", exc)
        return None
    return asyncio.create_task(answer_later(services, runner, rows)) if rows else None


__all__ = ["DELAY_S", "ENABLED", "MAX_REQUEST_CHARS", "RECENT_S", "answer_later", "candidates",
           "schedule"]
