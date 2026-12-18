"""
Small VALID media files for fakes (fake ComfyUI, fake downloads): the effect receipts (SG-2,
engine/tools/framework/receipt_probes.py) check that a made file has the format its name says, so a fake that writes
b"fake png" would be a failed generation.
"""

from __future__ import annotations

import struct
import tempfile
from pathlib import Path

from tests.support.samples.audio_samples import mp3_file, png_bytes, wav_file


def _webp() -> bytes:
    body = b"WEBPVP8L" + struct.pack("<I", 5) + b"\x2f\x00\x00\x00\x00" + b"\x00"
    return b"RIFF" + struct.pack("<I", len(body)) + body


def media_bytes(extension: str) -> bytes:
    """Bytes of a tiny file of that format (".png", "mp3"...); other extensions get a labelled placeholder."""
    extension = extension.lower().lstrip(".")
    if extension == "png":
        return png_bytes()
    if extension == "webp":
        return _webp()
    if extension in ("mp3", "wav"):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / f"sample.{extension}"
            (mp3_file(path) if extension == "mp3" else wav_file(path, seconds=0.2))
            return path.read_bytes()
    return b"fake " + extension.encode()
