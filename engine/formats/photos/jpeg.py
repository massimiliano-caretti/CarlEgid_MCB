"""
JPEG streams embedded in other files (camera RAW previews, PSD thumbnails, HEIF-less EXIF): where one ends, its
size and coding from the SOF segment, its EXIF block (APP1), and a bounded scan for streams in an unknown container.

The marker walk follows the segment lengths up to the first SOS, then scans the entropy-coded data for the next
marker that is not a stuffed 0xFF00 or a restart marker; progressive files continue with the next segments until
EOI. Lossless JPEG (SOF3, the raw sensor data of CR2 / DNG) is reported as such: Pillow cannot decode it.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass

SOI = b"\xff\xd8\xff"
# In entropy-coded data: a 0xFF that starts a real marker (not a stuffed 0xFF00, a restart marker or a fill byte)
NEXT_MARKER = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")
MAX_SEGMENTS = 4096
MAX_SCAN_CANDIDATES = 400


@dataclass
class JpegInfo:
    offset: int
    length: int
    width: int
    height: int
    process: int                      # SOF marker: 0xC0 baseline, 0xC1 extended, 0xC2 progressive, 0xC3 lossless...
    components: int

    @property
    def decodable(self) -> bool:      # what Pillow can decode (8-bit baseline / extended / progressive)
        return self.process in (0xC0, 0xC1, 0xC2) and self.width > 0 and self.height > 0

    @property
    def pixels(self) -> int:
        return self.width * self.height


def jpeg_info(data: bytes, offset: int, limit: int | None = None) -> JpegInfo | None:
    """The JPEG starting at offset (SOI), or None when the bytes there are not a well-formed JPEG."""
    end = len(data) if limit is None else min(len(data), limit)
    if data[offset:offset + 3] != SOI:
        return None
    position = offset + 2
    width = height = components = 0
    process = 0
    for _ in range(MAX_SEGMENTS):
        if position + 2 > end or data[position] != 0xFF:
            return None
        marker = data[position + 1]
        if marker == 0xFF:                       # fill bytes
            position += 1
            continue
        if marker == 0xD9:                       # EOI
            return JpegInfo(offset, position + 2 - offset, width, height, process, components) if process else None
        if 0xD0 <= marker <= 0xD7 or marker == 0x01:
            position += 2
            continue
        if position + 4 > end:
            return None
        length = struct.unpack(">H", data[position + 2:position + 4])[0]
        if length < 2 or position + 2 + length > end:
            return None
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF) and not process:
            segment = data[position + 4:position + 2 + length]
            if len(segment) >= 6:
                height, width = struct.unpack(">HH", segment[1:5])
                components = segment[5]
                process = marker
        position += 2 + length
        if marker == 0xDA:                       # entropy-coded data follows: find the next real marker
            position = _after_entropy(data, position, end)
            if position < 0:
                return None
    return None


def _after_entropy(data: bytes, position: int, end: int) -> int:
    """Offset of the marker that ends the entropy-coded data, -1 when none (one C-speed regex scan: a hostile
    stream of stuffed bytes would otherwise cost a Python iteration per byte pair)."""
    found = NEXT_MARKER.search(data, position, end)
    return found.start() if found else -1


def exif_block(jpeg: bytes) -> bytes | None:
    """The TIFF block of the first APP1 "Exif" segment of a JPEG (None when it has none)."""
    position = 2
    for _ in range(64):
        if position + 4 > len(jpeg) or jpeg[position] != 0xFF:
            return None
        marker = jpeg[position + 1]
        if marker in (0xDA, 0xD9):
            return None
        length = struct.unpack(">H", jpeg[position + 2:position + 4])[0]
        if marker == 0xE1 and jpeg[position + 4:position + 10] == b"Exif\x00\x00":
            return bytes(jpeg[position + 10:position + 2 + length])
        position += 2 + length
    return None


def scan_jpegs(data: bytes, start: int = 0, end: int | None = None, min_pixels: int = 1) -> list[JpegInfo]:
    """Every well-formed JPEG in a range (bounded number of candidates), the nested ones skipped."""
    end = len(data) if end is None else min(end, len(data))
    found: list[JpegInfo] = []
    position = start
    for _ in range(MAX_SCAN_CANDIDATES):
        position = data.find(SOI, position, end)
        if position < 0:
            break
        info = jpeg_info(data, position, end)
        if info is not None and info.pixels >= min_pixels:
            found.append(info)
            position += info.length              # a thumbnail inside its APP1 is not listed twice
        else:
            position += 3
    return found
