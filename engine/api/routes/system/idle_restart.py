"""
The guarded restart, owner only (engine/app/idle_restart.py): CarlEgid restarts once nobody chats and no person sleeps.

  GET    /api/system/restart-when-idle   the last request's state (waiting, with what it waits for, restarting, done...)
  POST   /api/system/restart-when-idle   asks for it (the one already waiting when there is one)
  DELETE /api/system/restart-when-idle   cancels a waiting one
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from engine.api.contracts import typed
from engine.api.contracts.owner_tools import IdleRestart
from engine.api.dependencies import get_services, require_owner
from engine.core.service_views import SettingsView

router = APIRouter(prefix="/api/system", tags=["system"], dependencies=[Depends(require_owner)])


@router.get("/restart-when-idle", **typed(IdleRestart))
async def restart_state(services: SettingsView = Depends(get_services)):
    from engine.app import idle_restart

    return idle_restart.status(services.settings.paths.data_dir)


@router.post("/restart-when-idle", **typed(IdleRestart))
async def restart_when_idle(services: SettingsView = Depends(get_services)):
    from engine.app import idle_restart

    return idle_restart.schedule(services.settings.paths.data_dir)


@router.delete("/restart-when-idle", **typed(IdleRestart))
async def cancel_restart(services: SettingsView = Depends(get_services)):
    from engine.app import idle_restart

    return idle_restart.cancel(services.settings.paths.data_dir)
