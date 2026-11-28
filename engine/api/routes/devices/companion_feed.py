"""
CarlEgid's companion window for VS Code (the owner, 2026-11-21; engine/integrations/companion_feed.py). Owner only:
the editor relays the text of its CarlEgid turns, the companion page reads them aloud with his voice and his face.

  GET  /api/companion-feed/stream   Server-Sent Events for one companion window: {"events": [...]} batches in order,
                                    a comment every ~15 s while nothing happens; 429 with too many windows open
  POST /api/companion-feed/say      {events: [{kind, text?}]}: hands them to the open windows: {listening} (0 = no
                                    window is open: the editor stops relaying the turn)
Spoken requests from the window to the editor (engine/integrations/companion_asks.py):
  POST /api/companion-feed/ask      {text}: what he said in the window, to the editor that listens: {delivered}
  GET  /api/companion-feed/asks     Server-Sent Events for one editor: {"ask": text} per request, {"windows": n} every
                                    ~15 s (the editor stops listening once no window has been open for a while)
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.companions import CompanionAsked, CompanionHeard
from engine.api.dependencies import require_owner
from engine.core.i18n import msg
from engine.integrations.companion_asks import ASKS, MAX_TEXT
from engine.integrations.companion_feed import FEED, MAX_EVENTS

router = APIRouter(prefix="/api/companion-feed", tags=["voice"], dependencies=[Depends(require_owner)])
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


class SayBody(BaseModel):
    events: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_EVENTS)


class AskBody(BaseModel):
    text: str = Field(max_length=MAX_TEXT)


@router.get("/stream")
async def companion_stream(request: Request):
    try:
        queue = FEED.subscribe()
    except OverflowError:
        raise HTTPException(status_code=429, detail=msg("Too many companion windows are open")) from None
    batches = FEED.batches(queue)

    async def events():
        yield ": open\n\n"                                   # the page knows at once that it listens
        try:
            async for batch in batches:
                if await request.is_disconnected():
                    break
                yield ": idle\n\n" if batch is None else f"data: {json.dumps({'events': batch}, ensure_ascii=False)}\n\n"
        finally:
            await batches.aclose()
            FEED.unsubscribe(queue)                          # also when the stream closed before its first batch

    return StreamingResponse(events(), media_type="text/event-stream", headers=SSE_HEADERS)


@router.post("/say", **typed(CompanionHeard))
async def companion_say(body: SayBody):
    return {"listening": FEED.publish(body.events)}


@router.post("/ask", **typed(CompanionAsked))
async def companion_ask(body: AskBody):
    return {"delivered": ASKS.ask(body.text)}


@router.get("/asks")
async def companion_asks(request: Request):
    queue = ASKS.subscribe()

    async def events():
        try:
            yield f"data: {json.dumps({'windows': FEED.listeners})}\n\n"
            while not await request.is_disconnected():
                try:
                    text = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield f"data: {json.dumps({'windows': FEED.listeners})}\n\n"
                    continue
                yield f"data: {json.dumps({'ask': text}, ensure_ascii=False)}\n\n"
        finally:
            ASKS.unsubscribe(queue)

    return StreamingResponse(events(), media_type="text/event-stream", headers=SSE_HEADERS)
