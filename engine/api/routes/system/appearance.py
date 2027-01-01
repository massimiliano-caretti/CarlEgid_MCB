"""
Each user's look of the interface (UNS-20, engine/storage/user_appearance.py), from Settings > Appearance, the user
menu and the appearance step of the first start (interface/js/components/appearance_editor.js); read by the browser
when it is idle after start-up (interface/js/components/appearance_sync.js), so the same look follows the user to
every browser and device.

  GET    /api/appearance           the saved choices (None when nothing is saved yet), the welcome flag, the picture
  PUT    /api/appearance           {appearance?, welcomed?}: unknown settings and values are dropped
  GET    /api/appearance/picture   the user's own wallpaper (their file only)
  PUT    /api/appearance/picture   multipart `picture`: PNG, JPEG, WebP or GIF (checked by its bytes), at most 8 MB;
                                   the picture before goes to the Trash
  DELETE /api/appearance/picture   the picture to the Trash

A guest from the network (no account) reads nothing and saves nothing: the guest's look stays in their browser.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.appearance import AppearanceView
from engine.api.dependencies import get_access, get_services
from engine.core.i18n import msg
from engine.core.service_views import SettingsView
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/appearance", tags=["appearance"])


class AppearanceBody(BaseModel):
    appearance: dict | None = None
    welcomed: bool | None = None


def _anonymous(access: Access) -> bool:
    return access.restricted and not access.user_id


def _view(settings, access: Access) -> dict:
    from engine.storage import user_appearance           # on first use: nothing more at start-up

    if _anonymous(access):
        return {"appearance": None, "updated_at": None, "welcomed": False, "picture": None, "can_save": False}
    saved = user_appearance.load(settings, access.user_id)
    return {"appearance": saved["appearance"] if saved else None, "updated_at": saved["updated_at"] if saved else None,
            "welcomed": bool(saved and saved["welcomed"]), "can_save": True,
            "picture": user_appearance.picture_version(settings, access.user_id)}


def _writer(access: Access) -> None:
    if _anonymous(access):
        raise HTTPException(status_code=403, detail=msg("Sign in to keep your appearance"))


@router.get("", **typed(AppearanceView))
async def appearance(access: Access = Depends(get_access), services: SettingsView = Depends(get_services)):
    return _view(services.settings, access)


@router.put("", **typed(AppearanceView))
async def save_appearance(body: AppearanceBody, access: Access = Depends(get_access),
                          services: SettingsView = Depends(get_services)):
    _writer(access)
    from engine.storage import user_appearance

    user_appearance.save(services.settings, access.user_id, body.appearance, body.welcomed)
    return _view(services.settings, access)


@router.get("/picture")
async def picture(access: Access = Depends(get_access), services: SettingsView = Depends(get_services)):
    """The user's own wallpaper, never anyone else's."""
    from fastapi.responses import FileResponse

    from engine.storage import user_appearance

    found = None if _anonymous(access) else user_appearance.picture(services.settings, access.user_id)
    if found is None:
        raise HTTPException(status_code=404, detail=msg("No picture saved"))
    path, media_type = found
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "private, no-cache",
                                                              "X-Content-Type-Options": "nosniff"})


@router.put("/picture", **typed(AppearanceView))
async def save_picture(picture: UploadFile = File(...), access: Access = Depends(get_access),
                       services: SettingsView = Depends(get_services)):
    _writer(access)
    from engine.storage import user_appearance

    data = await picture.read(user_appearance.MAX_PICTURE_BYTES + 1)
    try:
        await asyncio.to_thread(user_appearance.save_picture, services.settings, access.user_id, data)
    except ValueError as exc:
        if str(exc) == "too large":
            raise HTTPException(status_code=413, detail=msg("The picture is too large (at most {mb} MB)",
                                                            mb=user_appearance.MAX_PICTURE_BYTES // (1024 * 1024))) from exc
        raise HTTPException(status_code=400, detail=msg("Not a picture: PNG, JPEG, WebP or GIF")) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=msg("The picture before could not be kept in the Trash")) from exc
    return _view(services.settings, access)


@router.delete("/picture", **typed(AppearanceView))
async def remove_picture(access: Access = Depends(get_access), services: SettingsView = Depends(get_services)):
    _writer(access)
    from engine.storage import user_appearance

    try:
        await asyncio.to_thread(user_appearance.remove_picture, services.settings, access.user_id)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=msg("The picture could not be moved to the Trash")) from exc
    return _view(services.settings, access)
