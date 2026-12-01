"""
One frame from the webcam of THIS computer, captured by the engine with ffmpeg (no browser needed).

Used by look_through_camera when the interface of the turn has no camera of its own (the VS Code panel: webviews
cannot open the camera). The best free tool on every OS is ffmpeg, with the capture device of the system:
  Linux    v4l2         the first /dev/video* that gives a frame (a webcam also lists metadata nodes)
  macOS    avfoundation the default camera ("0"); the first use asks the macOS camera permission for the terminal
  Windows  dshow        the first video device ffmpeg lists
About 1.5 s are recorded and the LAST frame is kept: the first frames of a webcam are dark while its exposure settles.
Nothing is installed: without ffmpeg the error says how to install it.
"""

from __future__ import annotations

import asyncio
import glob
import platform
import re
from pathlib import Path

from engine.core.platform import spawn as spawn_child
from engine.core.platform.os_support import new_session_options
from engine.core.platform.processes import terminate_process_group
from engine.domains.everyday.cameras import lease

CAPTURE_S = 1.5
TIMEOUT_S = 20.0
SIZE = "1280x720"                       # asked for readability of a sheet of paper; the device may give less

INSTALL_HINT = {
    "Linux": "sudo apt install ffmpeg",
    "Darwin": "brew install ffmpeg",
    "Windows": "winget install Gyan.FFmpeg",
}


class WebcamError(Exception):
    pass


def _ffmpeg() -> str:
    from engine.formats.audio.decode import find_ffmpeg

    binary = find_ffmpeg()
    if not binary:
        hint = INSTALL_HINT.get(platform.system(), "install ffmpeg from https://ffmpeg.org/download.html")
        raise WebcamError(f"capturing from the webcam needs ffmpeg (not found): {hint}")
    return binary


async def _run(args: list[str], timeout: float = TIMEOUT_S) -> tuple[int, str]:
    """(exit code, the output's tail); the child (own session) is killed and reaped on a timeout or a cancellation."""
    # Started from a worker thread (core/platform/spawn.py): under uvloop the fork on the loop held it 156 ms at 1 GB
    process = await spawn_child.start(*args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                      stderr=asyncio.subprocess.PIPE, **new_session_options())
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout)
    except asyncio.TimeoutError:
        await terminate_process_group(process)
        return 124, "timed out"
    except asyncio.CancelledError:
        await asyncio.shield(terminate_process_group(process))
        raise
    return process.returncode, (err or out or b"").decode("utf-8", "replace")[-600:]


async def _windows_devices(ffmpeg: str) -> list[str]:
    _, text = await _run([ffmpeg, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"], 10)
    return re.findall(r'"([^"]+)"\s*\(video\)', text)


async def _sources(ffmpeg: str) -> list[list[str]]:
    """ffmpeg input arguments to try, best first."""
    system = platform.system()
    if system == "Linux":
        return [["-f", "v4l2", "-video_size", SIZE, "-i", device] for device in sorted(glob.glob("/dev/video*"))] + \
               [["-f", "v4l2", "-i", device] for device in sorted(glob.glob("/dev/video*"))]
    if system == "Darwin":
        return [["-f", "avfoundation", "-framerate", "30", "-video_size", SIZE, "-i", "0"],
                ["-f", "avfoundation", "-framerate", "30", "-i", "0"]]
    if system == "Windows":
        return [["-f", "dshow", "-i", f"video={name}"] for name in await _windows_devices(ffmpeg)]
    return []


async def capture(target: Path) -> Path:
    """Writes one sharp frame of the webcam to `target` (JPEG). Raises WebcamError with the reason. The webcam is
    leased to this photo (lease.py): a reading of the self's senses in progress gives way first."""
    async with lease.user("camera"):
        return await _capture(target)


async def _capture(target: Path) -> Path:
    ffmpeg = _ffmpeg()
    sources = await _sources(ffmpeg)
    if not sources:
        raise WebcamError("no webcam found on this computer")
    target.parent.mkdir(parents=True, exist_ok=True)
    last = ""
    for source in sources:
        code, last = await _run([ffmpeg, "-hide_banner", "-loglevel", "error", *source, "-t", str(CAPTURE_S),
                                 "-update", "1", "-q:v", "2", "-y", str(target)])
        if code == 0 and target.exists() and target.stat().st_size > 0:
            return target
    busy = "busy" in last.lower() or "resource" in last.lower()
    raise WebcamError("the webcam is in use by another program: close it and try again" if busy
                      else f"the webcam did not give a frame ({last.strip()[-200:] or 'no output'})")
