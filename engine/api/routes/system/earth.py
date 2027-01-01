"""
The live data of the "Earth from orbit" wallpaper (engine/integrations/earth_live.py), for any user of the interface:

  GET /api/earth/iss       the ISS's latest two-line elements (Celestrak, cached 6 h; the kept ones when offline)
  GET /api/earth/clouds    today's clouds and snow as a PNG (NASA GIBS, five satellites, one file a day)

404 while interface.earth_live is off (the wallpaper then flies its own orbit and draws its own clouds), 503 when the
data cannot be fetched and none is kept.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from engine.api.contracts import typed
from engine.api.contracts.integrations import IssElements
from engine.api.dependencies import get_access, get_services
from engine.core.service_views import SettingsView
from engine.integrations import earth_live
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/earth", tags=["earth"])


def _enabled(services: SettingsView) -> None:
    if not earth_live.enabled(services.settings):
        raise HTTPException(status_code=404, detail="The Earth wallpaper's live data is off (interface.earth_live)")


@router.get("/iss", **typed(IssElements))
async def iss(access: Access = Depends(get_access), services: SettingsView = Depends(get_services)):
    _enabled(services)
    try:
        return await earth_live.iss_elements(services.settings)
    except earth_live.EarthDataError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/clouds")
async def clouds(access: Access = Depends(get_access), services: SettingsView = Depends(get_services)):
    _enabled(services)
    try:
        path = await earth_live.clouds_file(services.settings)
    except earth_live.EarthDataError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=3600",
                                                               "X-Content-Type-Options": "nosniff"})
