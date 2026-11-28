"""
"To do for you" routes (engine/memory/user_actions/): the things the user has to do, their sidebar badge and panel
and the "Add to your to-do list?" cards of the chat.

  GET    /api/user-actions                   items of the user (?status=open|proposed|done|dismissed|all, ?project_id=)
                                             with the outcome of their checks ("looks done") for the owner
  GET    /api/user-actions/summary           counts for the sidebar badge
  GET    /api/user-actions/{id}              one item (the card reads its state)
  POST   /api/user-actions                   new item written by the user in the panel
  PATCH  /api/user-actions/{id}              edit title / details / command / why / priority / due
  POST   /api/user-actions/{id}/accept       Add (a proposal becomes an open item)
  POST   /api/user-actions/{id}/done         Done
  POST   /api/user-actions/{id}/dismiss      Dismiss
  POST   /api/user-actions/{id}/reopen       back to open
  POST   /api/user-actions/{id}/snooze       {"days": 1} hidden from the reminders until then

Every user sees only their own items. Checks of the host computer (programs on PATH, Ollama tuning) run only for the
owner, never for network users.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.memory import UserAction, UserActionSummary
from engine.api.dependencies import current_user_id, get_access, get_services
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.core.service_views import MemoryKnowledge, ModelAccess, ModelMemory

router = APIRouter(prefix="/api/user-actions", tags=["user-actions"])


class ItemBody(BaseModel):
    title: str = ""
    details: str = ""
    command: str = ""
    why: str = ""
    priority: str = "normal"
    due: str | None = None
    project_id: str | None = None


class EditBody(BaseModel):
    title: str | None = None
    details: str | None = None
    command: str | None = None
    why: str | None = None
    priority: str | None = None
    due: str | None = None


class SnoozeBody(BaseModel):
    days: float = 1.0


def _store(services: MemoryKnowledge):
    from engine.memory.user_actions import user_action_store
    return user_action_store(services)


def _owned(services: MemoryKnowledge, item_id: str, user_id: str | None) -> dict:
    item = _store(services).get(item_id)
    if not item or item.get("user_id") != user_id:
        raise HTTPException(status_code=404, detail=msg("To-do item not found"))
    return item


async def _shown(services: ModelAccess, item: dict, access: Access) -> dict:
    from engine.memory.user_actions import with_detection
    return (await with_detection(services, [item], restricted=access.restricted))[0]


@router.get("", **typed(list[UserAction]))
async def list_items(status: str = "open", project_id: str | None = None, user_id: str | None = Depends(current_user_id),
                     access: Access = Depends(get_access), services: ModelMemory = Depends(get_services)):
    from engine.memory.user_actions import STATUSES, with_detection

    if status != "all" and status not in STATUSES:
        raise HTTPException(status_code=400, detail=msg("Unknown status: {status}", status=status))
    items = _store(services).list(user_id, None if status == "all" else status, project_id=project_id)
    return await with_detection(services, items, restricted=access.restricted)


@router.get("/summary", **typed(UserActionSummary))
async def summary(user_id: str | None = Depends(current_user_id), services: MemoryKnowledge = Depends(get_services)):
    from engine.memory.user_actions import enabled
    return {"enabled": enabled(services), **_store(services).open_count(user_id)}


@router.get("/{item_id}", **typed(UserAction))
async def get_item(item_id: str, user_id: str | None = Depends(current_user_id), access: Access = Depends(get_access),
                   services: ModelMemory = Depends(get_services)):
    return await _shown(services, _owned(services, item_id, user_id), access)


@router.post("", **typed(UserAction))
async def create_item(body: ItemBody, user_id: str | None = Depends(current_user_id), access: Access = Depends(get_access),
                      services: ModelMemory = Depends(get_services)):
    try:
        item, _ = _store(services).create(user_id, body.title, details=body.details, command=body.command, why=body.why,
                                          priority=body.priority, due=body.due, project_id=body.project_id, origin="user")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await _shown(services, item, access)


@router.patch("/{item_id}", **typed(UserAction))
async def edit_item(item_id: str, body: EditBody, user_id: str | None = Depends(current_user_id),
                    access: Access = Depends(get_access), services: ModelMemory = Depends(get_services)):
    _owned(services, item_id, user_id)
    fields = {key: value for key, value in body.model_dump().items() if value is not None}
    if "title" in fields and not fields["title"].strip():
        raise HTTPException(status_code=400, detail=msg("The to-do item needs a title"))
    for key in ("title", "details", "why"):        # edited text is the user's own: no translation template any more
        if key in fields:
            fields[f"{key}_key"], fields[f"{key}_params"] = None, None
    try:
        item = _store(services).update(item_id, **fields)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await _shown(services, item, access)


async def _set_status(item_id: str, status: str, user_id, access, services: ModelMemory) -> dict:
    _owned(services, item_id, user_id)
    return await _shown(services, _store(services).set_status(item_id, status), access)


@router.post("/{item_id}/accept", **typed(UserAction))
async def accept(item_id: str, user_id: str | None = Depends(current_user_id), access: Access = Depends(get_access),
                 services: ModelMemory = Depends(get_services)):
    from engine.memory.user_actions import OPEN
    return await _set_status(item_id, OPEN, user_id, access, services)


@router.post("/{item_id}/reopen", **typed(UserAction))
async def reopen(item_id: str, user_id: str | None = Depends(current_user_id), access: Access = Depends(get_access),
                 services: ModelMemory = Depends(get_services)):
    from engine.memory.user_actions import OPEN
    return await _set_status(item_id, OPEN, user_id, access, services)


@router.post("/{item_id}/done", **typed(UserAction))
async def done(item_id: str, user_id: str | None = Depends(current_user_id), access: Access = Depends(get_access),
               services: ModelMemory = Depends(get_services)):
    from engine.memory.user_actions import DONE
    return await _set_status(item_id, DONE, user_id, access, services)


@router.post("/{item_id}/dismiss", **typed(UserAction))
async def dismiss(item_id: str, user_id: str | None = Depends(current_user_id), access: Access = Depends(get_access),
                  services: ModelMemory = Depends(get_services)):
    from engine.memory.user_actions import DISMISSED
    return await _set_status(item_id, DISMISSED, user_id, access, services)


@router.post("/{item_id}/snooze", **typed(UserAction))
async def snooze(item_id: str, body: SnoozeBody, user_id: str | None = Depends(current_user_id),
                 access: Access = Depends(get_access), services: ModelMemory = Depends(get_services)):
    _owned(services, item_id, user_id)
    if not 0 < body.days <= 365:
        raise HTTPException(status_code=400, detail=msg("Snooze between one hour and a year"))
    return await _shown(services, _store(services).snooze(item_id, body.days), access)
