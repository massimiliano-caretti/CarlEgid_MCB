"""
The closing step of a turn that reached the caller's time budget (engine/agents/strategy/turn_deadline.py): the honest
state of the work, never silence (38 of 95 recorded coding turns were cut with no closing answer).

    closing_text(loop)   the notice, the report, the facts of the tests. The report is the model's when it can write one
                         in the seconds kept for it, else the recorded facts (coding_close.facts); what is verified is
                         always the evidence's own line, whatever the model wrote
    after_cut(loop)      a model step stopped in the middle at the very last moment: the words it had already written are
                         kept, then the turn closes the same way

Nothing here raises: a turn that ends by its time always gets its closing text.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from engine.agents.loop import coding_close
from engine.agents.strategy import turn_deadline
from engine.core import stream_events
from engine.core.i18n import localized, mark, msg

logger = logging.getLogger(__name__)

NOTICE = mark("I stopped here because the time given for this task is over: the work may not be finished.")


async def _model_report(loop: Any) -> str:
    """The model's own report in the time kept for it ("" = no time, a failure, no text)."""
    config = getattr(loop, "_config", None)
    if not getattr(config, "stream_to_user", False) or not turn_deadline.report_tokens(loop):
        return ""
    loop._closing_report = True                          # side_query: this question is the closing step itself
    try:
        async with asyncio.timeout(turn_deadline.step_seconds(loop)):
            if getattr(config, "coding", False):
                return (await loop.side_query(coding_close.report_request(loop, time_over=True),
                                              turn_deadline.REPORT_TOKENS, with_tools=False)).strip()
            return (await loop._closing_answer()).strip()
    except Exception as exc:                             # its time over included: the facts close the turn
        logger.warning("Closing report at the time limit not written: %s: %s", type(exc).__name__, exc)
        return ""
    finally:
        loop._closing_report = False


async def closing_text(loop: Any) -> str:
    language = getattr(getattr(loop, "_ctx", None), "language", "") or ""
    streamed = bool(getattr(getattr(loop, "_config", None), "stream_to_user", False))
    notice = localized(msg(NOTICE), language) if streamed else str(msg(NOTICE))
    from engine.coding.verification import wrong_new_tests
    removed = "\n".join(await wrong_new_tests.settle(loop))        # tests for the code as it is, still red: named
    report = await _model_report(loop)
    if not getattr(getattr(loop, "_config", None), "coding", False):
        return "\n\n".join(part for part in (notice, report, removed) if part)
    lines = coding_close.test_facts(loop) if report else coding_close.facts(loop, time_over=True)
    return "\n\n".join(part for part in (notice, report, removed, "\n".join(lines)) if part)


async def after_cut(loop: Any) -> str:
    """AgentLoop.run after DeadlineCut: the open message is closed (its words saved), then the closing text."""
    loop._closed_by_deadline = loop._closed_by_time = True
    segment = getattr(loop, "failed_segment", None)
    if segment and loop._config.stream_to_user:
        message_id, written = segment
        loop.failed_segment = None
        saved = {"id": message_id, "role": "assistant", "content": ""}
        if (written or "").strip():
            saved = loop._transcript.add_assistant(written + "\n\n*[answer interrupted]*", "", [],
                                                   loop._config.model.name, message_id)
        await loop._ctx.emit(stream_events.message_end(saved))
    return await loop._close_at_limit()


__all__ = ["NOTICE", "after_cut", "closing_text"]
