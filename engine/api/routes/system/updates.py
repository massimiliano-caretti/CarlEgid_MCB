"""
Settings > Updates, owner only (docs/UPDATES.md): CarlEgid asks its own GitHub repository what is new and, on a click,
updates this copy (engine/app/updates.py the check, engine/app/update_apply.py the update).

  GET    /api/system/updates          this version, the last check, the last update and updates.notify (no network);
                                      signature_note while config/allowed_signers lists no release key (shown, blocks nothing)
  PUT    /api/system/updates/notify   {on}: updates.notify (FEAT-2, off by default: it contacts GitHub), written into
                                      config/settings.local.yaml and applied at once
  POST   /api/system/updates/check    asks GitHub now (git fetch origin main): what is new, what blocks it
  POST   /api/system/updates/apply    {target}: checks again (the commit must still be the one the owner saw), takes a
                                      safety backup of the data folder, then the update starts: it waits until nobody
                                      chats, restarts CarlEgid on the new code and undoes itself when that fails
  POST   /api/system/updates/back     {target}: back to the version before the last update (status.back), by the same
                                      steps and with the same safety backup; the data stay as they are
  DELETE /api/system/updates/apply    cancels an update still waiting
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.owner_tools import UpdateApply, UpdateCheck, UpdateStatus
from engine.api.dependencies import get_services, require_owner
from engine.core.i18n import msg
from engine.core.service_views import BackupAccess

router = APIRouter(prefix="/api/system", tags=["system"], dependencies=[Depends(require_owner)])


class ApplyBody(BaseModel):
    target: str                         # the remote_head of the check the owner read; the target of status.back


class NotifyBody(BaseModel):
    on: bool


NOTIFY_BACKUP_TAG = "updates-notify"


@router.get("/updates", **typed(UpdateStatus))
async def update_status(services: BackupAccess = Depends(get_services)):
    from engine.app import update_apply, updates
    from engine.core import version

    data_dir = services.settings.paths.data_dir
    return {"version": version.current(), "check": updates.last_check(data_dir), "apply": update_apply.status(data_dir),
            "back": await asyncio.to_thread(update_apply.way_back, data_dir),
            "notify": updates.notify_on(services.settings),
            "signature_note": updates.signature_note()}


@router.put("/updates/notify", **typed(UpdateStatus))
async def update_notify(body: NotifyBody, services: BackupAccess = Depends(get_services)):
    """updates.notify on or off: the owner's settings.local.yaml (a copy of the old file kept), applied at once."""
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path
    from engine.core.settings.local_edit import write_local_values

    settings = services.settings
    try:
        await asyncio.to_thread(write_local_values, [(("updates", "notify"), body.on)], local_config_path(config_file()),
                                settings.paths.data_dir / "settings_backups", NOTIFY_BACKUP_TAG)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from None
    settings.updates.notify = body.on                  # no restart needed: the daily job reads it at every look
    return await update_status(services)


@router.post("/updates/check", **typed(UpdateCheck))
async def update_check(services: BackupAccess = Depends(get_services)):
    from engine.app import updates

    return await asyncio.to_thread(updates.check, services.settings.paths.data_dir)


@router.post("/updates/apply", **typed(UpdateApply))
async def update_apply_now(body: ApplyBody, services: BackupAccess = Depends(get_services)):
    from engine.app import update_apply, updates

    data_dir = services.settings.paths.data_dir
    running = update_apply.status(data_dir)
    if running.get("state") in update_apply.ACTIVE:
        return running
    found = await asyncio.to_thread(updates.check, data_dir)
    if found.get("remote_head") != body.target:
        raise HTTPException(status_code=409, detail=msg("GitHub has changed since your check: read what is new again "
                                                        "before updating."))
    if not found.get("can_update"):
        first = (found.get("blockers") or [found.get("error") or {}])[0] or {}
        raise HTTPException(status_code=409, detail=msg("The update cannot start: {reason}",
                                                        reason=first.get("text") or found.get("state")))
    backup = await _safety_backup(services)
    state = update_apply.schedule(data_dir, body.target, found.get("remote_version") or "")
    return {**state, "backup": backup}


async def _safety_backup(services: BackupAccess) -> str:
    """The data folder's backup before the code changes: its name; without it nothing starts."""
    try:
        return (await asyncio.to_thread(services.backups.create_backup)).get("name", "")
    except Exception as exc:                      # an encrypted backup without its passphrase, a full disk...
        raise HTTPException(status_code=409, detail=msg("The safety backup before the update failed: {error}",
                                                        error=str(exc))) from exc


@router.post("/updates/back", **typed(UpdateApply))
async def update_back(body: ApplyBody, services: BackupAccess = Depends(get_services)):
    from engine.app import update_apply

    data_dir = services.settings.paths.data_dir
    running = update_apply.status(data_dir)
    if running.get("state") in update_apply.ACTIVE:
        return running
    found = await asyncio.to_thread(update_apply.way_back, data_dir)
    if not found or found["target"] != body.target or found["migrated"]:
        raise HTTPException(status_code=409, detail=msg("This copy has changed since its last update: it cannot go "
                                                        "back by itself."))
    backup = await _safety_backup(services)
    return {**update_apply.schedule(data_dir, found["target"], found["version"], back=True), "backup": backup}


@router.delete("/updates/apply", **typed(UpdateApply))
async def update_cancel(services: BackupAccess = Depends(get_services)):
    from engine.app import update_apply

    return update_apply.cancel(services.settings.paths.data_dir)


__all__ = ["router"]
