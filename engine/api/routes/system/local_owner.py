"""
SEC-16b: the local owner proof (engine/security/auth/local_proof.py, server.local_owner_proof).

    POST /api/auth/local/code      with "X-CarlEgid-Local-Proof: <key>": a one-time code (valid 60 s, used once) for
                                   the browser the launcher opens at <interface>/#local_code=<code>; {required: false}
                                   when the proof is not asked
    POST /api/auth/local/session   {code}: the browser's local session (this computer only; public in the gate, it is
                                   how a browser of this computer gets its proof)
    POST /api/auth/local/rotate    the owner: a new key on disk and in memory, every local session and code ends
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.accounts import LocalCode, LocalKeyRotated, LocalSession
from engine.api.dependencies import get_services, require_owner
from engine.core.i18n import msg
from engine.core.service_views import SettingsView
from engine.security.auth.access_policy import Access, peer_on_this_computer
from engine.security.auth.local_proof import CODE_TTL_S, HEADER, SESSION_MAX_AGE_S, LocalProof

router = APIRouter(prefix="/api/auth/local", tags=["accounts"])


class SessionBody(BaseModel):
    code: str


def _proof(request: Request) -> LocalProof:
    proof = getattr(request.app.state, "local_proof", None)
    if proof is None:                              # an application made without create_app (never in the engine)
        raise HTTPException(status_code=404, detail=msg("Not found"))
    return proof


@router.post("/code", **typed(LocalCode))
async def local_code(request: Request, _owner: Access = Depends(require_owner)):
    """The launcher of this computer, with the key: a code its browser trades for a local session."""
    proof = _proof(request)
    if not proof.required:
        return {"required": False}
    if not proof.is_key(request.headers.get(HEADER)):
        raise HTTPException(status_code=403, detail=msg("Only a program of this computer with the local owner key can "
                                                        "ask for a sign-in code"))
    return {"required": True, "code": proof.issue_code(), "expires_in": int(CODE_TTL_S)}


@router.post("/session", **typed(LocalSession))
async def local_session(body: SessionBody, request: Request):
    """A browser of this computer trades its one-time code for a local session."""
    proof = _proof(request)
    if not peer_on_this_computer(request):
        raise HTTPException(status_code=403, detail=msg("A local session is given only to a browser of this computer"))
    if not proof.has_key or not proof.redeem_code(body.code.strip()):
        raise HTTPException(status_code=401, detail=msg("The sign-in code is not valid or has expired: open CarlEgid "
                                                        "again with its launcher"))
    return {"token": proof.new_session(), "expires_in": SESSION_MAX_AGE_S}


@router.post("/rotate", **typed(LocalKeyRotated))
async def rotate_key(request: Request, _owner: Access = Depends(require_owner),
                     services: SettingsView = Depends(get_services)):
    """A new local owner key: the local programs read it at their next request, the browsers open CarlEgid again."""
    proof = _proof(request)
    await asyncio.to_thread(proof.rotate, services.settings.paths.data_dir)
    return {"rotated": True}
