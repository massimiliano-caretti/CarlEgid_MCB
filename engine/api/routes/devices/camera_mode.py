"""
Camera mode routes: settings for the interface, upload of the frames that go with a message, highlight boxes.

The camera (or the screen shared through the browser) is the user's own device (a browser permission): network
users can use it too, the frame only becomes an attachment of THEIR chat. No computer access is involved.

Sources of a frame: message / snapshot / commentary from the camera; screen / screen_commentary from a shared
screen (larger frames, interface.screen_frame_max_px). Both commentaries are rate-limited per user.
"""

import asyncio
import math
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile

from engine.api.contracts import typed
from engine.api.contracts.device_inputs import CameraSettings, HighlightBoxes
from engine.api.contracts.records import StoredFile
from engine.api.dependencies import current_user_id, get_services, owned_conversation
from engine.security.auth.access_policy import client_host
from engine.core.i18n import msg
from engine.storage.camera_frames import CommentaryRateLimiter, InvalidFrameError, prepare_frame, save_camera_frame
from engine.core.service_views import ChatMedia, ConversationStorage, SettingsView

router = APIRouter(prefix="/api/camera", tags=["camera"])

MAX_FRAME_BYTES = 8 * 1024 * 1024
_commentary_limiter = CommentaryRateLimiter()
COMMENTARY_SOURCES = {"commentary": "camera", "screen_commentary": "screen"}
SCREEN_SOURCES = {"screen", "screen_commentary"}
_boxes_in_flight: set[str] = set()        # one highlight-box request at a time per user (each is a vision call)


@router.get("/settings", **typed(CameraSettings))
async def camera_settings(services: SettingsView = Depends(get_services)):
    interface = services.settings.interface
    return {
        "keep_frames": interface.camera_keep_frames,
        "frame_max_px": interface.camera_frame_max_px,
        "thumbnail_px": interface.camera_thumbnail_px,
        "commentary_min_interval_s": interface.camera_commentary_min_interval_s,
        "commentary_inactivity_s": interface.camera_commentary_inactivity_s,
        "screen_frame_max_px": interface.screen_frame_max_px,
        "highlight_boxes": interface.camera_highlight_boxes,
    }


@router.post("/frame", **typed(StoredFile))
async def upload_frame(request: Request, conversation_id: str = Form(...), file: UploadFile = File(...),
                       keep: bool | None = Form(None),
                       source: Literal["message", "snapshot", "commentary", "screen", "screen_commentary"] = Form("message"),
                       user_id: str | None = Depends(current_user_id), services: ConversationStorage = Depends(get_services)):
    """A frame that goes with a message: validated, downscaled, saved as an image attachment of the chat."""
    owned_conversation(services, conversation_id, user_id)
    interface = services.settings.interface
    if source in COMMENTARY_SOURCES:
        # Camera and screen commentaries are limited separately (both may be on at once)
        key = f"{user_id or f'guest:{client_host(request)}'}:{COMMENTARY_SOURCES[source]}"
        wait = _commentary_limiter.retry_after(key, interface.camera_commentary_min_interval_s)
        if wait:
            raise HTTPException(status_code=429, detail=msg("Live commentary is too frequent: wait {seconds} seconds",
                                                            seconds=math.ceil(wait)))
    data = await file.read(MAX_FRAME_BYTES + 1)
    if len(data) > MAX_FRAME_BYTES:
        raise HTTPException(status_code=413, detail=msg("File too large"))
    keep_frame = interface.camera_keep_frames if keep is None else keep
    screen = source in SCREEN_SOURCES
    try:
        return await asyncio.to_thread(save_camera_frame, services.files, conversation_id, data, keep_frame,
                                       interface.screen_frame_max_px if screen else interface.camera_frame_max_px,
                                       "screen" if screen else "camera")
    except InvalidFrameError as exc:
        raise HTTPException(status_code=400, detail=msg("The camera frame is not a valid image")) from exc


@router.post("/boxes", **typed(HighlightBoxes))
async def highlight_boxes(request: Request, conversation_id: str = Form(...), question: str = Form(...),
                          file: UploadFile = File(...), source: Literal["camera", "screen"] = Form("camera"),
                          user_id: str | None = Depends(current_user_id), services: ChatMedia = Depends(get_services)):
    """
    Boxes around what a "which one / where" question points at, on the frame the user just sent (per user: the chat
    must be theirs). The frame is not stored; one vision call; {"boxes": []} when the model gives nothing valid.
    """
    from engine.assistant.highlight_boxes import locate

    owned_conversation(services, conversation_id, user_id)
    data = await file.read(MAX_FRAME_BYTES + 1)
    if len(data) > MAX_FRAME_BYTES:
        raise HTTPException(status_code=413, detail=msg("File too large"))
    interface = services.settings.interface
    max_px = interface.screen_frame_max_px if source == "screen" else interface.camera_frame_max_px
    try:
        jpeg = await asyncio.to_thread(prepare_frame, data, max_px)
    except InvalidFrameError as exc:
        raise HTTPException(status_code=400, detail=msg("The camera frame is not a valid image")) from exc
    key = user_id or f"guest:{client_host(request)}"
    if key in _boxes_in_flight:
        raise HTTPException(status_code=429, detail=msg("Highlight boxes are already being computed: wait a moment"))
    _boxes_in_flight.add(key)
    try:
        return {"boxes": await locate(services.vision, jpeg, question)}
    finally:
        _boxes_in_flight.discard(key)
