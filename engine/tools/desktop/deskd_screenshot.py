"""
take_screenshot through the desktop helper (DESK-06; desktop_agent.screenshot_helper, off by default): while a desktop
session on this display uses carlegid-deskd (deskd_route.py), the whole screen is grabbed by the helper's MIT-SHM
capture (about a millisecond for 1080p, docs/DESKD.md) and saved as a JPEG (quality 90, 4:4:4) or a fast PNG
(frame_encode.py) instead of mss and a level-6 PNG (about 35-60 ms). The picture is the same as today's: the whole
screen at its own size, so the model's pixel coordinates stay the screen's.

capture() returns None whenever this path does not apply (off, no session here, no helper, no MIT-SHM, a refused or
failed grab): take_screenshot then runs exactly as before. Imported only when a desktop session module is loaded.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path


def _section(context):
    settings = getattr(getattr(context, "services", None), "settings", None)
    return getattr(settings, "desktop_agent", None)


async def capture(context) -> tuple[Path, tuple[int, int]] | None:
    """(the saved picture, its size in pixels), or None for today's path."""
    section = _section(context)
    if not getattr(section, "enabled", False) or not getattr(section, "screenshot_helper", False):
        return None
    from engine.tools.desktop import deskd_route, frame_encode

    session = deskd_route.session_here()
    if session is None or not await deskd_route.start_for(session):
        return None
    handle = deskd_route.handle_for(session.id)
    client = handle.client if handle is not None else None
    if client is None or client.dead or client.hello is None or not client.hello.has("shm"):
        return None
    try:
        result = await client.capture(force=True)
    except Exception:                                 # the helper vanished: today's path
        return None
    if not hasattr(result, "slot"):
        return None
    try:
        image = frame_encode.to_image(client.frame_view(result), result.width, result.height, result.stride)
    finally:
        await client.frame_done(result)
    fmt = str(getattr(section, "screenshot_format", frame_encode.DEFAULT) or frame_encode.DEFAULT)
    if fmt not in frame_encode.FORMATS:
        fmt = frame_encode.DEFAULT
    # microseconds in the name: two screenshots of the same second never overwrite each other
    stem = Path(context.workspace) / "outputs" / f"screenshot_{datetime.now():%Y%m%d_%H%M%S_%f}"
    target = await asyncio.to_thread(frame_encode.save, image, stem, fmt)
    return target, (result.width, result.height)
