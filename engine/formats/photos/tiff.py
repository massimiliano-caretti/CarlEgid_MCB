"""
TIFF structure reader (the container of most camera RAW files, DNG, and the EXIF block of JPEG / HEIF / CR3).

parse_tiff() walks the IFD chain from the header and follows the SubIFDs (0x014A), the EXIF IFD (0x8769) and the
GPS IFD (0x8825); it returns flat IFD records with their tags decoded (numbers, rationals as floats, text). The
header magic may be the standard 42 or a RAW variant (ORF "IIRO" / "IIRS" / "MMOR", RW2 "IIU\\0"). BigTIFF is not
used by cameras and is refused. Bounds: IFD count, entries per IFD, values per tag, cycles.

exif_summary() turns the tags into the readable facts (camera, lens, exposure, date, GPS, orientation).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from engine.formats.photos import PhotoError

MAX_IFDS = 64
MAX_ENTRIES = 1000
MAX_VALUES = 4096                     # longer arrays (strip tables, maker notes) keep only offset and count

TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4}
SUBIFD_TAGS = {0x014A: "sub", 0x8769: "exif", 0x8825: "gps", 0xA005: "interop"}

ORIENTATIONS = {1: "normal", 2: "mirrored", 3: "rotated 180", 4: "flipped", 5: "mirrored + rotated 90 CW",
                6: "rotated 90 CW", 7: "mirrored + rotated 90 CCW", 8: "rotated 90 CCW"}


@dataclass
class Entry:
    type: int
    count: int
    offset: int                       # where the value bytes are (absolute in the buffer)
    value: object = None              # decoded value: int/float/str, tuple for arrays, None when too long


@dataclass
class Ifd:
    kind: str                         # "ifd0", "ifd1", "sub", "exif", "gps", "interop"
    offset: int
    tags: dict[int, Entry] = field(default_factory=dict)

    def get(self, tag: int, default=None):
        entry = self.tags.get(tag)
        if entry is None or entry.value is None:
            return default
        return entry.value

    def first(self, tag: int, default=None):
        value = self.get(tag, default)
        return value[0] if isinstance(value, tuple) and value else value


@dataclass
class TiffFile:
    endian: str                       # "<" or ">"
    base: int                         # offset of the TIFF header in the buffer (values are relative to it)
    ifds: list[Ifd] = field(default_factory=list)

    def tag(self, tag: int, kinds: tuple[str, ...] = ()):
        """The first value of a tag in IFD order (optionally only in some IFD kinds)."""
        for ifd in self.ifds:
            if (not kinds or ifd.kind in kinds) and ifd.get(tag) is not None:
                return ifd.get(tag)
        return None


def is_tiff_header(data: bytes) -> bool:
    return data[:4] in (b"II*\x00", b"MM\x00*", b"IIRO", b"IIRS", b"MMOR", b"IIU\x00")


def parse_tiff(data: bytes, base: int = 0, limit: int | None = None) -> TiffFile:
    """The TIFF structure starting at `base` in `data` (offsets in the file are relative to base)."""
    end = len(data) if limit is None else min(len(data), limit)
    head = data[base:base + 8]
    if len(head) < 8 or not is_tiff_header(head):
        raise PhotoError("not a TIFF structure")
    endian = "<" if head[:2] == b"II" else ">"
    if struct.unpack(endian + "H", head[2:4])[0] == 43:
        raise PhotoError("BigTIFF is not supported")
    first = struct.unpack(endian + "I", head[4:8])[0]
    tiff = TiffFile(endian, base)
    seen: set[int] = set()
    queue: list[tuple[str, int]] = [("ifd0", first)]
    chain_index = 0
    while queue and len(tiff.ifds) < MAX_IFDS:
        kind, offset = queue.pop(0)
        if offset <= 0 or offset in seen or base + offset + 2 > end:
            continue
        seen.add(offset)
        ifd, next_offset = _read_ifd(data, base, offset, endian, kind, end)
        tiff.ifds.append(ifd)
        for tag, sub_kind in SUBIFD_TAGS.items():
            entry = ifd.tags.get(tag)
            if entry is None or entry.value is None:
                continue
            values = entry.value if isinstance(entry.value, tuple) else (entry.value,)
            queue.extend((sub_kind, int(v)) for v in values[:16] if isinstance(v, int))
        if kind.startswith("ifd") and next_offset:
            chain_index += 1
            queue.insert(0, (f"ifd{chain_index}", next_offset))
    return tiff


def _read_ifd(data: bytes, base: int, offset: int, endian: str, kind: str, end: int) -> tuple[Ifd, int]:
    start = base + offset
    count = struct.unpack(endian + "H", data[start:start + 2])[0]
    if count > MAX_ENTRIES:
        raise PhotoError(f"TIFF IFD with {count} entries")
    ifd = Ifd(kind, offset)
    for index in range(count):
        position = start + 2 + index * 12
        raw = data[position:position + 12]
        if len(raw) < 12:
            break
        tag, kind_code, number = struct.unpack(endian + "HHI", raw[:8])
        size = TYPE_SIZES.get(kind_code)
        if size is None:
            continue
        total = size * number
        value_offset = position + 8 if total <= 4 else base + struct.unpack(endian + "I", raw[8:12])[0]
        entry = Entry(kind_code, number, value_offset)
        if value_offset + total <= end and (number <= MAX_VALUES or kind_code in (2, 7) and number <= 65536):
            entry.value = _decode(data[value_offset:value_offset + total], kind_code, number, endian)
        ifd.tags[tag] = entry
    tail = start + 2 + count * 12
    next_offset = struct.unpack(endian + "I", data[tail:tail + 4])[0] if tail + 4 <= end else 0
    return ifd, next_offset


def _decode(raw: bytes, kind: int, count: int, endian: str):
    if kind == 2:
        return raw.split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
    if kind == 7:
        return bytes(raw) if count > 4 else tuple(raw)
    if kind in (5, 10):
        code = "I" if kind == 5 else "i"
        pairs = struct.unpack(f"{endian}{2 * count}{code}", raw)
        values = tuple(pairs[i] / pairs[i + 1] if pairs[i + 1] else 0.0 for i in range(0, len(pairs), 2))
    else:
        code = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d", 13: "I"}[kind]
        values = struct.unpack(f"{endian}{count}{code}", raw)
    return values[0] if count == 1 else tuple(values)


# --------------------------------------------------------------------------- #
# EXIF facts
# --------------------------------------------------------------------------- #

def exif_summary(tiff: TiffFile) -> dict[str, object]:
    """Readable EXIF facts (only those present), in a stable order."""
    facts: dict[str, object] = {}

    def text(tag: int, kinds: tuple[str, ...] = ()) -> str:
        value = tiff.tag(tag, kinds)
        return value.strip() if isinstance(value, str) else ""

    make, model = text(0x010F, ("ifd0", "ifd1", "sub")), text(0x0110, ("ifd0", "ifd1", "sub"))
    camera = model if make and model.lower().startswith(make.split()[0].lower()) else f"{make} {model}".strip()
    if camera:
        facts["camera"] = camera
    lens = text(0xA434)
    if lens:
        facts["lens"] = lens
    date = text(0x9003) or text(0x0132)
    if date:
        facts["date"] = date
    exposure = tiff.tag(0x829A)
    if isinstance(exposure, float) and exposure > 0:
        facts["exposure"] = f"1/{round(1 / exposure)} s" if exposure < 0.5 else f"{exposure:g} s"
    fnumber = tiff.tag(0x829D)
    if isinstance(fnumber, float) and fnumber > 0:
        facts["aperture"] = f"f/{fnumber:.1f}".replace(".0", "")
    iso = tiff.tag(0x8827)
    if isinstance(iso, tuple):
        iso = iso[0] if iso else None
    if isinstance(iso, int) and iso > 0:
        facts["iso"] = iso
    focal = tiff.tag(0x920A)
    if isinstance(focal, float) and focal > 0:
        equivalent = tiff.tag(0xA405)
        facts["focal_length"] = f"{focal:g} mm" + (f" ({equivalent} mm equivalent)" if isinstance(equivalent, int)
                                                   and equivalent > 0 else "")
    orientation = tiff.tag(0x0112, ("ifd0",))
    if isinstance(orientation, int) and orientation in ORIENTATIONS:
        facts["orientation"] = orientation
    for tag, name in ((0x0131, "software"), (0x013B, "artist"), (0x8298, "copyright")):
        value = text(tag, ("ifd0",))
        if value:
            facts[name] = value
    gps = _gps(tiff)
    if gps:
        facts["gps"] = gps
    dng = tiff.tag(0xC612)
    if isinstance(dng, tuple) and len(dng) == 4:
        facts["dng_version"] = ".".join(str(v) for v in dng)
    return facts


def _gps(tiff: TiffFile) -> str:
    ifd = next((i for i in tiff.ifds if i.kind == "gps"), None)
    if ifd is None:
        return ""
    lat, lon = ifd.get(0x0002), ifd.get(0x0004)
    if not (isinstance(lat, tuple) and isinstance(lon, tuple) and len(lat) == 3 and len(lon) == 3):
        return ""
    latitude = lat[0] + lat[1] / 60 + lat[2] / 3600
    longitude = lon[0] + lon[1] / 60 + lon[2] / 3600
    if str(ifd.get(0x0001, "N")).upper().startswith("S"):
        latitude = -latitude
    if str(ifd.get(0x0003, "E")).upper().startswith("W"):
        longitude = -longitude
    return f"{latitude:.6f}, {longitude:.6f}"


def facts_text(facts: dict[str, object]) -> list[str]:
    """The EXIF facts as lines of a description."""
    labels = (("camera", "Camera"), ("lens", "Lens"), ("date", "Taken"), ("exposure", "Exposure"),
              ("aperture", "Aperture"), ("iso", "ISO"), ("focal_length", "Focal length"), ("gps", "GPS"),
              ("software", "Software"), ("artist", "Artist"), ("copyright", "Copyright"), ("dng_version", "DNG version"))
    lines = [f"{label}: {facts[key]}" for key, label in labels if key in facts]
    if "orientation" in facts and facts["orientation"] != 1:
        lines.append(f"Orientation: {ORIENTATIONS[int(facts['orientation'])]}")      # type: ignore[arg-type]
    return lines


# --------------------------------------------------------------------------- #
# A portable EXIF block for converted images (convert_photo)
# --------------------------------------------------------------------------- #

# IFD0 tags that describe the photo, not the layout of the source file's pixels: ImageDescription, Make, Model,
# Orientation (rewritten), X/YResolution, ResolutionUnit, Software, DateTime, Artist, Copyright. Strip / tile
# offsets, SubIFDs, thumbnails, XMP, DNG and maker-private tags belong to the source file and are never copied.
PORTABLE_IFD0_TAGS = frozenset({0x010E, 0x010F, 0x0110, 0x0112, 0x011A, 0x011B, 0x0128, 0x0131, 0x0132, 0x013B,
                                0x8298})
# EXIF IFD tags NOT copied: the MakerNote (private offsets that break once the block moves)
DROPPED_EXIF_TAGS = frozenset({0x927C})
MAX_PORTABLE_VALUE = 64 * 1024        # longer values (a huge UserComment) are left out
_UNITS = {3: 2, 8: 2, 4: 4, 9: 4, 11: 4, 13: 4, 5: 4, 10: 4, 12: 8}       # bytes swapped per element


def portable_exif(sources: list[tuple[bytes, TiffFile, str, str]], size: tuple[int, int] | None = None, *,
                  keep_gps: bool = False) -> bytes | None:
    """
    "Exif\\0\\0" + a little-endian TIFF block with the photo's EXIF, ready for Pillow's save(exif=...) of JPEG / PNG /
    TIFF / WebP; None when no source has a tag worth keeping.

    sources: (buffer, parsed TiffFile, IFD kind in it, role in the result: "ifd0" / "exif" / "gps"); the first
    source with a tag wins. A CR3 gives its CMT1 / CMT2 / CMT4 blocks (each an "ifd0") as ifd0 / exif / gps.
    The value bytes are copied as they are (rationals stay exact), byte-swapped when the source is big endian.
    Orientation is written as 1: convert_photo saves upright pixels. With `size`, PixelXDimension / PixelYDimension
    (when the source has them) give the size of the new image.
    The GPS IFD (the place where the photo was taken) is copied only with keep_gps=True: converted files can end up
    in shared artifacts, so the position is never passed on unless asked for.
    """
    roles: dict[str, dict[int, tuple[int, int, bytes]]] = {"ifd0": {}, "exif": {}, "gps": {}}
    for data, tiff, kind, role in sources:
        ifd = next((i for i in tiff.ifds if i.kind == kind), None)
        if ifd is None or (role == "gps" and not keep_gps):
            continue
        for tag, entry in ifd.tags.items():
            if tag in roles[role] or tag in SUBIFD_TAGS:
                continue
            if (role == "ifd0" and tag not in PORTABLE_IFD0_TAGS) or (role == "exif" and tag in DROPPED_EXIF_TAGS):
                continue
            length = TYPE_SIZES[entry.type] * entry.count
            if not 0 < length <= MAX_PORTABLE_VALUE or entry.offset + length > len(data):
                continue
            raw = bytes(data[entry.offset:entry.offset + length])
            unit = _UNITS.get(entry.type, 1)
            if tiff.endian == ">" and unit > 1:
                raw = b"".join(raw[i:i + unit][::-1] for i in range(0, length, unit))
            roles[role][tag] = (entry.type, entry.count, raw)
    if not any(roles.values()):
        return None
    roles["ifd0"][0x0112] = (3, 1, struct.pack("<H", 1))
    if size is not None:
        for tag, value in ((0xA002, size[0]), (0xA003, size[1])):
            if tag in roles["exif"]:
                roles["exif"][tag] = (4, 1, struct.pack("<I", value))
    # Layout: header, IFD0, EXIF IFD, GPS IFD, each followed by its long values
    order = ["ifd0"] + [role for role in ("exif", "gps") if roles[role]]
    pointers = {"exif": 0x8769, "gps": 0x8825}
    for role in order[1:]:
        roles["ifd0"][pointers[role]] = (4, 1, b"\x00\x00\x00\x00")         # filled once the offsets are known
    offsets, position = {}, 8
    for role in order:
        offsets[role] = position
        position += _ifd_size(roles[role])
    for role in order[1:]:
        roles["ifd0"][pointers[role]] = (4, 1, struct.pack("<I", offsets[role]))
    block = b"II*\x00" + struct.pack("<I", 8) + b"".join(_ifd_bytes(roles[role], offsets[role]) for role in order)
    return b"Exif\x00\x00" + block


def portable_exif_from_blocks(blocks: list[bytes], size: tuple[int, int] | None = None, *,
                              keep_gps: bool = False) -> bytes | None:
    """portable_exif() of EXIF blocks (a TIFF structure, "Exif\\0\\0" first or not), the first block's tags first;
    blocks that do not parse are skipped."""
    sources = _block_sources(blocks)
    return portable_exif(sources, size, keep_gps=keep_gps) if sources else None


def has_gps(blocks: list[bytes]) -> bool:
    """True when one of the EXIF blocks has a GPS IFD with at least one tag (convert_photo's note when it drops it)."""
    return any(ifd.kind == "gps" and ifd.tags for _block, tiff, _kind, _role in _block_sources(blocks)[::3]
               for ifd in tiff.ifds)          # [::3]: each block once (it gives three sources)


def _block_sources(blocks: list[bytes]) -> list[tuple[bytes, TiffFile, str, str]]:
    sources = []
    for block in blocks:
        block = bytes(block[6:]) if block[:6] == b"Exif\x00\x00" else bytes(block)
        try:
            tiff = parse_tiff(block)
        except (PhotoError, struct.error, IndexError, ValueError):
            continue
        sources += [(block, tiff, kind, kind) for kind in ("ifd0", "exif", "gps")]
    return sources


def _ifd_size(entries: dict[int, tuple[int, int, bytes]]) -> int:
    values = sum(len(raw) + len(raw) % 2 for _kind, _count, raw in entries.values() if len(raw) > 4)
    return 2 + 12 * len(entries) + 4 + values


def _ifd_bytes(entries: dict[int, tuple[int, int, bytes]], start: int) -> bytes:
    value_at = start + 2 + 12 * len(entries) + 4
    head, values = bytearray(struct.pack("<H", len(entries))), bytearray()
    for tag in sorted(entries):
        kind, count, raw = entries[tag]
        if len(raw) <= 4:
            head += struct.pack("<HHI", tag, kind, count) + raw.ljust(4, b"\x00")
        else:
            head += struct.pack("<HHII", tag, kind, count, value_at + len(values))
            values += raw + (b"\x00" if len(raw) % 2 else b"")
    return bytes(head + struct.pack("<I", 0) + values)
