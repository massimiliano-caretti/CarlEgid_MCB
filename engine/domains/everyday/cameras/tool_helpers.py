"""
Shared helpers of the cameras tools (tools.py): the camera list and archive of a call, the ffmpeg programs, the copy
of an archive file shown in the chat, argument masking, frame grabs and the frames a clip gives the vision model.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from engine.domains.everyday.cameras import ffmpeg as ff
from engine.domains.everyday.cameras import vision
from engine.domains.everyday.cameras.archive import ArchiveItem, CameraArchive
from engine.domains.everyday.cameras.store import Camera, CameraStore, masked
from engine.storage.output_names import free_sibling
from engine.tools.framework.base import ToolContext, ToolResult
from engine.core.service_views import SettingsView

GROUP = "media"
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")
CLIP_EXTENSIONS = (".mp4", ".mkv", ".mov")
MAX_ANALYSED = 12


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _agent():
    from engine.domains.everyday.cameras.agent import AGENT
    return AGENT


def _require(context: ToolContext, *keys: str) -> str:
    from engine.domains.framework import dependencies
    services: SettingsView = context.services
    return dependencies.require(_agent(), list(keys), services.settings)


def settings_of(services: SettingsView):
    from engine.core.settings import CameraSettings
    return getattr(services.settings, "cameras", None) or CameraSettings()


def _ffmpeg() -> str:
    from engine.core.platform.program_paths import which
    return str(which("ffmpeg") or "ffmpeg")


def _ffprobe() -> str:
    from engine.core.platform.program_paths import which
    found = which("ffprobe")
    return str(found) if found else ""


def _store(context: ToolContext) -> CameraStore:
    return CameraStore.for_services(context.services)


def _archive(context: ToolContext) -> CameraArchive:
    return CameraArchive.for_services(context.services, getattr(context, "user_id", None))   # his account


def _camera(context: ToolContext, name: str) -> Camera | None:
    return _store(context).get(name) if name else None


def _unknown(context: ToolContext, name: str) -> ToolResult:
    names = ", ".join(c.name for c in _store(context).all()) or "none"
    return ToolResult.failure(f"No camera named {name!r}. Cameras added: {names}. Use camera_list.")


def publish(path: Path, context: ToolContext) -> Path:
    """A copy of an archive file in the chat's outputs folder (hard link when possible), never overwriting."""
    outputs = context.workspace / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    target = free_sibling(outputs / path.name)
    try:
        os.link(path, target)
    except OSError:
        shutil.copy2(path, target)
    try:
        _archive(context).note_copy(path, target)
    except (OSError, ValueError):
        pass                                  # the copy is made; only the retention's count would miss it
    return target


def _mask_args(arguments: dict, keys: tuple[str, ...]) -> dict | None:
    if not any(arguments.get(key) for key in keys) and not any("@" in str(v) for v in arguments.values()):
        return None
    safe = {k: (masked(v) if isinstance(v, str) else v) for k, v in arguments.items()}
    for key in keys:
        if safe.get(key):
            safe[key] = "***"
    return safe


async def _grab(context: ToolContext, url: str, output: Path, seek: float | None = None) -> None:
    config = settings_of(context.services)
    await ff.produce(ff.snapshot_args(_ffmpeg(), url, output, config.rtsp_transport, seek), output,
                     config.capture_timeout_s)


async def _clip_duration(path: Path) -> float:
    probe = _ffprobe()
    if not probe:
        return 3.0
    try:
        out = await ff.run([probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], 20)
        return float(out.decode().strip() or 0) or 3.0
    except (ff.FfmpegError, ValueError):
        return 3.0


async def _images_of(context: ToolContext, path: Path) -> list[bytes]:
    """The image bytes the vision model receives: the image, or 1-3 frames of a clip (temporary, removed after)."""
    if path.suffix.lower() in IMAGE_EXTENSIONS:
        from engine.formats.photos.convert import vision_bytes
        return [vision_bytes(path) or path.read_bytes()]
    frames = []
    from engine.coding.workspace.scratch import scratch_dir

    scratch = Path(tempfile.mkdtemp(prefix="frames_", dir=scratch_dir(context)))   # the chat's own scratch
    try:
        for index, second in enumerate(vision.frame_times(await _clip_duration(path))):
            target = scratch / f"frame_{index}.jpg"
            try:
                await _grab(context, str(path), target, second)
            except ff.FfmpegError:
                continue
            if target.exists():
                frames.append(target.read_bytes())
    finally:
        shutil.rmtree(scratch, ignore_errors=True)        # CarlEgid's own temporary frames only
    return frames


def _item_line(item: ArchiveItem) -> str:
    verdict = "" if item.relevant is None else (" [relevant]" if item.relevant else " [false alarm]")
    subjects = f" ({', '.join(item.subjects)})" if item.subjects else ""
    files = f" — {', '.join(Path(f).name for f in item.files)}" if item.files else ""
    trashed = " (moved to trash)" if item.trashed else ""
    return f"- {item.time} {item.camera} {item.kind}{verdict}{subjects}: {item.description or '(not analysed)'}" \
           f"{files}{trashed} [id {item.id}]"
