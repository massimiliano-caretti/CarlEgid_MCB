"""
FEAT-20: the SCIM 2.0 endpoint the company's identity provider provisions accounts and groups through
(engine/security/auth/scim.py). Its own bearer token (integrations.scim), checked before anything is read; a wrong
token counts toward the sign-in limit of the address (as a wrong password does). Answers application/scim+json.
The provider must reach CarlEgid on the local network (an on-premises Keycloak / Authentik, or the provider's
provisioning agent): CarlEgid accepts no connection from outside it.

    GET  /scim/v2/ServiceProviderConfig | ResourceTypes
    GET  /scim/v2/Users ?filter=userName eq "..."&startIndex&count        POST /scim/v2/Users
    GET | PUT | PATCH | DELETE /scim/v2/Users/{id}                        (DELETE disables: nothing is deleted)
    GET  /scim/v2/Groups ?filter=displayName eq "..."                     POST /scim/v2/Groups
    GET | PUT | PATCH | DELETE /scim/v2/Groups/{id}

The owner's (Settings > Users and network > Groups):
    GET  /api/scim           on / off and where the token is (never the token)
    POST /api/scim/token     a new token, shown once (the old one stops working)
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from engine.api.contracts import typed
from engine.api.contracts.accounts import ScimState, ScimToken
from engine.api.dependencies import get_services, require_owner, recent_sign_in
from engine.core.service_views import ConversationStorage, SettingsView
from engine.security.auth import scim

router = APIRouter(prefix="/scim/v2", tags=["scim"], include_in_schema=False)
owner_router = APIRouter(prefix="/api/scim", tags=["accounts"], dependencies=[Depends(require_owner)])
MEDIA = "application/scim+json"


def _reply(body: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(body, status_code=status, media_type=MEDIA)


def _base(request: Request) -> str:
    return str(request.base_url).rstrip("/") + "/scim/v2"


async def _guarded(request: Request, services: ConversationStorage, work) -> Response:
    from engine.api.routes.system.auth import _check_login_attempts, _failed_logins, _record_failed_login
    from engine.security.auth.access_policy import client_host

    failed = _failed_logins(request)
    key = f"address:{client_host(request) or '?'}"
    try:
        _check_login_attempts(failed, key)
    except Exception:                                       # too many wrong tokens from this address
        return _reply(scim.ScimError(429, "too many failed attempts: wait and try again").body(), 429)
    if not scim.authorized(services.settings, request.headers.get("authorization")):
        _record_failed_login(failed, key)
        return _reply(scim.ScimError(401, "a valid SCIM bearer token is required").body(), 401)
    try:
        result = await work()
    except scim.ScimError as exc:
        return _reply(exc.body(), exc.status)
    if result is None:
        return Response(status_code=204)
    status, body = result if isinstance(result, tuple) else (200, result)
    return _reply(body, status)


async def _body(request: Request) -> dict:
    try:
        value = json.loads(await request.body() or b"{}")
    except ValueError:
        raise scim.ScimError(400, "the body is not JSON", "invalidSyntax") from None
    if not isinstance(value, dict):
        raise scim.ScimError(400, "the body is a JSON object", "invalidSyntax")
    return value


def _query(request: Request) -> tuple[str | None, int, int | None]:
    params = request.query_params
    try:
        return (params.get("filter"), int(params.get("startIndex") or 1),
                int(params["count"]) if params.get("count") else None)
    except ValueError:
        raise scim.ScimError(400, "startIndex and count are numbers", "invalidValue") from None


def _run(function, *args):
    return asyncio.to_thread(function, *args)


@router.get("/ServiceProviderConfig")
async def provider_config(request: Request, services: ConversationStorage = Depends(get_services)):
    async def work():
        return scim.service_provider_config(_base(request))
    return await _guarded(request, services, work)


@router.get("/ResourceTypes")
async def kinds(request: Request, services: ConversationStorage = Depends(get_services)):
    async def work():
        return scim.resource_types(_base(request))
    return await _guarded(request, services, work)


@router.get("/Users")
async def users(request: Request, services: ConversationStorage = Depends(get_services)):
    async def work():
        return await _run(scim.list_users, services, _base(request), *_query(request))
    return await _guarded(request, services, work)


@router.post("/Users")
async def create_user(request: Request, services: ConversationStorage = Depends(get_services)):
    async def work():
        return 201, await _run(scim.create_user, services, await _body(request), _base(request))
    return await _guarded(request, services, work)


@router.get("/Users/{user_id}")
async def user(user_id: str, request: Request, services: ConversationStorage = Depends(get_services)):
    async def work():
        found = await _run(scim._user, services, user_id)
        if found.get("role") == "admin":
            raise scim.ScimError(404, f"User {user_id} not found")
        return scim.user_resource(services, found, _base(request))
    return await _guarded(request, services, work)


@router.put("/Users/{user_id}")
async def replace_user(user_id: str, request: Request, services: ConversationStorage = Depends(get_services)):
    async def work():
        return await _run(scim.replace_user, services, user_id, await _body(request), _base(request))
    return await _guarded(request, services, work)


@router.patch("/Users/{user_id}")
async def patch_user(user_id: str, request: Request, services: ConversationStorage = Depends(get_services)):
    async def work():
        return await _run(scim.patch_user, services, user_id, await _body(request), _base(request))
    return await _guarded(request, services, work)


@router.delete("/Users/{user_id}")
async def delete_user(user_id: str, request: Request, services: ConversationStorage = Depends(get_services)):
    async def work():
        await _run(scim.delete_user, services, user_id)
    return await _guarded(request, services, work)


@router.get("/Groups")
async def groups(request: Request, services: ConversationStorage = Depends(get_services)):
    async def work():
        return await _run(scim.list_groups, services, _base(request), *_query(request))
    return await _guarded(request, services, work)


@router.post("/Groups")
async def create_group(request: Request, services: ConversationStorage = Depends(get_services)):
    async def work():
        return 201, await _run(scim.create_group, services, await _body(request), _base(request))
    return await _guarded(request, services, work)


@router.get("/Groups/{group_id}")
async def group(group_id: str, request: Request, services: ConversationStorage = Depends(get_services)):
    async def work():
        return scim.group_resource(services, await _run(scim._group, services, group_id), _base(request))
    return await _guarded(request, services, work)


@router.put("/Groups/{group_id}")
async def replace_group(group_id: str, request: Request, services: ConversationStorage = Depends(get_services)):
    async def work():
        return await _run(scim.replace_group, services, group_id, await _body(request), _base(request))
    return await _guarded(request, services, work)


@router.patch("/Groups/{group_id}")
async def patch_group(group_id: str, request: Request, services: ConversationStorage = Depends(get_services)):
    async def work():
        return await _run(scim.patch_group, services, group_id, await _body(request), _base(request))
    return await _guarded(request, services, work)


@router.delete("/Groups/{group_id}")
async def delete_group(group_id: str, request: Request, services: ConversationStorage = Depends(get_services)):
    async def work():
        await _run(scim.delete_group, services, group_id)
    return await _guarded(request, services, work)


@owner_router.get("", **typed(ScimState))
async def scim_state(services: SettingsView = Depends(get_services)):
    return scim.state(services.settings)


@owner_router.post("/token", dependencies=[Depends(recent_sign_in)], **typed(ScimToken))
async def scim_token(services: SettingsView = Depends(get_services)):
    value = await asyncio.to_thread(scim.make_token, services.settings)
    return {"token": value, "enabled": scim.state(services.settings)["enabled"]}
