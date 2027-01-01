"""
Slice viewer routes (interface/js/components/medimage_view.js): the volumes cached by the medical tools
(engine/formats/medical_imaging/viewer.py) drawn one slice at a time.

  GET /api/medimaging/volumes/{token}            shape, spacing, slice counts per plane, presets, window of the file
  GET /api/medimaging/volumes/{token}/slice.png  ?plane=axial|coronal|sagittal|frame &index=0.. &preset= or
                                                 &center= &width= -> PNG (the window used in X-Window-* headers)

Access: per user. The volume belongs to the chat that produced it; only the owner of that chat gets it (another
user, a guest: 404, the route never reveals that it exists). The token is random, but it is not the permission:
the ownership is checked on every request. Health data: no caching outside this computer (Cache-Control private).
"""

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from engine.api.dependencies import current_user_id, get_services, owned_conversation
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage

router = APIRouter(prefix="/api/medimaging", tags=["medimaging"])
HEADERS = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}


def _owned_meta(services: ConversationStorage, token: str, user_id: str | None) -> dict:
    from engine.formats.medical_imaging.viewer import load_meta

    meta = load_meta(services.settings, token)
    if meta is None:
        raise HTTPException(status_code=404, detail=msg("Not found"))
    owned_conversation(services, meta.get("conversation_id", ""), user_id)
    return meta


@router.get("/volumes/{token}")
async def volume_info(token: str, user_id: str | None = Depends(current_user_id),
                      services: ConversationStorage = Depends(get_services)):
    from engine.formats.medical_imaging import NOTICE
    from engine.formats.medical_imaging.viewer import public_meta

    meta = _owned_meta(services, token, user_id)
    return {**public_meta(meta), "notice": NOTICE}


@router.get("/volumes/{token}/slice.png")
async def volume_slice(token: str, plane: str = "axial", index: int | None = None, preset: str | None = None,
                       center: float | None = None, width: float | None = None,
                       user_id: str | None = Depends(current_user_id), services: ConversationStorage = Depends(get_services)):
    from engine.formats.medical_imaging import MedImagingError
    from engine.formats.medical_imaging.viewer import render_slice

    meta = _owned_meta(services, token, user_id)
    if width is not None and width <= 0:
        raise HTTPException(status_code=400, detail=msg("The window width must be positive"))
    try:
        data, window = await asyncio.to_thread(render_slice, services.settings, meta, plane, index, preset, center, width)
    except MedImagingError as exc:
        raise HTTPException(status_code=410, detail=str(exc)) from exc
    headers = {**HEADERS, "X-Window-Center": f"{window['center']:.6g}", "X-Window-Width": f"{window['width']:.6g}",
               "X-Window-Source": window["source"]}
    return Response(data, media_type="image/png", headers=headers)
