"""
Camera RAW files: EXIF and the largest embedded JPEG preview.

Containers:
  - TIFF-based (CR2, NEF / NRW, ARW / SRF / SR2, DNG, ORF, RW2, PEF): the IFD chain with its SubIFDs; previews are
    JPEGInterchangeFormat pointers, strips / tiles coded as JPEG (compression 6 / 7 with a baseline JPEG inside),
    and the RW2 JpgFromRaw tag (0x002E). The raw sensor IFD (CFA / LinearRaw) gives the sensor size.
  - RAF (Fujifilm): a fixed header with the offset and length of a full JPEG (with its own EXIF).
  - CR3 (Canon, ISO-BMFF): the EXIF blocks CMT1-CMT4 in the Canon uuid box of moov, the PRVW / THMB boxes, and the
    full-size JPEG at the start of mdat.
When the structure names no preview (an unknown variant, a JPEG pointer inside a maker note), a bounded scan of the
file for well-formed JPEG streams finds it. The largest decodable one wins.

The preview is the image the CAMERA rendered when the photo was taken (its picture style, white balance, noise
reduction), not a development of the sensor data: every description says so. A full development needs rawpy
(LibRaw), used only when installed.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.photos import PhotoError, guarded
from engine.formats.photos.bmff import iter_boxes
from engine.formats.photos.jpeg import JpegInfo, exif_block, jpeg_info, scan_jpegs
from engine.formats.photos.source import mapped
from engine.formats.photos.tiff import TiffFile, exif_summary, is_tiff_header, parse_tiff, portable_exif

CANON_CR3_UUID = bytes.fromhex("85c0b687820f11e08111f4ce462b6a48")
CANON_PRVW_UUID = bytes.fromhex("eaf42b5e1c984b88b9fbb7dc406e4d16")
PREVIEW_NOTE = ("the camera's embedded JPEG preview (the camera's own rendering), not a development of the RAW "
                "sensor data")
FORMAT_NAMES = {".cr2": "Canon CR2", ".cr3": "Canon CR3", ".nef": "Nikon NEF", ".nrw": "Nikon NRW",
                ".arw": "Sony ARW", ".srf": "Sony SRF", ".sr2": "Sony SR2", ".dng": "Adobe DNG",
                ".orf": "Olympus ORF", ".raf": "Fujifilm RAF", ".rw2": "Panasonic RW2", ".pef": "Pentax PEF"}


@dataclass
class RawInfo:
    format: str
    container: str                            # "TIFF", "RAF", "ISO-BMFF"
    exif: dict = field(default_factory=dict)
    sensor: tuple[int, int] | None = None     # raw sensor width x height when the container says it
    bits: int = 0
    previews: list[JpegInfo] = field(default_factory=list)      # decodable, largest first
    lossless_streams: int = 0                 # lossless-JPEG raw data (SOF3), not previews

    @property
    def preview(self) -> JpegInfo | None:
        return self.previews[0] if self.previews else None


@guarded
def read_raw(path: Path, max_bytes: int) -> RawInfo:
    with mapped(path, max_bytes) as data:
        return _read(data, Path(path).suffix.lower())


@guarded
def preview_jpeg(path: Path, max_bytes: int) -> tuple[bytes, RawInfo]:
    """The bytes of the largest decodable embedded JPEG, with the file's facts."""
    with mapped(path, max_bytes) as data:
        info = _read(data, Path(path).suffix.lower())
        if info.preview is None:
            raise PhotoError("no embedded JPEG preview found in this RAW file" + _development_hint())
        start = info.preview.offset
        return bytes(data[start:start + info.preview.length]), info


