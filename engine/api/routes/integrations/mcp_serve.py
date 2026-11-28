"""
Routes of the MCP server mode (`carlegid mcp-serve`, engine/integrations/mcp_server.py). Owner only: they run
CarlEgid's tools on this computer's files, which network users can never reach.

  GET  /api/mcp-serve/tools   the tools offered to MCP clients (integrations.mcp_serve), whether the CLI also
                              serves the protocol revision 2026-07-28 (revision_2026) and the settings of its
                              Streamable HTTP transport (http, UNS-25); ?read_only=true: only the read-only tools
  POST /api/mcp-serve/key     {key}: an API key an HTTP client presented (`carlegid mcp-serve --http`): 401 when it
                              is unknown, revoked or expired, 403 when it is not the owner's or its scope is neither
                              full nor read_only; otherwise its scope (read_only: the session gets read-only tools)
  POST /api/mcp-serve/call    one call in one of the owner's chats; Server-Sent Events: the permission_request /
                              permission_resolved events of the call (answered with POST /api/permissions/{id}), then
                              {"type": "tool_result", "ok", "output", "files", "error_kind", ["structured"]} and
                              "done". When the client goes away the call is stopped and its pending dialogs are refused.
  POST /api/mcp-serve/cancel  {conversation_id, call_id}: stops the running call the CLI started with that call_id
                              (the MCP client sent notifications/cancelled); its pending dialogs are refused.
  GET  /api/mcp-serve/resources        I213 M4: the fine-tuning runs' results (resources/list)
  POST /api/mcp-serve/resource {uri}   resources/read of one of them; 404 for anything else (the CLI: -32602)
  GET  /api/mcp-serve/prompts          prompts/list: the owner's saved prompts and custom agents (mcp_prompts.py)
  POST /api/mcp-serve/prompt {name, arguments}   prompts/get; 404 unknown name, 400 a required argument missing
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from engine.api.dependencies import get_services, owned_conversation, require_owner
from engine.security.auth.access_policy import Access
from engine.core import stream_events
from engine.integrations import mcp_server
from engine.app.container import EngineServices
from engine.tools.framework.base import ToolResult
from engine.api.contracts.system import Cancelled, McpKey, McpPrompt, McpPrompts, McpResourceContents, McpResources, \
    McpTools
from engine.api.contracts import typed
from engine.core import service_views

router = APIRouter(prefix="/api/mcp-serve", tags=["mcp-serve"])
FORWARDED_EVENTS = {"permission_request", "permission_resolved", "status"}
# The running calls that carry a call_id: (conversation id, call id) -> task (only while the call runs)
RUNNING: dict[tuple[str, str], asyncio.Task] = {}


class CallBody(BaseModel):
    conversation_id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    call_id: str = ""
    read_only: bool = False          # a read_only API key's session (HTTP transport): only read-only tools run


class KeyBody(BaseModel):
    key: str = Field(max_length=200)


class CancelBody(BaseModel):
    conversation_id: str
    call_id: str


class ResourceBody(BaseModel):
    uri: str


class PromptBody(BaseModel):
    name: str = Field(max_length=200)
    arguments: dict[str, Any] = Field(default_factory=dict)


@router.get("/tools", **typed(McpTools))
async def offered_tools(access: Access = Depends(require_owner),
                        services: service_views.McpTools = Depends(get_services), read_only: bool = False):
    offered = mcp_server.exposed_tools(services, read_only=read_only)
    return {"tools": mcp_server.describe(offered), "jobs": mcp_server.jobs(offered),
            "revision_2026": bool(mcp_server.serve_options(services.settings).get("revision_2026")),
            "http": mcp_server.http_options(services.settings)}


@router.post("/key", **typed(McpKey))
async def checked_key(body: KeyBody, access: Access = Depends(require_owner),
                      services: service_views.ConversationStorage = Depends(get_services)):
    from fastapi import HTTPException

    from engine.core.i18n import msg

    store = services.api_keys
    caller = await asyncio.to_thread(store.verify, body.key) if store is not None else None
    if caller is None:
        raise HTTPException(status_code=401, detail=msg("Invalid API key"))
    if not caller.owner or caller.scope not in mcp_server.HTTP_SCOPES:
        raise HTTPException(status_code=403, detail=msg("This API key is not valid for this request"))
    return {"scope": caller.scope, "read_only": caller.scope != "full", "key_id": caller.key_id}


@router.get("/resources", **typed(McpResources))
async def listed_resources(access: Access = Depends(require_owner),
                           services: service_views.SettingsView = Depends(get_services)):
    from engine.integrations import mcp_resources

    return {"resources": await asyncio.to_thread(mcp_resources.listed, services)}


@router.post("/resource", **typed(McpResourceContents))
async def read_resource(body: ResourceBody, access: Access = Depends(require_owner),
                        services: service_views.SettingsView = Depends(get_services)):
    from fastapi import HTTPException

    from engine.integrations import mcp_resources

    try:
        return {"contents": await asyncio.to_thread(mcp_resources.read, services, body.uri)}
    except (mcp_resources.ResourceNotFound, OSError) as exc:
        raise HTTPException(status_code=404, detail=str(exc) if isinstance(exc, LookupError) else
                            f"Resource not found: {body.uri}") from exc


@router.get("/prompts", **typed(McpPrompts))
async def listed_prompts(access: Access = Depends(require_owner),
                         services: service_views.AgentCatalogue = Depends(get_services)):
    from engine.integrations import mcp_prompts

    return {"prompts": await asyncio.to_thread(mcp_prompts.listed, services, access.user_id)}


@router.post("/prompt", **typed(McpPrompt))
async def read_prompt(body: PromptBody, access: Access = Depends(require_owner),
                      services: service_views.AgentCatalogue = Depends(get_services)):
    from fastapi import HTTPException

    from engine.integrations import mcp_prompts

    try:
        return await asyncio.to_thread(mcp_prompts.get, services, access.user_id, body.name, body.arguments)
    except mcp_prompts.PromptNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except mcp_prompts.PromptArgumentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/cancel", **typed(Cancelled))
async def cancel_call(body: CancelBody, access: Access = Depends(require_owner),
                      services: service_views.ConversationStorage = Depends(get_services)):
    conversation = owned_conversation(services, body.conversation_id, access.user_id)
    task = RUNNING.get((conversation["id"], body.call_id))
    if task is None or task.done():
        return {"cancelled": False}                  # unknown or already finished: ignored (MCP cancellation rules)
    task.cancel()                                    # a pending dialog of the call ends with the task
    return {"cancelled": True}


@router.post("/call")
async def call_tool(body: CallBody, access: Access = Depends(require_owner),
                    services: EngineServices = Depends(get_services)):
    conversation = owned_conversation(services, body.conversation_id, access.user_id)
    queue: asyncio.Queue = asyncio.Queue()

    async def emit(event: stream_events.StreamEvent) -> None:
        if event.type in FORWARDED_EVENTS:
            await queue.put(event)

    async def events():
        task = asyncio.create_task(mcp_server.run_call(services, conversation, access.user_id, body.name,
                                                       body.arguments, emit, read_only=body.read_only))
        key = (conversation["id"], body.call_id)
        if body.call_id:
            RUNNING[key] = task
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
            if task.cancelled():
                result = ToolResult.failure("the call was cancelled by the MCP client")
            else:
                try:
                    result = task.result()
                except Exception as exc:                   # never a broken stream: the client gets an error result
                    result = ToolResult.failure(f"{type(exc).__name__}: {exc}")
            yield stream_events.StreamEvent("tool_result", mcp_server.result_event(body.name, result)).to_sse()
            yield stream_events.done().to_sse()
            finished = True
        finally:
            if RUNNING.get(key) is task:
                RUNNING.pop(key, None)
            if getter is not None and not getter.done():
                getter.cancel()                            # never a pending queue read left behind
            if not finished:                               # the client went away: stop the call, refuse its dialogs
                services.permissions.cancel_conversation(conversation["id"])
                task.cancel()
                with contextlib.suppress(BaseException):
                    await task

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
