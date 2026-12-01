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

The OAuth authorization server of the HTTP transport (MCPP-C4, engine/integrations/mcp_authorization.py; only while
integrations.mcp_serve.http_oauth is on, otherwise 404 / 409). The CLI relays its public endpoints (/register,
/authorize, /token, /revoke on the same origin as /mcp) here and gives its client {status, body, location}:
  POST /api/mcp-serve/oauth/register   {metadata}           dynamic client registration (RFC 7591)
  POST /api/mcp-serve/oauth/authorize  {params, resource}   a request for the owner: 302 to the approval page
  POST /api/mcp-serve/oauth/token      {form}               authorization_code / refresh_token
  POST /api/mcp-serve/oauth/revoke     {token, client_id}   RFC 7009
  POST /api/mcp-serve/oauth/introspect {token}              {active, grant_id, scope, read_only, resource, exp}
The owner, in CarlEgid's interface (never relayed by the CLI):
  GET    /api/mcp-serve/oauth/requests/{id}   what a client asks (the approval dialog); 404 unknown or expired
  POST   /api/mcp-serve/oauth/requests/{id}   {approve, scope, days}: {redirect} the browser follows
  GET    /api/mcp-serve/oauth/grants          {enabled, grants}; DELETE .../grants/{id} revokes one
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
from engine.api.contracts.system import Cancelled, McpKey, McpOAuthAnswer, McpOAuthDecision, McpOAuthGrants, \
    McpOAuthRequest, McpOAuthToken, McpPrompt, McpPrompts, McpResourceContents, McpResources, McpTools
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


class OAuthRegisterBody(BaseModel):
    metadata: dict[str, Any] = Field(default_factory=dict)


class OAuthAuthorizeBody(BaseModel):
    params: dict[str, str] = Field(default_factory=dict)
    resource: str = Field(default="", max_length=2000)


class OAuthTokenBody(BaseModel):
    form: dict[str, str] = Field(default_factory=dict)


class OAuthRevokeBody(BaseModel):
    token: str = Field(default="", max_length=2000)
    client_id: str = Field(default="", max_length=200)


class OAuthIntrospectBody(BaseModel):
    token: str = Field(max_length=2000)


class OAuthDecisionBody(BaseModel):
    approve: bool
    scope: str = Field(default="mcp:read", max_length=40)
    days: int = 30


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


# -- the OAuth authorization server (MCPP-C4) ---------------------------------------------------------------------

def _authorization(services: service_views.SettingsView):
    from engine.integrations import mcp_authorization

    return mcp_authorization.authorization_for(services.settings.paths.data_dir)


def _oauth_on(services: service_views.SettingsView) -> bool:
    return bool(mcp_server.http_options(services.settings).get("oauth"))


OAUTH_OFF = {"status": 404, "body": {"error": "invalid_request", "error_description": "OAuth is off on this server "
                                     "(integrations.mcp_serve.http_oauth)"}}


@router.post("/oauth/register", **typed(McpOAuthAnswer))
async def oauth_register(body: OAuthRegisterBody, access: Access = Depends(require_owner),
                         services: service_views.SettingsView = Depends(get_services)):
    from engine.integrations.mcp_authorization import OAuthProblem

    if not _oauth_on(services):
        return OAUTH_OFF
    try:
        return {"status": 201, "body": await asyncio.to_thread(_authorization(services).register, body.metadata)}
    except OAuthProblem as problem:
        return {"status": problem.status, "body": problem.body()}


@router.post("/oauth/authorize", **typed(McpOAuthAnswer))
async def oauth_authorize(body: OAuthAuthorizeBody, access: Access = Depends(require_owner),
                          services: service_views.SettingsView = Depends(get_services)):
    from engine.integrations.mcp_authorization import OAuthProblem

    if not _oauth_on(services):
        return OAUTH_OFF
    try:
        request_id = await asyncio.to_thread(_authorization(services).begin, body.params, body.resource)
    except OAuthProblem as problem:
        if problem.redirect:
            return {"status": 302, "location": problem.redirect}
        return {"status": problem.status, "body": problem.body()}
    return {"status": 302, "location": mcp_server.oauth_approve_url(services.settings, request_id)}


@router.post("/oauth/token", **typed(McpOAuthAnswer))
async def oauth_token(body: OAuthTokenBody, access: Access = Depends(require_owner),
                      services: service_views.SettingsView = Depends(get_services)):
    from engine.integrations.mcp_authorization import OAuthProblem

    if not _oauth_on(services):
        return OAUTH_OFF
    try:
        answer = await asyncio.to_thread(_authorization(services).token, body.form,
                                         mcp_server.oauth_access_ttl_s(services.settings))
    except OAuthProblem as problem:
        return {"status": problem.status, "body": problem.body()}
    return {"status": 200, "body": answer}


@router.post("/oauth/revoke", **typed(McpOAuthAnswer))
async def oauth_revoke(body: OAuthRevokeBody, access: Access = Depends(require_owner),
                       services: service_views.SettingsView = Depends(get_services)):
    if not _oauth_on(services):
        return OAUTH_OFF
    await asyncio.to_thread(_authorization(services).revoke, body.token, body.client_id)
    return {"status": 200, "body": {}}


@router.post("/oauth/introspect", **typed(McpOAuthToken))
async def oauth_introspect(body: OAuthIntrospectBody, access: Access = Depends(require_owner),
                           services: service_views.SettingsView = Depends(get_services)):
    if not _oauth_on(services):
        return {"active": False}
    return await asyncio.to_thread(_authorization(services).introspect, body.token)


@router.get("/oauth/requests/{request_id}", **typed(McpOAuthRequest))
async def oauth_request(request_id: str, access: Access = Depends(require_owner),
                        services: service_views.SettingsView = Depends(get_services)):
    from fastapi import HTTPException

    found = _authorization(services).view(request_id) if _oauth_on(services) else None
    if found is None:
        raise HTTPException(status_code=404, detail="Unknown or expired authorization request")
    return found


@router.post("/oauth/requests/{request_id}", **typed(McpOAuthDecision))
async def oauth_decide(request_id: str, body: OAuthDecisionBody, access: Access = Depends(require_owner),
                       services: service_views.SettingsView = Depends(get_services)):
    """The owner's answer, from CarlEgid's interface only: the CLI never relays this route."""
    from fastapi import HTTPException

    if not _oauth_on(services):
        raise HTTPException(status_code=409, detail="OAuth is off (integrations.mcp_serve.http_oauth)")
    try:
        redirect = await asyncio.to_thread(_authorization(services).decide, request_id, body.approve, body.scope,
                                           body.days)
    except LookupError:
        raise HTTPException(status_code=404, detail="Unknown or expired authorization request") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"redirect": redirect}


@router.get("/oauth/grants", **typed(McpOAuthGrants))
async def oauth_grants(access: Access = Depends(require_owner),
                       services: service_views.SettingsView = Depends(get_services)):
    return {"enabled": _oauth_on(services), "grants": await asyncio.to_thread(_authorization(services).listed)}


@router.delete("/oauth/grants/{grant_id}", **typed(McpOAuthGrants))
async def oauth_revoke_grant(grant_id: str, access: Access = Depends(require_owner),
                             services: service_views.SettingsView = Depends(get_services)):
    """The owner revokes a client's grant (works with OAuth off too: nothing is left behind)."""
    from fastapi import HTTPException

    store = _authorization(services)
    if not await asyncio.to_thread(store.revoke_grant, grant_id):
        raise HTTPException(status_code=404, detail="Unknown grant")
    return {"enabled": _oauth_on(services), "grants": await asyncio.to_thread(store.listed)}
