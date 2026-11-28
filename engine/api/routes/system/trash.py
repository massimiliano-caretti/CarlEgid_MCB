"""
CarlEgid's trash (engine/storage/trash.py): the approved deletes, recoverable for safety.trash_days.

  GET  /api/trash                      the entries still in the trash (optional ?conversation_id=)
  POST /api/trash/{entry_id}/restore   puts the entry back where it was (next to it when the name is taken)
  POST /api/trash/empty                removes every entry for good (the user's explicit action)

Reserved for the owner: the entries are files of this computer (the project, approved folders, HOME), which network
users cannot reach anyway.
"""

import asyncio

from fastapi import APIRouter, Depends, HTTPException

from engine.api.contracts import typed
from engine.api.contracts.owner_tools import TrashEmptied, TrashList, TrashRestored
from engine.api.dependencies import get_services, require_owner
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.storage.trash import Trash
from engine.core.service_views import SettingsView

router = APIRouter(prefix="/api/trash", tags=["trash"])


@router.get("", **typed(TrashList))
async def list_trash(conversation_id: str | None = None, access: Access = Depends(require_owner),
                     services: SettingsView = Depends(get_services)):
    trash = Trash.for_services(services)
    entries = await asyncio.to_thread(trash.list, conversation_id)
    return {"entries": entries, "days": trash.days}


@router.post("/empty", **typed(TrashEmptied))
async def empty_trash(access: Access = Depends(require_owner), services: SettingsView = Depends(get_services)):
    removed = await asyncio.to_thread(Trash.for_services(services).empty)
    return {"removed": removed}


@router.post("/{entry_id}/restore", **typed(TrashRestored))
async def restore_entry(entry_id: str, access: Access = Depends(require_owner),
                        services: SettingsView = Depends(get_services)):
    try:
        path = await asyncio.to_thread(Trash.for_services(services).restore, entry_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=msg("Trash entry not found")) from None
    except OSError as exc:
        raise HTTPException(status_code=409, detail=msg("The entry could not be restored: {error}", error=str(exc))) from exc
    return {"restored_to": path}
