"""
Icons: Windows .ico / .cur and Apple .icns — the entries read, every size decoded, icons written from an image.

  .ico / .cur  header (reserved 0, type 1 = icon / 2 = cursor, count) + 16-byte entries (width, height: 0 = 256,
               colours, planes / hotspot x, bits / hotspot y, size, offset); each image is a PNG or a BMP without its
               file header (AND mask after the pixels). Decoded through Pillow's IcoFile, entry by entry.
  .icns        "icns" + total length, then (type, length) chunks: is32 / il32 / ih32 / it32 RLE images with s8mk ...
               masks, ic07-ic14 / icp4-6 PNG or JPEG 2000 images, TOC, info. Decoded through Pillow for each size.
Writing: .ico with the requested sizes (default 16, 24, 32, 48, 64, 128, 256; PNG-compressed entries for 256),
.icns with Pillow's set (16 to 1024, retina pairs). The source is fitted into a square (transparent padding).
"""

from __future__ import annotations

import io
import struct
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.graphics import GraphicsError, check_size, guarded

ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
MAX_ENTRIES = 256


@dataclass
class IconEntry:
    width: int
    height: int
    bits: int = 0
    encoding: str = ""                 # PNG / BMP / RLE / JPEG 2000 / mask
    size: int = 0
    kind: str = ""                     # icns type code
    hotspot: tuple | None = None


@dataclass
class IconFile:
    format: str
    entries: list[IconEntry] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@guarded
def read_icon(path: Path) -> IconFile:
    check_size(path, 64 * 1024 * 1024)
    data = Path(path).read_bytes()
    if data[:4] == b"icns":
        return _read_icns(data)
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    if reserved != 0 or kind not in (1, 2) or not 0 < count <= MAX_ENTRIES:
        raise GraphicsError("not a Windows icon / cursor file")
    icon = IconFile("Windows cursor" if kind == 2 else "Windows icon")
    for number in range(count):
        w, h, _colours, _reserved, planes, bits, size, offset = struct.unpack_from("<BBBBHHII", data, 6 + 16 * number)
        if offset + size > len(data):
            icon.notes.append(f"entry {number + 1} points past the end of the file")
            continue
        encoding = "PNG" if data[offset:offset + 8] == b"\x89PNG\r\n\x1a\n" else "BMP"
        entry = IconEntry(w or 256, h or 256, bits if kind == 1 else 0, encoding, size)
        if encoding == "BMP" and size >= 16:
            entry.bits = struct.unpack_from("<H", data, offset + 14)[0]
        elif encoding == "PNG" and size >= 26:
            entry.width, entry.height = struct.unpack_from(">II", data, offset + 16)
        if kind == 2:
            entry.hotspot = (planes, bits)
        icon.entries.append(entry)
    return icon


ICNS_TYPES = {b"is32": (16, "RLE"), b"il32": (32, "RLE"), b"ih32": (48, "RLE"), b"it32": (128, "RLE"),
              b"s8mk": (16, "mask"), b"l8mk": (32, "mask"), b"h8mk": (48, "mask"), b"t8mk": (128, "mask"),
              b"icp4": (16, ""), b"icp5": (32, ""), b"icp6": (64, ""), b"ic07": (128, ""), b"ic08": (256, ""),
              b"ic09": (512, ""), b"ic10": (1024, ""), b"ic11": (32, ""), b"ic12": (64, ""), b"ic13": (256, ""),
              b"ic14": (512, ""), b"ic04": (16, "ARGB"), b"ic05": (32, "ARGB")}


