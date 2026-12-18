"""
FEAT-19: the owner's groups of accounts and what each may use (Settings > Users and network > Groups). Owner only:
every route has Depends(require_owner), a network user gets 403 before anything is read.

    GET    /api/groups          the groups (members, grants) and the choices: the accounts, the chat models, the tool
                                groups and the shared documents collections that can be limited
    POST   /api/groups          {name}: a new group, empty (no member, no limit)
    PUT    /api/groups/{id}     {name?, members?, grants?: {model?, tool_group?, collection?: [...]}}: each list given
                                replaces the old one; applied at the next tool call or turn (engine/security/auth/
                                user_groups.py)
    DELETE /api/groups/{id}     the group, its members and its grants
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.user_groups import UserGroup, UserGroupRemoved, UserGroups
from engine.api.dependencies import get_access, get_services, require_owner, recent_sign_in
from engine.core.service_views import ConversationStorage, ToolTurn
from engine.security.auth import user_groups
from engine.security.auth.access_policy import Access
from engine.security.auth.admin_people import audit

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/groups", tags=["groups"], dependencies=[Depends(require_owner)])


class GroupBody(BaseModel):
    name: str


class GroupChange(BaseModel):
    name: str | None = None
    members: list[str] | None = None
    grants: dict[str, list[str]] | None = None


@router.get("", **typed(UserGroups))
async def groups(services: ToolTurn = Depends(get_services)):
    users = await asyncio.to_thread(services.users.list_users)
    try:
        models = sorted({model.name for model in await services.models.list_models()})
    except Exception as exc:                            # the model server is down: the groups still show
        logger.info("Groups: the model list cannot be read (%s)", exc)
        models = []
    tool_groups = sorted({str(getattr(tool, "group", "") or "") for tool in services.tools.all()}
                         - user_groups.ALWAYS_TOOL_GROUPS - {""})
    names = {user["id"]: user.get("display_name") or user["username"] for user in users}
    return {"groups": await asyncio.to_thread(user_groups.listing, services),
            "users": [{"id": user["id"], "name": names[user["id"]], "owner": user.get("role") == "admin"}
                      for user in users],
            "models": models, "tool_groups": tool_groups,
            "collections": await asyncio.to_thread(_shared_collections, services, names)}


def _shared_collections(services: ConversationStorage, names: dict) -> list[dict]:
    """The documents collections shared with at least one account: the ones a group can limit (none without the
    documents feature)."""
    knowledge = getattr(services, "knowledge", None)
    if knowledge is None:
        return []
    return [{"id": row["id"], "name": row["name"], "owner": names.get(row["user_id"]) or "owner"}
            for row in knowledge.shared_collections()]


@router.post("", dependencies=[Depends(recent_sign_in)], **typed(UserGroup))
async def create_group(body: GroupBody, access: Access = Depends(get_access),
                       services: ConversationStorage = Depends(get_services)):
    try:
        group = await asyncio.to_thread(user_groups.create, services, body.name)
    except user_groups.GroupProblem as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    await asyncio.to_thread(audit, services, access.user_id, "group_create", {"group": group["id"]}, group["name"])
    return group


@router.put("/{group_id}", dependencies=[Depends(recent_sign_in)], **typed(UserGroup))
async def change_group(group_id: str, body: GroupChange, access: Access = Depends(get_access),
                       services: ConversationStorage = Depends(get_services)):
    try:
        group = await asyncio.to_thread(user_groups.update, services, group_id, body.members, body.grants, body.name)
    except LookupError:
        raise HTTPException(status_code=404, detail="no such group") from None
    except user_groups.GroupProblem as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    changed = [name for name, value in (("name", body.name), ("members", body.members), ("grants", body.grants))
               if value is not None]
    await asyncio.to_thread(audit, services, access.user_id, "group_change", {"group": group_id, "changed": changed},
                            f"{group['name']}: {', '.join(changed) or '-'}")      # PC-4.4: the admin's actions
    return group


@router.delete("/{group_id}", dependencies=[Depends(recent_sign_in)], **typed(UserGroupRemoved))
async def delete_group(group_id: str, access: Access = Depends(get_access),
                       services: ConversationStorage = Depends(get_services)):
    removed = await asyncio.to_thread(user_groups.delete, services, group_id)
    if removed:
        await asyncio.to_thread(audit, services, access.user_id, "group_delete", {"group": group_id}, group_id)
    return {"removed": removed}
