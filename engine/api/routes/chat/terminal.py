"""
The shared terminal panel of a chat (engine/agents/runs/user_terminal.py, T44). Owner only (require_owner): a user
connected from the network gets 403 on every route, before anything is read.

  GET  /api/chat/{id}/terminal          the chat's terminals: the persistent shell and the background processes
  GET  /api/chat/{id}/terminal/stream   Server-Sent Events: terminal_state when it changes, terminal_output with the
                                        new bytes of every terminal (bounded), until the panel closes the stream
  POST /api/chat/{id}/terminal/run      {command}: the person's command through the shell_session permission path;
                                        Server-Sent Events: its permission_request / permission_resolved / status
                                        events (answered with POST /api/permissions/{id}), then terminal_result and
                                        done. When the panel goes away the command is stopped and its dialogs refused.
  POST /api/chat/{id}/terminal/stop     {name}: stops a background process (no background wake for it)
"""

from __future__ import annotations

import asyncio
import contextlib

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from engine.agents.runs import user_terminal
from engine.api.contracts import typed
from engine.api.contracts.chat import Stopped, TerminalState
from engine.api.dependencies import get_services, owned_conversation, require_owner
from engine.app.container import EngineServices
from engine.core import stream_events
from engine.security.auth.access_policy import Access
from engine.core.service_views import ChatProcesses, ChatWorkspace

router = APIRouter(prefix="/api", tags=["terminal"])
FORWARDED_EVENTS = {"permission_request", "permission_resolved", "status"}
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


class TerminalRunBody(BaseModel):
    command: str


class TerminalStopBody(BaseModel):
    name: str


@router.get("/chat/{conversation_id}/terminal", **typed(TerminalState))
async def terminal(conversation_id: str, access: Access = Depends(require_owner),
                   services: ChatWorkspace = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    return user_terminal.terminal_state(services, conversation_id)


@router.get("/chat/{conversation_id}/terminal/stream")
async def terminal_stream(conversation_id: str, request: Request, access: Access = Depends(require_owner),
                          services: ChatWorkspace = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)

    async def events():
        async for event in user_terminal.watch(services, conversation_id, request.is_disconnected):
            yield event.to_sse()

    return StreamingResponse(events(), media_type="text/event-stream", headers=SSE_HEADERS)


@router.post("/chat/{conversation_id}/terminal/run")
async def terminal_run(conversation_id: str, body: TerminalRunBody, access: Access = Depends(require_owner),
                       services: EngineServices = Depends(get_services)):
    conversation = owned_conversation(services, conversation_id, access.user_id)
    queue: asyncio.Queue = asyncio.Queue()
    asked: set[str] = set()                              # this command's dialogs (never the chat turn's own)

    async def emit(event: stream_events.StreamEvent) -> None:
        if event.type == "permission_request":
            asked.add(str(event.data.get("request_id")))
        if event.type in FORWARDED_EVENTS:
            await queue.put(event)

    async def events():
        task = asyncio.create_task(user_terminal.run_user_command(services, conversation, access.user_id,
                                                                  body.command, emit))
        finished = False
        getter: asyncio.Task | None = None
        try:
            while True:
                getter = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait({getter, task}, return_when=asyncio.FIRST_COMPLETED)
                if getter in done:
                    yield getter.result().to_sse()
                    continue
                getter.cancel()
                while not queue.empty():
                    yield queue.get_nowait().to_sse()
                break
            try:
                result = task.result()
            except Exception as exc:                       # never a broken stream: the panel gets an error result
                result = {"ok": False, "ran": False, "exit_code": None, "output": f"{type(exc).__name__}: {exc}",
                          "cwd": ""}
            yield stream_events.StreamEvent("terminal_result", result).to_sse()
            yield stream_events.done().to_sse()
            finished = True
        finally:
            if getter is not None and not getter.done():
                getter.cancel()
            if not finished:                               # the panel went away: refuse its dialogs, stop the command
                for request_id in asked:
                    services.permissions.refuse_unanswerable(request_id)
                task.cancel()
                with contextlib.suppress(BaseException):
                    await task

    return StreamingResponse(events(), media_type="text/event-stream", headers=SSE_HEADERS)


@router.post("/chat/{conversation_id}/terminal/stop", **typed(Stopped))
async def terminal_stop(conversation_id: str, body: TerminalStopBody, access: Access = Depends(require_owner),
                        services: ChatProcesses = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    return {"stopped": await user_terminal.stop_process(services, conversation_id, body.name)}
