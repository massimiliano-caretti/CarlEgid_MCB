"""DESK-05: the desktop agent's overlay routes (desktop_agent.overlay, engine/tools/desktop/overlay.py), apart from
desktop_capture.py (its size). The local owner only, route by route; 404 while desktop_agent.enabled or .overlay is off,
and nothing of the overlay is imported then.

  GET    /api/system/desktop-agent/overlay  DESK-05 (desktop_agent.overlay, engine/tools/desktop/overlay.py): the ink and
                                          the state in view; ?since=<version>&wait=<s> waits up to 25 s for a change,
                                          &lang= the interface's language (the X11 bar's words). DELETE .../overlay/ink
                                          clears it all, DELETE .../overlay/ink/{id} one item; PUT .../overlay/speed
                                          {speed}; PUT .../overlay/bar {show}; POST .../overlay/stop the desktop's
                                          priority stop; PUT .../overlay/view {visible, fence}: the
                                          interface's ink shown or not, the frame fence it honoured. The local owner
                                          only; 404 while desktop_agent.enabled or .overlay is off
"""

from __future__ import annotations

import sys

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.owner_tools import DesktopOverlay
from engine.api.dependencies import get_services, require_owner
from engine.core.i18n import msg
from engine.core.service_views import SettingsView
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/system", tags=["system"])
OWNER = [Depends(require_owner)]

class OverlaySpeedBody(BaseModel):
    speed: str


class OverlayBarBody(BaseModel):
    show: bool


class OverlayViewBody(BaseModel):
    visible: bool
    fence: int = 0


def _overlay(services: SettingsView, access: Access):
    section = getattr(services.settings, "desktop_agent", None)
    if not getattr(section, "enabled", False) or not getattr(section, "overlay", False):
        loaded = sys.modules.get("engine.tools.desktop.overlay")
        if loaded is not None:                    # switched off while it ran: the ink and its window gone now
            loaded.shutdown()
        raise HTTPException(status_code=404, detail=msg("The desktop overlay is off (desktop_agent.overlay)."))
    if not access.local:
        raise HTTPException(status_code=403, detail=msg("The desktop agent is controlled from this computer only."))
    from engine.tools.desktop import overlay

    if overlay.BOARD.settings is None:
        overlay.BOARD.settings = services.settings
        speed = str(getattr(section, "overlay_speed", "") or "")
        overlay.set_speed(speed)
    return overlay


@router.get("/desktop-agent/overlay", **typed(DesktopOverlay), dependencies=OWNER)
async def desktop_overlay(since: int = -1, wait: float = 0.0, lang: str = "", access: Access = Depends(require_owner),
                          services: SettingsView = Depends(get_services)):
    overlay = _overlay(services, access)
    if lang:
        overlay.BOARD.language = lang[:8]
    return await overlay.BOARD.wait(since, max(0.0, min(float(wait), 25.0))) if since >= 0 and wait > 0 \
        else overlay.BOARD.snapshot()


@router.delete("/desktop-agent/overlay/ink", **typed(DesktopOverlay), dependencies=OWNER)
async def clear_desktop_overlay(access: Access = Depends(require_owner), services: SettingsView = Depends(get_services)):
    overlay = _overlay(services, access)
    overlay.BOARD.clear()
    return overlay.BOARD.snapshot()


@router.delete("/desktop-agent/overlay/ink/{item_id}", **typed(DesktopOverlay), dependencies=OWNER)
async def clear_desktop_overlay_item(item_id: str, access: Access = Depends(require_owner),
                                     services: SettingsView = Depends(get_services)):
    overlay = _overlay(services, access)
    if not overlay.BOARD.clear(item_id):
        raise HTTPException(status_code=404, detail=msg("Nothing to clear: that ink is gone."))
    return overlay.BOARD.snapshot()


@router.put("/desktop-agent/overlay/speed", **typed(DesktopOverlay), dependencies=OWNER)
async def set_desktop_overlay_speed(body: OverlaySpeedBody, access: Access = Depends(require_owner),
                                    services: SettingsView = Depends(get_services)):
    overlay = _overlay(services, access)
    if not overlay.set_speed(body.speed):
        raise HTTPException(status_code=422, detail=msg("Unknown speed: deliberate, balanced or fast."))
    return overlay.BOARD.snapshot()


@router.put("/desktop-agent/overlay/bar", **typed(DesktopOverlay), dependencies=OWNER)
async def set_desktop_overlay_bar(body: OverlayBarBody, access: Access = Depends(require_owner),
                                  services: SettingsView = Depends(get_services)):
    overlay = _overlay(services, access)
    overlay.BOARD.set_status(bar=body.show)
    return overlay.BOARD.snapshot()


@router.post("/desktop-agent/overlay/stop", **typed(DesktopOverlay), dependencies=OWNER)
async def stop_desktop_overlay(access: Access = Depends(require_owner), services: SettingsView = Depends(get_services)):
    """The bar's Stop: the desktop's priority stop (stop.py, source "button"), the ink cleared first."""
    overlay = _overlay(services, access)
    overlay.window_event("stop")
    return overlay.BOARD.snapshot()


@router.put("/desktop-agent/overlay/view", **typed(DesktopOverlay), dependencies=OWNER)
async def desktop_overlay_view(body: OverlayViewBody, access: Access = Depends(require_owner),
                               services: SettingsView = Depends(get_services)):
    overlay = _overlay(services, access)
    overlay.browser_view(body.visible, body.fence)
    return overlay.BOARD.snapshot()