@guarded
def container_exif(path: Path, max_bytes: int, size: tuple[int, int] | None = None, *,
                   keep_gps: bool = False) -> bytes | None:
    """
    The camera's EXIF from the RAW container as a portable block for a converted image (tiff.portable_exif):
    IFD0 / EXIF / GPS IFDs of a TIFF container, the CMT1 / CMT2 / CMT4 blocks of a CR3, the APP1 of the RAF's JPEG.
    The GPS IFD only with keep_gps=True. None when the file has none.
    """
    with mapped(path, max_bytes) as data:
        head = bytes(data[:16])
        if is_tiff_header(head):
            tiff = parse_tiff(data)
            return portable_exif([(data, tiff, kind, kind) for kind in ("ifd0", "exif", "gps")], size,
                                 keep_gps=keep_gps)
        if head[4:8] == b"ftyp":
            roles = {b"CMT1": "ifd0", b"CMT2": "exif", b"CMT4": "gps"}
            sources = []
            for box in iter_boxes(data, 0, len(data)):
                if box.type != b"moov":
                    continue
                for child in iter_boxes(data, box.payload, box.end):
                    if child.type == b"uuid" and child.uuid == CANON_CR3_UUID:
                        for part in iter_boxes(data, child.payload, child.end):
                            if part.type in roles:
                                block = bytes(data[part.payload:part.end])
                                try:
                                    sources.append((block, parse_tiff(block), "ifd0", roles[part.type]))
                                except (PhotoError, struct.error):
                                    continue
            return portable_exif(sources, size, keep_gps=keep_gps)
        if head.startswith(b"FUJIFILMCCD-RAW") and len(data) >= 108:
            offset, length = struct.unpack(">II", data[84:92])
            block = exif_block(bytes(data[offset:offset + min(length, 256 * 1024)]))
            if block:
                tiff = parse_tiff(block)
                return portable_exif([(block, tiff, kind, kind) for kind in ("ifd0", "exif", "gps")], size,
                                     keep_gps=keep_gps)
    return None


def _read(data: bytes, suffix: str) -> RawInfo:
    name = FORMAT_NAMES.get(suffix, "camera RAW")
    head = bytes(data[:16])
    if head.startswith(b"FUJIFILMCCD-RAW"):
        info = RawInfo(name if suffix == ".raf" else "Fujifilm RAF", "RAF")
        candidates = _raf(data, info)
    elif head[4:8] == b"ftyp":
        info = RawInfo(name, "ISO-BMFF")
        candidates = _cr3(data, info)
    elif is_tiff_header(head):
        info = RawInfo(name, "TIFF")
        candidates = _tiff(data, info)
    else:
        raise PhotoError(f"not a {name} file (unknown header)")
    if not candidates:
        candidates = scan_jpegs(data, min_pixels=64 * 64)
    unique: dict[int, JpegInfo] = {}
    for candidate in candidates:
        if candidate.process == 0xC3:
            info.lossless_streams += 1
        elif candidate.decodable:
            unique.setdefault(candidate.offset, candidate)
    info.previews = sorted(unique.values(), key=lambda j: -j.pixels)
    return info


def _tiff(data: bytes, info: RawInfo) -> list[JpegInfo]:
    tiff = parse_tiff(data)
    info.exif = exif_summary(tiff)
    _sensor(tiff, info)
    found: list[JpegInfo] = []
    for ifd in tiff.ifds:
        pointer, length = ifd.first(0x0201), ifd.first(0x0202)
        if isinstance(pointer, int) and isinstance(length, int) and pointer > 0:
            _add(found, data, tiff.base + pointer, tiff.base + pointer + length)
        if ifd.first(0x0103) in (6, 7):
            for tag_offsets, tag_counts in ((0x0111, 0x0117), (0x0144, 0x0145)):
                offsets, counts = ifd.get(tag_offsets), ifd.get(tag_counts)
                if isinstance(offsets, int) and isinstance(counts, int):
                    _add(found, data, tiff.base + offsets, tiff.base + offsets + counts)
        jpg_from_raw = ifd.tags.get(0x002E)                   # RW2: an UNDEFINED blob holding a JPEG
        if jpg_from_raw is not None and jpg_from_raw.count > 1000:
            _add(found, data, jpg_from_raw.offset, jpg_from_raw.offset + jpg_from_raw.count)
    return found


def _sensor(tiff: TiffFile, info: RawInfo) -> None:
    best = None
    for ifd in tiff.ifds:
        photometric = ifd.first(0x0106)
        width, height = ifd.first(0x0100), ifd.first(0x0101)
        if not (isinstance(width, int) and isinstance(height, int)):
            continue
        is_raw = photometric in (32803, 34892) or (ifd.first(0x00FE) == 0 and ifd.first(0x0103) not in (6, 7, 1)
                                                  and ifd.kind != "ifd1")
        if is_raw and (best is None or width * height > best[0] * best[1]):
            best = (width, height)
            bits = ifd.first(0x0102)
            info.bits = bits if isinstance(bits, int) else 0
    info.sensor = best


