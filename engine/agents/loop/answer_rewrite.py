"""
Replacing a final answer that was already streamed (the deterministic last resort of the self-claim check,
engine/assistant/personality/self_claim_review.py, and the memory-name cleaning of engine/memory/answer_names.py):
the streamed copy is withdrawn with the existing "message_withdrawn" event (the web interface, the VS Code chat and
the browser panel drop its segment; clients that ignore the event get an empty message_end for it), then the new text
streams under a NEW message id. The loop saves `turn.content` under the returned id right after, so the saved history
holds only the delivered text, which every client redraws at the end of the turn.
"""

from __future__ import annotations

from typing import Any


async def withdraw(loop: Any, message_id: str) -> None:
    """The streamed copy of `message_id` is dropped from the interfaces (never saved)."""
    from engine.core import stream_events

    await loop._ctx.emit(stream_events.StreamEvent("message_withdrawn", {"id": message_id}))
    await loop._ctx.emit(stream_events.message_end({"id": message_id, "role": "assistant", "content": ""}))


async def replace_streamed(loop: Any, turn: Any, message_id: str, text: str) -> str:
    """The answer becomes `text`: withdrawn, streamed again under a new id (returned); `turn.content` is updated."""
    from engine.core import stream_events
    from engine.core.ids import new_id

    await withdraw(loop, message_id)
    turn.content = text
    message_id = new_id()
    await loop._ctx.emit(stream_events.message_start(message_id, loop._config.model.name))
    await loop._ctx.emit(stream_events.token(text))
    return message_id


__all__ = ["withdraw", "replace_streamed"]
