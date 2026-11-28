"""
The browser pane beside the chat (UNS-26, interface/js/components/browser_pane.js), owner only: what the agent's
browser does in one chat, live and read-only, with stop, take over and the user's own address bar on the same browser.
The work is in engine/integrations/browser/pane_actions.py and pane_feed.py, imported on the first request.

  GET  /api/browser-pane/{chat}                 the state: open, page, held, detection (with its note), WEB button,
                                                steps, the newest picture's id
  GET  /api/browser-pane/{chat}/stream          Server-Sent Events: "state" once, then "step" lines, "frame" pictures
                                                (JPEG in base64; a slow pane gets only the newest one), "state" on take
                                                over / hand back, "closed"; a comment every KEEPALIVE_S. Live pictures
                                                run only while a stream is open and the page repaints
  GET  /api/browser-pane/{chat}/frames/{id}     one picture of the steps' history (image/jpeg, never cached)
  POST /api/browser-pane/{chat}/open            {url}: the address bar, under the web rules (pane_actions.open_url)
  POST /api/browser-pane/{chat}/hold            {on}: take over (true) / hand back (false)
  POST /api/browser-pane/{chat}/input           {kind, x, y, text, key, dy}: the user's own input while holding
  POST /api/browser-pane/{chat}/stop            stops the chat's answer in progress (as the chat's Stop button)
  POST /api/browser-pane/{chat}/close           closes the chat's browser
"""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from engine.agents.chat.runner import ChatRunner
from engine.api.contracts import typed
from engine.api.contracts.browser_pane import BrowserPaneState
from engine.api.dependencies import get_chat_runner, get_services, owned_conversation, require_owner
from engine.core.i18n import msg
from engine.core.service_views import BrowserChats
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/browser-pane", tags=["browser pane"], dependencies=[Depends(require_owner)])

KEEPALIVE_S = 20.0
OWNER = Depends(require_owner)
SERVICES = Depends(get_services)


class OpenBody(BaseModel):
    url: str


class HoldBody(BaseModel):
    on: bool


class InputBody(BaseModel):
    kind: str
    x: float | None = None
    y: float | None = None
    text: str | None = None
    key: str | None = None
    dy: int | None = None


def _chat(services: BrowserChats, conversation_id: str, access: Access) -> None:
    owned_conversation(services, conversation_id, access.user_id)


async def _run(call):
    from engine.integrations.browser.pane_actions import PaneRefused
    try:
        return await call
    except PaneRefused as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc


@router.get("/{conversation_id}", **typed(BrowserPaneState))
async def pane_state(conversation_id: str, access: Access = OWNER, services: BrowserChats = SERVICES):
    from engine.integrations.browser import pane_actions
    _chat(services, conversation_id, access)
    return await pane_actions.state(services, access.user_id, conversation_id)


def _event(kind: str, data: dict) -> str:
    return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def updates(services: BrowserChats, user_id: str | None, conversation_id: str, keepalive_s: float = KEEPALIVE_S):
    """The events of one open pane (the generator ends when the pane goes: Starlette cancels it)."""
    from engine.integrations.browser import pane_actions, pane_feed

    feed = pane_feed.feed_of(conversation_id, create=True)
    if feed.session is None:
        feed.session = services.browsers.peek(conversation_id)
    listener = await feed.subscribe()
    try:
        yield _event("state", await pane_actions.state(services, user_id, conversation_id))
        feed.refresh()                                  # the page as it is now, as the first picture
        while True:
            try:
                await asyncio.wait_for(listener.wake.wait(), timeout=keepalive_s)
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
                continue
            events, frame = listener.take()
            for kind, data in events:
                yield _event(kind, data)
            if frame is not None:
                yield _event("frame", frame)
    finally:
        feed.leave(listener)


@router.get("/{conversation_id}/stream")
async def stream(conversation_id: str, access: Access = OWNER, services: BrowserChats = SERVICES):
    _chat(services, conversation_id, access)
    return StreamingResponse(updates(services, access.user_id, conversation_id), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/{conversation_id}/frames/{frame_id}")
async def frame(conversation_id: str, frame_id: int, access: Access = OWNER,
                services: BrowserChats = SERVICES):
    from engine.integrations.browser import pane_feed
    _chat(services, conversation_id, access)
    feed = pane_feed.feed_of(conversation_id)
    image = feed.frames.get(frame_id) if feed is not None else None
    if image is None:
        raise HTTPException(status_code=404, detail=msg("This picture is no longer kept"))
    return Response(image, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.post("/{conversation_id}/open", **typed(BrowserPaneState))
async def open_page(conversation_id: str, body: OpenBody, access: Access = OWNER,
                    services: BrowserChats = SERVICES):
    from engine.integrations.browser import pane_actions
    _chat(services, conversation_id, access)
    return await _run(pane_actions.open_url(services, access.user_id, conversation_id, body.url))


@router.post("/{conversation_id}/hold", **typed(BrowserPaneState))
async def hold(conversation_id: str, body: HoldBody, access: Access = OWNER,
               services: BrowserChats = SERVICES):
    from engine.integrations.browser import pane_actions
    _chat(services, conversation_id, access)
    return await _run(pane_actions.hold(services, access.user_id, conversation_id, body.on))


@router.post("/{conversation_id}/input", **typed(BrowserPaneState))
async def user_input(conversation_id: str, body: InputBody, access: Access = OWNER,
                     services: BrowserChats = SERVICES):
    from engine.integrations.browser import pane_actions
    _chat(services, conversation_id, access)
    values = body.model_dump(exclude={"kind"}, exclude_none=True)
    return await _run(pane_actions.user_input(services, access.user_id, conversation_id, body.kind, values))


@router.post("/{conversation_id}/stop", **typed(BrowserPaneState))
async def stop(conversation_id: str, access: Access = OWNER, services: BrowserChats = SERVICES,
               runner: ChatRunner = Depends(get_chat_runner)):
    from engine.integrations.browser import pane_actions
    _chat(services, conversation_id, access)
    stopped = runner.stop(conversation_id)
    if stopped:
        pane_actions.note_stop(services, conversation_id)
    return {**await pane_actions.state(services, access.user_id, conversation_id), "stopped": stopped}


@router.post("/{conversation_id}/close", **typed(BrowserPaneState))
async def close(conversation_id: str, access: Access = OWNER, services: BrowserChats = SERVICES):
    from engine.integrations.browser import pane_actions
    _chat(services, conversation_id, access)
    return await pane_actions.close(services, access.user_id, conversation_id)
