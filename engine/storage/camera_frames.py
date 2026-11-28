"""
Camera mode: frames taken by the browser camera and attached to the messages.

The browser sends a frame only together with a message (typed, spoken or the
implicit "live commentary" prompt): nothing is recorded while the camera is
just on. Every frame is re-encoded here (downscaled JPEG, no metadata) and
saved as a normal image attachment of the chat, so the existing image flow
applies: a model with vision sees the pixels, a model without vision gets the
description written by the vision model.

Screen sharing uses the same path: the browser's screen capture replaces the camera, the frames are named
screen_*.jpg and keep a larger size (interface.screen_frame_max_px, small text), with the same storage policy.

Storage policy (setting interface.camera_keep_frames, overridable per message):
  - keep = no  (default) -> origin "camera": at the end of the turn the frame is
                            replaced by a small thumbnail (origin "camera_thumb")
  - keep = yes           -> origin "camera_kept": the full frame stays in the history
"""

from __future__ import annotations

import io
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError

from engine.core.service_views import ConversationStorage
from engine.storage.database import Database
from engine.storage.file_store import FileStore

logger = logging.getLogger(__name__)

CAMERA_ORIGIN = "camera"              # full frame, to be reduced to a thumbnail after the turn
CAMERA_KEPT_ORIGIN = "camera_kept"    # full frame kept in the history (user choice)
CAMERA_THUMB_ORIGIN = "camera_thumb"  # frame already reduced to a thumbnail
ACCEPTED_FORMATS = {"JPEG", "PNG", "WEBP"}
MAX_SOURCE_PIXELS = 40_000_000        # refuses "decompression bombs" before decoding
JPEG_QUALITY = 85
THUMBNAIL_QUALITY = 75


class InvalidFrameError(ValueError):
    """The uploaded data is not a usable camera image."""


# ---------------------------------------------------------------------------
# Image processing
# ---------------------------------------------------------------------------

def _encode_jpeg(image: Image.Image, max_px: int, quality: int) -> bytes:
    image = image.convert("RGB")
    image.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
    output = io.BytesIO()
    image.save(output, format="JPEG", quality=quality, optimize=True)   # no EXIF: no location, no device data
    return output.getvalue()


def prepare_frame(data: bytes, max_px: int) -> bytes:
    """Validates a frame and re-encodes it as a downscaled JPEG without metadata."""
    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in ACCEPTED_FORMATS:
                raise InvalidFrameError(f"unsupported format {probe.format}")
            if probe.width * probe.height > MAX_SOURCE_PIXELS:
                raise InvalidFrameError("image too large")
            probe.verify()
        with Image.open(io.BytesIO(data)) as image:
            return _encode_jpeg(ImageOps.exif_transpose(image), max_px, JPEG_QUALITY)
    except InvalidFrameError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise InvalidFrameError(str(exc)) from exc


def shrink_to_thumbnail(path: Path, thumbnail_px: int) -> None:
    """Rewrites the frame in place as a small thumbnail (same path, so the message attachments stay valid)."""
    with Image.open(path) as image:
        data = _encode_jpeg(image, thumbnail_px, THUMBNAIL_QUALITY)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


# ---------------------------------------------------------------------------
# Saving and storage policy
# ---------------------------------------------------------------------------

FRAME_PREFIXES = ("camera", "screen")


def frame_filename(now: datetime | None = None, prefix: str = "camera") -> str:
    return f"{prefix}_{(now or datetime.now()).strftime('%Y%m%d_%H%M%S')}.jpg"


def save_camera_frame(files: FileStore, conversation_id: str, data: bytes, keep: bool, max_px: int,
                      prefix: str = "camera") -> dict[str, Any]:
    """Validates, re-encodes and registers a frame (camera or shared screen) as an image attachment of the chat."""
    if prefix not in FRAME_PREFIXES:
        raise ValueError(f"unknown frame prefix {prefix!r}")
    jpeg = prepare_frame(data, max_px)
    return files.save_bytes(conversation_id, frame_filename(prefix=prefix), jpeg,
                            origin=CAMERA_KEPT_ORIGIN if keep else CAMERA_ORIGIN)


def compact_camera_frames(database: Database, conversation_id: str, thumbnail_px: int) -> int:
    """Reduces to thumbnails the full frames of the chat that must not be kept. Returns how many."""
    rows = database.query("SELECT id, path FROM files WHERE conversation_id = ? AND origin = ?",
                          (conversation_id, CAMERA_ORIGIN))
    compacted = 0
    for row in rows:
        path = Path(row["path"])
        try:
            if path.exists():
                shrink_to_thumbnail(path, thumbnail_px)
        except (OSError, UnidentifiedImageError) as exc:
            logger.warning("Camera frame %s not reduced: %s", path.name, exc)
            continue
        with database.transaction() as conn:
            conn.execute("UPDATE files SET origin = ? WHERE id = ?", (CAMERA_THUMB_ORIGIN, row["id"]))
        compacted += 1
    return compacted


def compact_after_turn(services: ConversationStorage, conversation_id: str) -> None:
    """End of a turn: the frames used in it shrink to thumbnails (never raises: it runs in a done callback)."""
    try:
        compact_camera_frames(services.database, conversation_id, services.settings.interface.camera_thumbnail_px)
    except Exception as exc:          # the end of the turn must never fail because of the camera
        logger.warning("Camera frames of %s not compacted: %s", conversation_id, exc)


# ---------------------------------------------------------------------------
# Rate limit of the live commentary
# ---------------------------------------------------------------------------

class CommentaryRateLimiter:
    """At most one live-commentary frame every `min_interval_s` seconds for each user (or device)."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._last: dict[str, float] = {}

    def retry_after(self, key: str, min_interval_s: float) -> float:
        """0 when a frame is allowed now (and records it), otherwise the seconds to wait."""
        now = self._clock()
        last = self._last.get(key)
        if last is not None and now - last < min_interval_s:
            return min_interval_s - (now - last)
        self._last[key] = now
        if len(self._last) > 1000:                       # forget the old entries
            self._last = {k: v for k, v in self._last.items() if now - v < 3600}
        return 0.0
