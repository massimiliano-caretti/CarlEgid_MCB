"""
Security cameras of the cameras agent (engine/domains/everyday/cameras): the camera list and the live view. OWNER ONLY: network users
never see the cameras nor their streams.

    GET /api/cameras                  the cameras added (no secret) and whether ffmpeg is available
    GET /api/cameras/{id}/live        live view: MJPEG (multipart/x-mixed-replace) produced by ffmpeg from the RTSP
                                      stream, at cameras.live_fps, stopped after cameras.live_max_minutes or when the
                                      page closes; at most MAX_LIVE views at once. Nothing is recorded.

Not the user's own webcam (routes_camera.py, camera mode of the chat).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from engine.api.contracts import typed
from engine.api.contracts.device_inputs import SecurityCameras
from engine.api.dependencies import get_services, require_owner
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/cameras", tags=["cameras"])

MAX_LIVE = 2
CHUNK = 64 * 1024
_live: set[object] = set()                 # one token per live view being streamed


def _ffmpeg() -> str:
    from engine.core.platform.program_paths import which
    found = which("ffmpeg")
    return str(found) if found else ""


@router.get("", **typed(SecurityCameras))
async def list_cameras(access: Access = Depends(require_owner), services: SettingsView = Depends(get_services)):
    from engine.domains.everyday.cameras.store import CameraStore

    store = CameraStore.for_services(services)
    return {"cameras": [c.public(store.has_credentials(c.id)) for c in store.all()], "live": bool(_ffmpeg())}


async def _stream(args: list[str], seconds: float):
    """
    ffmpeg's MJPEG output, until the time limit or the client leaves (the process is always killed, the PyAV feed of
    an authenticated stream always stopped and closed). The slot is taken before the first await, so views opened at
    the same moment can never start more than MAX_LIVE ffmpeg; a camera that stops sending frames does not hold the
    view past its time limit.
    """
    if len(_live) >= MAX_LIVE:
        return                                        # another view took the last slot meanwhile
    slot = object()
    _live.add(slot)
    from engine.domains.everyday.cameras import ffmpeg as ff

    process = feed = None
    deadline = time.monotonic() + seconds
    try:
        process, feed = await ff.spawn(args, stderr=asyncio.subprocess.DEVNULL)    # credentials never in argv (I176)
        while (left := deadline - time.monotonic()) > 0:
            try:
                chunk = await asyncio.wait_for(process.stdout.read(CHUNK), timeout=left)
            except asyncio.TimeoutError:
                break
            if not chunk:
                break
            yield chunk
    finally:
        _live.discard(slot)
        if process is not None:
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
            await process.wait()
        if feed is not None:
            await feed.finish()


@router.get("/{camera_id}/live")
async def live_view(camera_id: str, access: Access = Depends(require_owner),
                    services: SettingsView = Depends(get_services)):
    from engine.domains.everyday.cameras import ffmpeg as ff
    from engine.domains.everyday.cameras.store import CameraStore
    from engine.domains.everyday.cameras.tools import settings_of

    store = CameraStore.for_services(services)
    camera = store.get(camera_id)
    if camera is None or not camera.rtsp_url:
        raise HTTPException(status_code=404, detail=msg("Camera not found"))
    program = _ffmpeg()
    if not program:
        raise HTTPException(status_code=503, detail=msg("FFmpeg is not installed: the live view needs it"))
    if len(_live) >= MAX_LIVE:
        raise HTTPException(status_code=429, detail=msg("Too many live views open: close one first"))
    config = settings_of(services)
    args = ff.live_args(program, store.stream_url(camera), int(config.live_fps), transport=config.rtsp_transport)
    return StreamingResponse(_stream(args, max(1, int(config.live_max_minutes)) * 60.0),
                             media_type=f"multipart/x-mixed-replace;boundary={ff.LIVE_BOUNDARY}",
                             headers={"Cache-Control": "no-store"})
