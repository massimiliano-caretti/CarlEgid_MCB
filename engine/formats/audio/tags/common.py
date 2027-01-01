"""Audio tags: the limits, the information read from a file, tag keys and cover images."""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.audio import AudioError


COMMON_KEYS = ("title", "artist", "album", "albumartist", "date", "genre", "tracknumber", "discnumber", "composer",
               "comment", "lyrics")
KEY_ALIASES = {"year": "date", "track": "tracknumber", "disc": "discnumber", "album_artist": "albumartist",
               "album artist": "albumartist", "lyric": "lyrics", "text": "lyrics", "name": "title",
               "performer": "artist", "description": "comment"}
MAX_COVER_BYTES = 16 * 1024 * 1024
MAX_READ_BYTES = 64 * 1024 * 1024
MAX_PURE_WRITE_BYTES = 2 * 1024 * 1024 * 1024        # CarlEgid's own writers hold the file in memory


@dataclass
class AudioInfo:
    path: Path
    format: str                                  # "MP3", "FLAC", "Ogg Vorbis", "Opus", "MP4 audio", "WAV", "AIFF"...
    codec: str = ""
    duration_s: float | None = None
    sample_rate: int = 0
    channels: int = 0
    bits: int = 0
    bitrate_kbps: int | None = None
    tags: dict[str, list[str]] = field(default_factory=dict)
    pictures: list = field(default_factory=list)                 # engine.formats.audio.id3.Picture
    backend: str = "CarlEgid"                    # "mutagen" or "CarlEgid"
    estimated: bool = False                      # duration estimated from the bit rate
    tag_formats: list[str] = field(default_factory=list)          # "ID3v2.4", "ID3v1", "Vorbis comments", "iTunes"...
    notes: list[str] = field(default_factory=list)


def mutagen_available() -> bool:
    try:
        import mutagen  # noqa: F401
    except ImportError:
        return False
    return True


def normal_key(key: str) -> str:
    text = str(key).strip().lower()
    return KEY_ALIASES.get(text, text)


def image_size(data: bytes) -> tuple[int, int]:
    """(width, height) of a JPEG / PNG / GIF / WebP from its header; (0, 0) when unknown."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
            return struct.unpack(">II", data[16:24])
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return struct.unpack("<HH", data[6:10])
        if data[:2] == b"\xff\xd8":
            position = 2
            while position + 9 < len(data):
                if data[position] != 0xFF:
                    position += 1
                    continue
                marker = data[position + 1]
                length = struct.unpack(">H", data[position + 2:position + 4])[0]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    height, width = struct.unpack(">HH", data[position + 5:position + 9])
                    return width, height
                position += 2 + length
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            from io import BytesIO

            from PIL import Image

            with Image.open(BytesIO(data)) as image:
                return image.size
    except (struct.error, OSError, ValueError):
        pass
    return 0, 0


def image_mime(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:2] == b"\xff\xd8":
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise AudioError("the cover must be a JPEG, PNG, GIF or WebP image")
