"""
A failed chat turn is never silent: a short assistant message in the chat's language says that it failed, why in one
phrase, and what happens now. It is a stored row, so the next turn's model and a reload of the page both see it (live
2026-10-27, #10385: only an error event, the next turn knew nothing). What the model had written goes before it.
Nothing is stored when the turn ended before saving the person's message, or when its answer was already saved (an
error in the final checks).
"""

from __future__ import annotations

import errno
import logging
import sqlite3

from engine.agents.chat.turn_phases.state import TurnState
from engine.agents.loop import language_check
from engine.agents.loop.model_stall import CPU, DISCONNECTED, TIMEOUT, failure_kind
from engine.core import stream_events
from engine.core.i18n import localized, msg
from engine.core.ids import new_id
from engine.llm.backends.ollama_client import ContextOverflowError

logger = logging.getLogger("engine.agents.chat.runner")


SQLITE_FULL = 13                  # "database or disk is full" (sqlite3 error code)


def disk_full(exc: BaseException | None) -> bool:
    """A write that failed for lack of space: ENOSPC / EDQUOT, or SQLite's SQLITE_FULL, the error or its cause."""
    seen = 0
    while exc is not None and seen < 5:
        if isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)):
            return True
        if isinstance(exc, sqlite3.Error) and (getattr(exc, "sqlite_errorcode", None) == SQLITE_FULL
                                               or "disk is full" in str(exc)):
            return True
        exc, seen = exc.__cause__ or exc.__context__, seen + 1
    return False


def why(exc: Exception) -> str:
    if isinstance(exc, ContextOverflowError):
        return msg("the conversation is too long for this model")
    if disk_full(exc):
        return msg("the disk is full, so the answer could not be saved")
    reasons = {CPU: msg("the model ended up on the CPU although the GPU memory was free (restarting Ollama usually "
                        "brings the GPU back)"),
               TIMEOUT: msg("the model did not answer in time"),
               DISCONNECTED: msg("the connection to the model server was lost")}
    return reasons.get(failure_kind(exc), msg("an internal error"))


def text(exc: Exception, language: str, retried: bool) -> str:
    reason = localized(why(exc), language)
    head = (msg("I could not finish this answer, even after trying again: {why}.", why=reason) if retried
            else msg("I could not finish this answer: {why}.", why=reason))
    next_step = (msg("Your message is saved: free some space on the disk, then send it again.") if disk_full(exc)
                 else msg("Nothing is running now and your message is saved: send it again when you want."))
    return f"{localized(head, language)} {localized(next_step, language)}"


async def store(turn: TurnState, exc: Exception) -> None:
    """The message of the failed turn, saved and streamed. Never raises: the error event still follows."""
    if not turn.user_text or turn.final_text:
        return
    try:
        loop = turn.loop
        language = language_check.spoken(turn.user_text, str(turn.request.language or ""))
        note = text(exc, language, bool(getattr(loop, "_model_retried", False)))
        segment = getattr(loop, "failed_segment", None)
        written = (segment[1] or "").strip() if segment else ""
        if segment and written:
            await turn.emit(stream_events.StreamEvent("message_withdrawn", {"id": segment[0]}))
        if segment:
            await turn.emit(stream_events.message_end({"id": segment[0], "role": "assistant", "content": ""}))
        content = f"{written}\n\n{note}" if written else note
        model = getattr(getattr(getattr(loop, "_config", None), "model", None) or turn.model, "name", "") or ""
        message_id = new_id()
        await turn.emit(stream_events.message_start(message_id, model))
        await turn.emit(stream_events.token(content))
        saved = turn.services.conversations.add_message(turn.conversation_id, "assistant", content, model=model,
                                                        message_id=message_id)
        await turn.emit(stream_events.message_end(saved))
    except Exception as cause:
        logger.warning("The message of a failed turn was not saved: %s", cause)