def _add(found: list[JpegInfo], data: bytes, start: int, end: int) -> None:
    if 0 < start < len(data):
        candidate = jpeg_info(data, start, min(len(data), max(end, start)) if end > start else None)
        if candidate is None and data[start:start + 3] == b"\xff\xd8\xff":
            candidate = jpeg_info(data, start)                # declared length short: walk to the real end
        if candidate is not None:
            found.append(candidate)


def _raf(data: bytes, info: RawInfo) -> list[JpegInfo]:
    if len(data) < 108:
        raise PhotoError("RAF header too short")
    model = bytes(data[28:60]).split(b"\x00", 1)[0].decode("latin-1").strip()
    offset, length = struct.unpack(">II", data[84:92])
    found: list[JpegInfo] = []
    _add(found, data, offset, offset + length)
    if found:
        block = exif_block(bytes(data[found[0].offset:found[0].offset + min(found[0].length, 256 * 1024)]))
        if block:
            try:
                info.exif = exif_summary(parse_tiff(block))
            except (PhotoError, struct.error):
                pass
    if model and "camera" not in info.exif:
        info.exif = {"camera": model, **info.exif}
    return found


def _cr3(data: bytes, info: RawInfo) -> list[JpegInfo]:
    found: list[JpegInfo] = []
    exif: dict = {}
    for box in iter_boxes(data, 0, len(data)):
        if box.type == b"moov":
            for child in iter_boxes(data, box.payload, box.end):
                if child.type == b"uuid" and child.uuid == CANON_CR3_UUID:
                    for part in iter_boxes(data, child.payload, child.end):
                        if part.type in (b"CMT1", b"CMT2", b"CMT3", b"CMT4"):
                            try:
                                facts = exif_summary(parse_tiff(bytes(data[part.payload:part.end])))
                            except (PhotoError, struct.error):
                                continue
                            exif.update({k: v for k, v in facts.items() if k not in exif})
                        elif part.type == b"THMB":
                            found.extend(scan_jpegs(data, part.payload, part.end))
        elif box.type == b"uuid" and box.uuid == CANON_PRVW_UUID:
            found.extend(scan_jpegs(data, box.payload, box.end))
        elif box.type == b"mdat":
            first = jpeg_info(data, box.payload, box.end)      # track 1: the full-size camera JPEG
            if first is not None:
                found.append(first)
    info.exif = exif
    return found


def _development_hint() -> str:
    try:
        import rawpy  # noqa: F401

        return " (a full development with rawpy is possible: convert_photo with develop=true)"
    except ImportError:
        return " (a full development needs rawpy / LibRaw, not installed)"


def rawpy_available() -> bool:
    try:
        import rawpy  # noqa: F401

        return True
    except ImportError:
        return False


def develop(path: Path, max_bytes: int, max_pixels: int):
    """
    A full development of the sensor data with rawpy (LibRaw) when installed: camera white balance, sRGB, 8 bit, the
    camera's orientation applied. PhotoError when rawpy is missing, the file is too large or LibRaw cannot read it.
    """
    try:
        import rawpy
    except ImportError as exc:
        raise PhotoError("rawpy (LibRaw) is not installed") from exc
    from PIL import Image

    size = Path(path).stat().st_size
    if size > max_bytes:
        raise PhotoError(f"file too large: {size // (1024 * 1024)} MB (limit {max_bytes // (1024 * 1024)} MB)")
    try:
        with rawpy.imread(str(path)) as raw:
            sizes = raw.sizes
            if sizes.raw_width * sizes.raw_height > max_pixels:
                raise PhotoError(f"{sizes.raw_width}x{sizes.raw_height} sensor pixels is over the limit "
                                 f"({max_pixels // 1_000_000} MP)")
            rgb = raw.postprocess(use_camera_wb=True, output_bps=8)
    except PhotoError:
        raise
    except Exception as exc:                       # LibRaw's own errors (unsupported camera, damaged data)
        raise PhotoError(f"LibRaw could not develop this file: {type(exc).__name__}: {exc}") from exc
    return Image.fromarray(rgb)
