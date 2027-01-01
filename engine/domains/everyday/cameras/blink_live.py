"""
Blink live view (I142) through blinkpy's live stream (camera.init_livestream(), blinkpy 0.22 or later): Blink's
"immis://" stream is relayed by blinkpy on a local TCP port (127.0.0.1 only, a random port), where ffmpeg reads it into
an HLS session (hls.py). Nothing is recorded.

Limits, said to the user (the /cameras dialog, cameras.md):
  - Blink itself ends a live session after a while: how long depends on the camera, its power (battery or wired) and
    the Blink plan; the session then ends here too ("the stream ended");
  - every session wakes the camera and uses its battery; CarlEgid ends it at cameras.blink_live_max_seconds anyway,
    when nobody watches (hls.IDLE_S) or on Stop;
  - a camera whose live view blinkpy cannot relay (a server that is not "immis://") is refused with that reason.

blinkpy's own debug lines of the live stream print pieces of the session's header (its connection id, the camera's
serial): its logger is kept at INFO or above here, so they never reach a log. The Blink tokens stay in blinkpy.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any, Awaitable, Callable

from engine.domains.everyday.cameras.blink import BlinkError

LOOPBACK = "127.0.0.1"
STOP_WAIT_S = 5.0
_QUIET_LOGGERS = ("blinkpy.livestream", "blinkpy.api", "blinkpy.camera")


def _quiet_blinkpy() -> None:
    for name in _QUIET_LOGGERS:
        quiet = logging.getLogger(name)
        if quiet.getEffectiveLevel() < logging.INFO:
            quiet.setLevel(logging.INFO)


def find_camera(blink: Any, name: str) -> tuple[str, Any]:
    cameras = getattr(blink, "cameras", None) or {}
    for key, camera in cameras.items():
        if str(key).lower() == str(name or "").strip().lower():
            return str(key), camera
    raise BlinkError(f"no Blink camera named {name!r} (cameras: {', '.join(map(str, cameras)) or 'none'})")


async def open_stream(blink: Any, name: str) -> tuple[str, str, Callable[[], Awaitable[None]]]:
    """
    Starts the live stream of one Blink camera: (camera name, local tcp:// URL for ffmpeg, stop). The stop closes
    blinkpy's relay and its feed task (bounded wait); it never raises.
    """
    label, camera = find_camera(blink, name)
    init = getattr(camera, "init_livestream", None)
    if not callable(init):
        raise BlinkError("this blinkpy has no live view: blinkpy 0.22 or later is needed")
    _quiet_blinkpy()
    try:
        stream = await init()
    except NotImplementedError:
        raise BlinkError(f"Blink offers no live view CarlEgid can relay for {label}") from None
    except Exception as exc:
        raise BlinkError(f"Blink refused the live view of {label} ({type(exc).__name__}): the camera may be "
                         "offline or the unofficial API may have changed") from None
    try:
        await stream.start(host=LOOPBACK, port=None)
        url = str(stream.url)
    except Exception as exc:
        with contextlib.suppress(Exception):
            stream.stop()
        raise BlinkError(f"the local relay of the Blink live view did not start ({type(exc).__name__})") from None
    task = asyncio.create_task(stream.feed())

    async def stop() -> None:
        with contextlib.suppress(Exception):
            stream.stop()
        if not task.done():
            task.cancel()
        with contextlib.suppress(asyncio.TimeoutError):          # the feed's own errors are its result
            await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), STOP_WAIT_S)

    return label, url, stop