def _read_icns(data: bytes) -> IconFile:
    total = struct.unpack_from(">I", data, 4)[0]
    icon = IconFile("Apple icns")
    offset = 8
    end = min(total, len(data))
    while offset + 8 <= end and len(icon.entries) < MAX_ENTRIES:
        kind, length = struct.unpack_from(">4sI", data, offset)
        if length < 8:
            raise GraphicsError("damaged icns chunk")
        body = data[offset + 8:offset + length]
        if kind in ICNS_TYPES:
            side, encoding = ICNS_TYPES[kind]
            if not encoding:
                encoding = "PNG" if body[:8] == b"\x89PNG\r\n\x1a\n" else "JPEG 2000" if body[4:8] == b"jP  " \
                    or body[:4] == b"\xff\x4f\xff\x51" else "ARGB"
            retina = kind in (b"ic11", b"ic12", b"ic13", b"ic14")
            entry = IconEntry(side, side, 32, encoding + (" @2x" if retina else ""), length - 8,
                              kind.decode("latin-1"))
            icon.entries.append(entry)
        elif kind not in (b"TOC ", b"icnV", b"name", b"info"):
            icon.notes.append(f"chunk {kind.decode('latin-1', 'replace')} not described")
        offset += length
    return icon


def icon_images(path: Path) -> list:
    """Every size of the icon as an RGBA image (largest first)."""
    from PIL import Image

    check_size(path, 64 * 1024 * 1024)
    data = Path(path).read_bytes()
    images = []
    if data[:4] == b"icns":
        with Image.open(io.BytesIO(data)) as picture:
            for size in sorted(picture.info.get("sizes", []), key=lambda s: s[0] * s[2], reverse=True)[:MAX_ENTRIES]:
                try:
                    width, height, factor = size
                    picture.size = (width, height)
                    picture.load(scale=factor)
                    images.append(picture.copy().convert("RGBA"))
                except (OSError, ValueError, SyntaxError, TypeError):
                    continue
    else:
        from PIL import IcoImagePlugin

        ico = IcoImagePlugin.IcoFile(io.BytesIO(data))
        for index in range(len(ico.entry)):
            try:
                images.append(ico.frame(index).convert("RGBA"))
            except (OSError, ValueError, SyntaxError):
                continue
        images.sort(key=lambda image: image.width * image.height, reverse=True)
    if not images:
        raise GraphicsError("no icon image could be decoded")
    return images


def squared(image):
    """The image centred in a transparent square."""
    from PIL import Image

    image = image.convert("RGBA")
    side = max(image.size)
    if image.width == image.height:
        return image
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(image, ((side - image.width) // 2, (side - image.height) // 2))
    return canvas


def write_icon(image, target: Path, fmt: str, sizes: list[int] | None = None) -> list[int]:
    """An .ico or .icns of the image; returns the sizes written."""
    picture = squared(image)
    if fmt == "ico":
        chosen = sorted({int(s) for s in (sizes or ICO_SIZES) if 1 <= int(s) <= 256})
        if not chosen:
            raise GraphicsError("icon sizes must be between 1 and 256")
        largest = max(chosen)
        base = picture.resize((largest, largest)) if picture.width < largest else picture
        base.save(target, "ICO", sizes=[(s, s) for s in chosen])
        return chosen
    if fmt == "icns":
        base = picture.resize((1024, 1024)) if picture.width < 1024 else picture
        base.save(target, "ICNS")
        return [16, 32, 64, 128, 256, 512, 1024]
    raise GraphicsError("icon formats: ico, icns")


def describe(path: Path, icon: IconFile) -> str:
    lines = [f"{icon.format} {Path(path).name}: {len(icon.entries)} images."]
    for entry in icon.entries:
        parts = [f"{entry.width}x{entry.height}"]
        if entry.bits:
            parts.append(f"{entry.bits}-bit")
        parts.append(entry.encoding)
        if entry.kind:
            parts.append(entry.kind)
        if entry.hotspot:
            parts.append(f"hotspot {entry.hotspot[0]},{entry.hotspot[1]}")
        parts.append(f"{entry.size:,} bytes")
        lines.append("  - " + ", ".join(parts))
    lines += icon.notes[:10]
    return "\n".join(lines)


def short_description(path: Path) -> str:
    icon = read_icon(path)
    sizes = sorted({entry.width for entry in icon.entries if entry.encoding != "mask"})
    return f"{icon.format}, sizes {', '.join(str(s) for s in sizes)}"
