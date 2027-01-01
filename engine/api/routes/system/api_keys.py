"""
Per-user API keys (Settings > Integrations > API keys): engine/security/auth/api_keys.py.

  GET    /api/api-keys            the user's keys (prefix, scope, expiry, last used; never the key)
  GET    /api/api-keys/targets    what the scopes with an object can name: the user's projects, collections, automations
  POST   /api/api-keys            new key {name, scope, target, expires_in_days}; the plain key is in the answer ONLY here
  DELETE /api/api-keys/{id}       revokes the key at once

Every route is per user: each one sees and revokes only their own keys (the owner at this computer without an
account has the guest's keys). A key can name only an object its user may use: their project (or one shared with
them), their own collection, their own automation.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.owner_tools import ApiKeyCreated, ApiKeyList
from engine.api.dependencies import get_access, get_services, recent_sign_in
from engine.security.auth.access_policy import Access
from engine.security.auth.api_keys import (
    MAX_EXPIRY_DAYS,
    SCOPE_COLLECTION,
    SCOPE_PROJECT,
    SCOPE_TRIGGER,
    SCOPES,
    TARGET_SCOPES,
)
from engine.core.i18n import msg
from engine.core.service_views import ChatAgenda, ConversationStorage, Scheduling

router = APIRouter(prefix="/api/api-keys", tags=["api keys"])


class ApiKeyBody(BaseModel):
    name: str = ""
    scope: str = "full"
    target: str | None = None
    expires_in_days: int | None = None          # None / 0 = never


def _store(services: ConversationStorage):
    if services.api_keys is None:
        raise HTTPException(status_code=503, detail=msg("API keys are not available"))
    return services.api_keys


def _automations(services: Scheduling, user_id: str | None) -> list[dict]:
    scheduler = getattr(services, "scheduler", None)
    if scheduler is None:
        return []
    return [task for task in scheduler.tasks.list(user_id) if task["kind"] == "agent_task"]


def _target_allowed(services: ChatAgenda, scope: str, target: str, user_id: str | None) -> bool:
    if scope == SCOPE_PROJECT:
        return services.projects.can_use(services.projects.get(target), user_id)
    if scope == SCOPE_COLLECTION:
        knowledge = getattr(services, "knowledge", None)
        return bool(knowledge is not None and knowledge.get_collection(target, user_id))
    if scope == SCOPE_TRIGGER:
        return any(task["id"] == target for task in _automations(services, user_id))
    return False


@router.get("", **typed(ApiKeyList))
async def list_keys(access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    return {"keys": _store(services).list(access.user_id), "scopes": list(SCOPES)}


@router.get("/targets")
async def key_targets(access: Access = Depends(get_access), services: ChatAgenda = Depends(get_services)):
    knowledge = getattr(services, "knowledge", None)
    collections = knowledge.list_collections(access.user_id) if knowledge is not None else []
    return {
        "project": [{"id": p["id"], "name": p["name"]} for p in services.projects.list(access.user_id)],
        "collection": [{"id": c["id"], "name": c["name"]} for c in collections
                       if "shared_by" not in c],                   # only own collections (see engine/security/auth/api_keys.py)
        "trigger": [{"id": t["id"], "name": t["title"], "inbound_trigger": bool(t.get("inbound_trigger"))}
                    for t in _automations(services, access.user_id)],
    }


@router.post("", dependencies=[Depends(recent_sign_in)], **typed(ApiKeyCreated))
async def create_key(body: ApiKeyBody, access: Access = Depends(get_access), services: ChatAgenda = Depends(get_services)):
    store = _store(services)
    if body.scope not in SCOPES:
        raise HTTPException(status_code=400, detail=msg("Invalid scope: {scope}", scope=body.scope))
    target = (body.target or "").strip() or None
    if body.scope in TARGET_SCOPES:
        if not target or not _target_allowed(services, body.scope, target, access.user_id):
            raise HTTPException(status_code=404, detail=msg("This scope needs one of your projects, collections or automations"))
    else:
        target = None
    days = body.expires_in_days or None
    if days is not None and not 1 <= days <= MAX_EXPIRY_DAYS:
        raise HTTPException(status_code=400, detail=msg("Invalid expiry"))
    try:
        record, key = store.create(access.user_id, body.name, body.scope, target, days)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=msg("The key could not be created: {reason}", reason=str(exc))) from exc
    return {"key": key, "record": record}


@router.delete("/{key_id}")
async def revoke_key(key_id: str, access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    if not _store(services).revoke(key_id, access.user_id):
        raise HTTPException(status_code=404, detail=msg("API key not found"))
    return {"revoked": True}
