"""
The desktop app capture on this computer, owner only (engine/tools/desktop/app_capture.py, A63-17): Settings shows it
next to the camera and screen settings.

  GET /api/system/desktop-capture   the switches (agent.desktop_app_capture, agent.desktop_background_input) and, for
                                    the window picture, the app's text and the background input: available /
                                    unavailable / not_verified with why. Read only: probing changes nothing
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from engine.api.contracts import typed
from engine.api.contracts.owner_tools import DesktopCaptureState
from engine.api.dependencies import get_services, require_owner
from engine.core.service_views import SettingsView

router = APIRouter(prefix="/api/system", tags=["system"], dependencies=[Depends(require_owner)])


@router.get("/desktop-capture", **typed(DesktopCaptureState))
async def desktop_capture_state(services: SettingsView = Depends(get_services)):
    from engine.tools.desktop.app_capture import capability

    return await capability(services.settings)
