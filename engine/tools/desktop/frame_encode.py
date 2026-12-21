"""
How a grabbed screen frame is encoded for take_screenshot and the capture stream (DESK-06). Imported only on the
desktop helper's path (a desktop session with desktop_agent.screenshot_helper on, or a capture stream), never at
start-up.

  to_image()      the helper's BGRX pixels (its shared ring, docs/DESKD.md) as an RGB picture: one conversion in C
                  (Pillow's raw decoder), no numpy round trip
  encode_image()  "png_fast": lossless PNG at zlib level 1; "jpeg": quality 90, no chroma subsampling (4:4:4, so
                  coloured text keeps its edges). Never downscaled: the model's pixel coordinates are the screen's
                  (mouse_click clicks where it is told)

The choice was measured (scripts/bench/desktop_encode_bench.py, eval/results/desk-00/*_xvfb_encode.jsonl): time and
size on the private Xvfb's real frame, legibility as the words tesseract reads back from a page of 11-13 px UI text.
"""

from __future__ import annotations

import io
from pathlib import Path

PNG_FAST, JPEG = "png_fast", "jpeg"
FORMATS = (PNG_FAST, JPEG)
DEFAULT = JPEG
JPEG_QUALITY = 90
SUFFIX = {PNG_FAST: ".png", JPEG: ".jpg"}


def to_image(view, width: int, height: int, stride: int):
    """An RGB picture of BGRX pixels (`view`: any buffer, the helper's ring included; it is copied, so the ring's slot
    can be given back as soon as this returns)."""
    from PIL import Image

    return Image.frombuffer("RGB", (width, height), view, "raw", "BGRX", stride, 1)


def encode_image(image, fmt: str = DEFAULT) -> tuple[bytes, str]:
    """(encoded bytes, file suffix)."""
    out = io.BytesIO()
    if fmt == PNG_FAST:
        image.save(out, "PNG", compress_level=1)
    elif fmt == JPEG:
        image.save(out, "JPEG", quality=JPEG_QUALITY, subsampling=0)
    else:
        raise ValueError(f"unknown frame format {fmt!r}: {', '.join(FORMATS)}")
    return out.getvalue(), SUFFIX[fmt]


def encode_bgrx(view, width: int, height: int, stride: int, fmt: str = DEFAULT) -> tuple[bytes, str]:
    return encode_image(to_image(view, width, height, stride), fmt)


def save(image, stem: Path, fmt: str = DEFAULT) -> Path:
    """Writes the picture at stem + the format's suffix; returns the path."""
    data, suffix = encode_image(image, fmt)
    target = stem.with_suffix(suffix)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target
