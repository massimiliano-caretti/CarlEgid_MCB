"""
FEAT-20: sign-in with the identity provider (engine/security/auth/oidc.py). The provider sends the browser back to the
interface's root with ?code&state; the interface posts them here (the code never reaches the engine's address bar
and the session token never travels in an address).

    POST /api/auth/oidc/start      {origin, link?}: the provider's sign-in address; link (a signed-in account) links
                                   the identity to the account instead of signing in
    POST /api/auth/oidc/complete   {state, code, error?}: the account's session (or the linked account), as
                                   /api/auth/login answers; failures count toward the sign-in limit of the address
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.system import SignIn
from engine.api.contracts.accounts import OidcStart
from engine.api.dependencies import get_access, get_services
from engine.core.service_views import ConversationStorage
from engine.security.auth.access_policy import Access, client_host

router = APIRouter(prefix="/api/auth/oidc", tags=["accounts"])


class StartBody(BaseModel):
    origin: str
    link: bool = False


class CompleteBody(BaseModel):
    state: str
    code: str = ""
    error: str = ""


@router.post("/start", **typed(OidcStart))
async def oidc_start(body: StartBody, request: Request, access: Access = Depends(get_access),
                     services: ConversationStorage = Depends(get_services)):
    from engine.api.routes.system.system import _redirect_uri
    from engine.security.auth import oidc

    if body.link and not access.user:
        raise HTTPException(status_code=401, detail="sign in first to link an identity to your account")
    redirect_uri = _redirect_uri(body.origin, request, services)
    try:
        url = await oidc.start(services.settings, redirect_uri, access.user["id"] if body.link else None)
    except oidc.OidcProblem as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"authorization_url": url, "redirect_uri": redirect_uri}


@router.post("/complete", **typed(SignIn))
async def oidc_complete(body: CompleteBody, request: Request, services: ConversationStorage = Depends(get_services)):
    from engine.api.routes.system.auth import _check_login_attempts, _failed_logins, _new_session, _record_failed_login
    from engine.security.auth import oidc

    failed = _failed_logins(request)
    key = f"address:{client_host(request) or '?'}"
    _check_login_attempts(failed, key)
    if body.error or not body.code:
        raise HTTPException(status_code=400, detail=f"the identity provider refused the sign-in: {body.error[:80]}")
    try:
        claims, link = await oidc.finish(services.settings, body.state, body.code)
        user = await asyncio.to_thread(oidc.account, services, services.settings, claims, link)   # may hash a password
    except oidc.OidcProblem as exc:
        _record_failed_login(failed, key)
        raise HTTPException(status_code=401, detail=str(exc)) from None
    return {"user": user, "token": _new_session(services, request, user)}
