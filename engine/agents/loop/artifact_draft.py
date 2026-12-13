"""
The live preview of an artifact being written (docs/ARTIFACTS.md §7): during the main model call of a chat turn that
offers artifact_publish, the call's arguments are relayed to the panel as "artifact_draft" events while they stream
(engine/assistant/artifacts/draft_stream.py). Display only: nothing of the call itself changes.

    relay = relay_for(loop)                          # None: not the chat's main call, no artifact_publish, or off
    await relay_chunk(loop, relay, message, held)    # every streamed chunk (held: the text-call mask holds the text)
    await relay_end(loop, relay)                     # the end of the call: the text still waiting

interface.artifact_live_preview (on by default) turns it off: no event is sent and the panel keeps its timer.
"""

from __future__ import annotations

from typing import Any

from engine.assistant.artifacts.draft_stream import TOOL, DraftRelay


def live_preview_on(settings: Any) -> bool:
    return getattr(getattr(settings, "interface", None), "artifact_live_preview", True) is not False


def relay_for(loop: Any) -> DraftRelay | None:
    if not getattr(getattr(loop, "_config", None), "stream_to_user", False):
        return None
    if TOOL not in (getattr(loop, "_tools", None) or {}):
        return None
    if not live_preview_on(getattr(getattr(loop, "_services", None), "settings", None)):
        return None
    return DraftRelay()


async def relay_chunk(loop: Any, relay: DraftRelay | None, message: dict, held: bool) -> None:
    if relay is None:
        return
    events = relay.native(message.get("tool_call_delta")) if message.get("tool_call_delta") else []
    if held and message.get("content"):
        events += relay.text(message["content"])
    for event in events:
        await loop._ctx.emit(event)


async def relay_end(loop: Any, relay: DraftRelay | None) -> None:
    if relay is None:
        return
    for event in relay.flush():
        await loop._ctx.emit(event)


__all__ = ["live_preview_on", "relay_chunk", "relay_end", "relay_for"]
