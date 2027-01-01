"""
The pictures of a /v1/videos video beside its file (OpenAI's content variants, spec 2.3.0): made once, when the
generation ends, from the animated WebP ComfyUI saves (Pillow, in a worker thread: no program, no GPU).

  thumbnail     the first frame, WebP (image/webp)
  spritesheet   TILES frames evenly spaced, TILE_WIDTH pixels wide, COLUMNS per row, JPEG (image/jpeg)
  as_png(data)  an uploaded input_reference checked as a picture and re-encoded as PNG (None when it is not one)

A source Pillow cannot read (an MP4 only) gets no pictures: those variants answer 404. A new name never replaces a
file already there (engine/storage/output_names.free_sibling).
"""

from __future__ import annotations

import io
import math
from pathlib import Path

TILES, COLUMNS, TILE_WIDTH = 10, 5, 256
MAX_REFERENCE_PIXELS = 40_000_000           # a start image larger than this is refused (never decoded)
MEDIA_TYPES = {".mp4": "video/mp4", ".webp": "image/webp", ".webm": "video/webm", ".gif": "image/gif",
               ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}


def media_type(path: Path) -> str:
    return MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream")


def _frames(source: Path) -> list:
    from PIL import Image

    with Image.open(source) as image:
        count = max(1, int(getattr(image, "n_frames", 1) or 1))
        picks = sorted({round(index * (count - 1) / (TILES - 1)) for index in range(TILES)}) if count > 1 else [0]
        frames = []
        for index in picks:
            image.seek(index)
            frames.append(image.convert("RGB"))
    return frames


def _sheet(frames: list):
    from PIL import Image

    width, height = frames[0].size
    tile_height = max(1, round(TILE_WIDTH * height / max(1, width)))
    columns = min(COLUMNS, len(frames))
    sheet = Image.new("RGB", (TILE_WIDTH * columns, tile_height * math.ceil(len(frames) / columns)))
    for index, frame in enumerate(frames):
        sheet.paste(frame.resize((TILE_WIDTH, tile_height)), ((index % columns) * TILE_WIDTH,
                                                              (index // columns) * tile_height))
    return sheet


def make(source: Path, video: Path) -> dict[str, str]:
    """{"thumbnail": path, "spritesheet": path} of what could be made (blocking: call it in a worker thread)."""
    from engine.storage.output_names import free_sibling

    try:
        frames = _frames(source)
    except Exception:                       # not a picture format (an MP4 only), or a damaged file: no pictures
        return {}
    made = {}
    try:
        thumbnail = free_sibling(video.with_name(f"{video.stem}_thumbnail.webp"))
        frames[0].save(thumbnail, "WEBP", quality=85)
        made["thumbnail"] = str(thumbnail)
        sheet = free_sibling(video.with_name(f"{video.stem}_spritesheet.jpg"))
        _sheet(frames).save(sheet, "JPEG", quality=85)
        made["spritesheet"] = str(sheet)
    except (OSError, ValueError):
        pass
    return made


def as_png(data: bytes) -> bytes | None:
    """The PNG of an uploaded picture, None when it is not one (blocking: call it in a worker thread)."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            if width < 1 or height < 1 or width * height > MAX_REFERENCE_PIXELS:
                return None
            image.load()
            buffer = io.BytesIO()
            image.convert("RGB").save(buffer, format="PNG")
            return buffer.getvalue()
    except Exception:                       # Pillow raises many kinds for a file that is not a picture
        return None
