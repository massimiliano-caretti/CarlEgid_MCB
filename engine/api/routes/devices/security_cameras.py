"""
Security cameras of the cameras agent (engine/domains/everyday/cameras): the camera list, the live view and the live
sessions with an HLS output. OWNER ONLY: network users never see the cameras nor their streams.

    GET    /api/cameras                     the cameras added (no secret), whether ffmpeg is available, Blink's
                                            readiness (nothing contacted) and the live sessions running
    GET    /api/cameras/{id}/live           live view: MJPEG (multipart/x-mixed-replace) produced by ffmpeg from the
                                            RTSP stream, at cameras.live_fps, stopped after cameras.live_max_minutes
                                            or when the page closes; at most MAX_LIVE views at once. Nothing is recorded
    POST   /api/cameras/{id}/hls            a live session of an RTSP / ONVIF camera with an HLS output (hls.py)
    GET    /api/cameras/blink               the Blink sync modules and cameras (contacts Blink)
    POST   /api/cameras/blink/live          a Blink live view as a live session (blink_live.py; contacts Blink)
    GET    /api/cameras/blink/usb-clips     the clips on a Sync Module 2's USB drive, marked when archived
    POST   /api/cameras/blink/usb-clips/download   those clips into CarlEgid's camera archive (blink_usb.py)
    POST   /api/cameras/blink/usb-clips/delete     those clips off the USB drive: only clips already archived
    GET    /api/cameras/live-sessions/{session}/files/{name}   its playlist / segments (reading them keeps it alive)
    GET    /api/cameras/live-sessions/{session}/mjpeg          the same session as MJPEG (a browser without HLS)
    DELETE /api/cameras/live-sessions/{session}                stops it (ffmpeg killed, Blink closed, folder removed)

Blink is an online service (D41): the routes that contact it need the owner's stored OK (Settings) or online_ok=true,
which the dialog sends only after asking him. Not the user's own webcam (routes_camera.py, camera mode of the chat).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.device_inputs import (
    BlinkCameras, BlinkUsbClips, BlinkUsbOutcome, CameraLiveSession, CameraLiveStopped, SecurityCameras,
)
from engine.api.dependencies import get_services, require_owner
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/cameras", tags=["cameras"])

MAX_LIVE = 2
CHUNK = 64 * 1024
START_WAIT_S = 20.0                        # a new session: how long its first playlist is awaited
_live: set[object] = set()                 # one token per live view being streamed
MEDIA_TYPES = {".m3u8": "application/vnd.apple.mpegurl", ".ts": "video/mp2t"}


class BlinkLiveBody(BaseModel):
    camera: str
    online_ok: bool = False                # the owner said OK to contacting Blink in the dialog


class BlinkUsbBody(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=50)    # Blink's ids of the USB clips (the list shows them)
    sync_module: str = ""                  # absent: every sync module with a USB drive
    online_ok: bool = False


def _ffmpeg() -> str:
    from engine.core.platform.program_paths import which
    found = which("ffmpeg")
    return str(found) if found else ""


def _sessions():
    from engine.domains.everyday.cameras.hls import SESSIONS
    return SESSIONS


def _session_view(session) -> dict:
    base = f"/api/cameras/live-sessions/{session.id}"
    from engine.domains.everyday.cameras import ffmpeg as ff

    return {**session.public(), "playlist": f"{base}/files/{ff.HLS_PLAYLIST}", "mjpeg": f"{base}/mjpeg"}


def _sessions_root(services: SettingsView) -> Path:
    return Path(services.settings.paths.data_dir) / "cameras" / "live"


# --------------------------------------------------------------------------- #
# Blink: readiness (no contact) and the owner's OK to go online
# --------------------------------------------------------------------------- #

def _blink_state(services: SettingsView) -> dict:
    from engine.domains.everyday.cameras.agent import AGENT, BLINK
    from engine.domains.everyday.cameras.blink import BlinkSession
    from engine.domains.framework import dependencies, online

    installed = not dependencies.require(AGENT, ["blinkpy"], services.settings)
    logged_in = BlinkSession(Path(services.settings.paths.data_dir)).logged_in
    from engine.domains.everyday.cameras.tools import settings_of

    allowed = online.store_of(services).granted(None, "", BLINK.key) is not None
    return {"ready": bool(installed and logged_in), "installed": installed, "logged_in": logged_in, "allowed": allowed,
            "live_max_seconds": max(10, int(settings_of(services).blink_live_max_seconds))}


def _blink_or_refuse(services: SettingsView, online_ok: bool):
    """A BlinkSession when Blink may be contacted now; else HTTPException (nothing contacted)."""
    from engine.domains.everyday.cameras.blink import BlinkSession

    state = _blink_state(services)
    if not state["installed"]:
        raise HTTPException(status_code=503, detail=msg("blinkpy is not installed: Blink needs it"))
    if not state["logged_in"]:
        raise HTTPException(status_code=409, detail=msg("Blink is not set up: ask the cameras agent to log in"))
    if not (state["allowed"] or online_ok):
        raise HTTPException(status_code=403, detail=msg("Blink is an online service: CarlEgid contacts it only "
                                                        "with your OK"))
    return BlinkSession(Path(services.settings.paths.data_dir))


# --------------------------------------------------------------------------- #
# The camera list and the MJPEG live view
# --------------------------------------------------------------------------- #

@router.get("", **typed(SecurityCameras))
async def list_cameras(access: Access = Depends(require_owner), services: SettingsView = Depends(get_services)):
    from engine.domains.everyday.cameras.store import CameraStore

    store = CameraStore.for_services(services)
    return {"cameras": [c.public(store.has_credentials(c.id)) for c in store.all()], "live": bool(_ffmpeg()),
            "blink": _blink_state(services), "sessions": [_session_view(s) for s in _sessions().running()]}


async def _stream(args: list[str], seconds: float, session=None):
    """
    ffmpeg's MJPEG output, until the time limit or the client leaves (the process is always killed, the PyAV feed of
    an authenticated stream always stopped and closed). The slot is taken before the first await, so views opened at
    the same moment can never start more than MAX_LIVE ffmpeg; a camera that stops sending frames does not hold the
    view past its time limit. The MJPEG of a live session (`session`) keeps it watched and ends with it.
    """
    if len(_live) >= MAX_LIVE:
        return                                        # another view took the last slot meanwhile
    slot = object()
    _live.add(slot)
    from engine.domains.everyday.cameras import ffmpeg as ff

    process = feed = read = None
    deadline = time.monotonic() + seconds
    try:
        process, feed = await ff.spawn(args, stderr=asyncio.subprocess.DEVNULL)    # credentials never in argv (I176)
        while (left := deadline - time.monotonic()) > 0 and not (session is not None and session.ended):
            read = read or asyncio.ensure_future(process.stdout.read(CHUNK))
            done, _ = await asyncio.wait({read}, timeout=min(left, 1.0))
            if not done:
                continue                              # a slice without a frame: check the limits again
            chunk, read = read.result(), None
            if not chunk:
                break
            if session is not None:
                session.touch()
            yield chunk
    finally:
        _live.discard(slot)
        if read is not None:
            read.cancel()
        if process is not None:
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
            await process.wait()
        if feed is not None:
            await feed.finish()


def _mjpeg(args: list[str], seconds: float, session=None) -> StreamingResponse:
    from engine.domains.everyday.cameras import ffmpeg as ff

    return StreamingResponse(_stream(args, seconds, session),
                             media_type=f"multipart/x-mixed-replace;boundary={ff.LIVE_BOUNDARY}",
                             headers={"Cache-Control": "no-store"})


def _camera_or_404(services: SettingsView, camera_id: str):
    from engine.domains.everyday.cameras.store import CameraStore

    store = CameraStore.for_services(services)
    camera = store.get(camera_id)
    if camera is None or not camera.rtsp_url:
        raise HTTPException(status_code=404, detail=msg("Camera not found"))
    return store, camera


def _ffmpeg_or_503() -> str:
    program = _ffmpeg()
    if not program:
        raise HTTPException(status_code=503, detail=msg("FFmpeg is not installed: the live view needs it"))
    return program


@router.get("/{camera_id}/live")
async def live_view(camera_id: str, access: Access = Depends(require_owner),
                    services: SettingsView = Depends(get_services)):
    from engine.domains.everyday.cameras import ffmpeg as ff
    from engine.domains.everyday.cameras.tools import settings_of

    store, camera = _camera_or_404(services, camera_id)
    program = _ffmpeg_or_503()
    if len(_live) >= MAX_LIVE:
        raise HTTPException(status_code=429, detail=msg("Too many live views open: close one first"))
    config = settings_of(services)
    args = ff.live_args(program, store.stream_url(camera), int(config.live_fps), transport=config.rtsp_transport)
    return _mjpeg(args, max(1, int(config.live_max_minutes)) * 60.0)


# --------------------------------------------------------------------------- #
# Live sessions with an HLS output
# --------------------------------------------------------------------------- #

async def _started(services: SettingsView, label: str, source: str, url: str, seconds: float, program: str,
                   on_stop=()) -> dict:
    """A live session of `url` (its HLS by ffmpeg), awaited until its first playlist (bounded)."""
    from engine.domains.everyday.cameras import ffmpeg as ff
    from engine.domains.everyday.cameras import hls
    from engine.domains.everyday.cameras.tools import settings_of

    config = settings_of(services)
    root = _sessions_root(services)
    hls.sweep(root)                                   # folders an unclean stop left behind

    def args_of(folder: Path, length: float) -> list[str]:
        return ff.hls_args(program, url, folder, length, config.rtsp_transport, bool(config.hls_transcode))

    try:
        session = await _sessions().start(root, label, source, seconds, args_of, on_stop=tuple(on_stop))
    except hls.LiveSessionError:
        raise HTTPException(status_code=429, detail=msg("Too many live views open: close one first")) from None
    if not await _sessions().wait_ready(session, START_WAIT_S) and session.ended:
        raise HTTPException(status_code=502, detail=msg("The camera sent no video: the live view could not start"))
    return _session_view(session)


@router.post("/{camera_id}/hls", **typed(CameraLiveSession))
async def start_hls(camera_id: str, access: Access = Depends(require_owner),
                    services: SettingsView = Depends(get_services)):
    from engine.domains.everyday.cameras.tools import settings_of

    store, camera = _camera_or_404(services, camera_id)
    program = _ffmpeg_or_503()
    if not _sessions().has_room():
        raise HTTPException(status_code=429, detail=msg("Too many live views open: close one first"))
    minutes = max(1, int(settings_of(services).live_max_minutes))
    return await _started(services, camera.name, "rtsp", store.stream_url(camera), minutes * 60.0, program)


@router.get("/blink", **typed(BlinkCameras))
async def blink_cameras(online_ok: bool = False, access: Access = Depends(require_owner),
                        services: SettingsView = Depends(get_services)):
    from engine.domains.everyday.cameras.blink import BlinkError

    session = _blink_or_refuse(services, online_ok)
    try:
        return await session.status()
    except BlinkError as error:
        raise HTTPException(status_code=502, detail=str(error)) from None


@router.post("/blink/live", **typed(CameraLiveSession))
async def blink_live(body: BlinkLiveBody, access: Access = Depends(require_owner),
                     services: SettingsView = Depends(get_services)):
    from engine.domains.everyday.cameras import blink_live as live
    from engine.domains.everyday.cameras.blink import BlinkError
    from engine.domains.everyday.cameras.tools import settings_of

    session = _blink_or_refuse(services, body.online_ok)
    program = _ffmpeg_or_503()
    if not _sessions().has_room():
        raise HTTPException(status_code=429, detail=msg("Too many live views open: close one first"))
    try:
        label, url, stop = await live.open_stream(await session.connect(), body.camera)
    except BlinkError as error:
        raise HTTPException(status_code=502, detail=str(error)) from None
    seconds = max(10, int(settings_of(services).blink_live_max_seconds))
    return await _started(services, f"Blink: {label}", "blink", url, float(seconds), program, on_stop=(stop,))


# --------------------------------------------------------------------------- #
# Blink: the clips on a Sync Module 2's USB drive (blink_usb.py)
# --------------------------------------------------------------------------- #

async def _usb_clips(services: SettingsView, online_ok: bool, sync_module: str = "", camera: str = ""):
    """(connected blinkpy, the USB clips, the owner's camera archive), or HTTPException (nothing contacted)."""
    from engine.domains.everyday.cameras import blink_usb
    from engine.domains.everyday.cameras.archive import CameraArchive
    from engine.domains.everyday.cameras.blink import BlinkError

    session = _blink_or_refuse(services, online_ok)
    try:
        blink = await session.connect()
        clips = await blink_usb.list_clips(blink, sync_module, camera or "all")
    except BlinkError as error:
        raise HTTPException(status_code=502, detail=str(error)) from None
    return blink, clips, CameraArchive.for_services(services)


@router.get("/blink/usb-clips", **typed(BlinkUsbClips))
async def blink_usb_clips(online_ok: bool = False, sync_module: str = "", camera: str = "",
                          access: Access = Depends(require_owner), services: SettingsView = Depends(get_services)):
    from engine.domains.everyday.cameras import blink_usb

    _, clips, archive = await _usb_clips(services, online_ok, sync_module, camera)
    archived = blink_usb.archived_keys(archive)
    return {"clips": [clip.public(clip.key in archived) for clip in clips], "total": len(clips)}


@router.post("/blink/usb-clips/download", **typed(BlinkUsbOutcome))
async def blink_usb_download(body: BlinkUsbBody, access: Access = Depends(require_owner),
                             services: SettingsView = Depends(get_services)):
    from engine.domains.everyday.cameras import blink_usb

    blink, clips, archive = await _usb_clips(services, body.online_ok, body.sync_module)
    return (await blink_usb.archive_clips(blink, clips, archive, set(body.ids), len(body.ids))).public()


@router.post("/blink/usb-clips/delete", **typed(BlinkUsbOutcome))
async def blink_usb_delete(body: BlinkUsbBody, access: Access = Depends(require_owner),
                           services: SettingsView = Depends(get_services)):
    """Only clips already in the archive (the dialog asked the owner first): a clip never downloaded stays."""
    from engine.domains.everyday.cameras import blink_usb

    blink, clips, archive = await _usb_clips(services, body.online_ok, body.sync_module)
    return (await blink_usb.delete_clips(blink, clips, archive, set(body.ids))).public()


@router.get("/live-sessions/{session_id}/files/{name}")
async def live_session_file(session_id: str, name: str, access: Access = Depends(require_owner)):
    from engine.domains.everyday.cameras import ffmpeg as ff

    sessions = _sessions()
    session = sessions.get(session_id)
    if session is not None and name == ff.HLS_PLAYLIST:
        await sessions.wait_ready(session, START_WAIT_S)
    path = sessions.file(session_id, name)
    if path is None:
        raise HTTPException(status_code=404, detail=msg("This live view has ended"))
    try:
        content = path.read_bytes()                   # a segment can be deleted by ffmpeg right after: read it now
    except OSError:
        raise HTTPException(status_code=404, detail=msg("This live view has ended")) from None
    return Response(content, media_type=MEDIA_TYPES.get(path.suffix, "application/octet-stream"),
                    headers={"Cache-Control": "no-store"})


@router.get("/live-sessions/{session_id}/mjpeg")
async def live_session_mjpeg(session_id: str, access: Access = Depends(require_owner),
                             services: SettingsView = Depends(get_services)):
    from engine.domains.everyday.cameras import ffmpeg as ff
    from engine.domains.everyday.cameras.tools import settings_of

    sessions = _sessions()
    session = sessions.get(session_id)
    if session is None or not await sessions.wait_ready(session, START_WAIT_S):
        raise HTTPException(status_code=404, detail=msg("This live view has ended"))
    program = _ffmpeg_or_503()
    if len(_live) >= MAX_LIVE:
        raise HTTPException(status_code=429, detail=msg("Too many live views open: close one first"))
    args = ff.live_args(program, str(session.playlist), int(settings_of(services).live_fps))
    return _mjpeg(args, float(max(session.seconds_left(), 1)), session)


@router.delete("/live-sessions/{session_id}", **typed(CameraLiveStopped))
async def stop_live_session(session_id: str, access: Access = Depends(require_owner)):
    return {"stopped": await _sessions().stop(session_id)}
