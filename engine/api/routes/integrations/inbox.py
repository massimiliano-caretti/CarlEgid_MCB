"""
Results inbox (engine/assistant/scheduler/inbox.py): what ran while the person was away.

  GET  /api/inbox?unread=false          the person's items, newest first, and the unread count (the badge)
  POST /api/inbox/read                  {ids}: these items read (no ids = all of them)
  POST /api/inbox/{id}/dismiss          a draft left unposted (nothing is written anywhere)

Every user sees only their own items. Posting a draft of the forge bot is in engine/api/routes/integrations/forge_bot.py
(owner only, explicit confirmation).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.inbox import InboxItem, InboxList
from engine.api.dependencies import current_user_id, get_services
from engine.assistant.scheduler.inbox import DISMISSED, DRAFT
from engine.core.i18n import msg
from engine.core.service_views import Scheduling

router = APIRouter(prefix="/api/inbox", tags=["inbox"])


class ReadBody(BaseModel):
    ids: list[str] | None = None


def _inbox(services: Scheduling):
    inbox = getattr(services.scheduler, "inbox", None) if services.scheduler else None
    if inbox is None:
        raise HTTPException(status_code=503, detail=msg("The scheduler is not running"))
    return inbox


def own_item(services: Scheduling, item_id: str, user_id: str | None) -> dict:
    """The item when it is the caller's (404 otherwise: another person's item is never confirmed to exist)."""
    item = _inbox(services).get(item_id[:64])
    if item is None or item["user_id"] != user_id:
        raise HTTPException(status_code=404, detail=msg("Inbox item not found"))
    return item


@router.get("", **typed(InboxList))
async def inbox(unread: bool = False, user_id: str | None = Depends(current_user_id),
                services: Scheduling = Depends(get_services)):
    store = _inbox(services)
    return {"items": store.list(user_id, unread_only=unread), "unread": store.unread(user_id)}


@router.post("/read")
async def read_items(body: ReadBody, user_id: str | None = Depends(current_user_id),
                     services: Scheduling = Depends(get_services)):
    _inbox(services).mark_read(user_id, body.ids)
    return {"ok": True}


@router.post("/{item_id}/dismiss", **typed(InboxItem))
async def dismiss(item_id: str, user_id: str | None = Depends(current_user_id),
                  services: Scheduling = Depends(get_services)):
    item = own_item(services, item_id, user_id)
    claimed = _inbox(services).claim(item["id"], DRAFT, DISMISSED)
    if claimed is None:
        raise HTTPException(status_code=409, detail=msg("This draft was already posted or dismissed"))
    return claimed
