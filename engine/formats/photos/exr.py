"""
OpenEXR images: header, pixels, tone-mapped preview, writer (numpy + zlib only).

File layout: magic 76 2f 31 01, a version word (2) with flags (0x200 single tiled part, 0x400 long names, 0x800
deep data, 0x1000 multi-part), one header per part (attributes: name, type, size, value; an empty name ends a
header), the chunk offset table(s) (uint64 each), then the chunks. A scanline chunk is y, size, data; a tile chunk
is tile x, tile y, level x, level y, size, data; in multi-part files every chunk starts with its part number.
Inside an uncompressed chunk the pixels go line by line, and inside a line channel by channel (in the sorted
channel-list order), little-endian HALF (2 bytes), FLOAT or UINT (4 bytes).

Compressions decoded here: NO, RLE, ZIPS (1 line per chunk) and ZIP (16 lines); RLE and ZIP data is byte-split
(the even bytes first) and delta-coded (+128) before compressing, and a chunk whose compressed form would be larger
is stored raw. PIZ, PXR24, B44 / B44A, DWAA / DWAB and HTJ2K need OpenEXR's own codecs: their header (and the 8-bit
preview attribute when the writer stored one) is still read, and the message says the pixels need OpenEXR.
Scanline and tiled parts are decoded (tiled: the full-resolution level); deep parts are described only.

tone_map() makes the 8-bit preview: scene-referred values (above 1.0) go through a Reinhard curve keyed on the
log-average luminance, display-referred ones are clipped; both then get the sRGB curve.
write_exr() writes a scanline file: NO, RLE, ZIPS or ZIP, HALF / FLOAT / UINT channels.
"""

from __future__ import annotations

import math
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from engine.formats.photos import PhotoError, guarded
from engine.formats.photos.source import mapped

MAGIC = b"\x76\x2f\x31\x01"
COMPRESSIONS = {0: "NO", 1: "RLE", 2: "ZIPS", 3: "ZIP", 4: "PIZ", 5: "PXR24", 6: "B44", 7: "B44A", 8: "DWAA",
                9: "DWAB", 10: "HTJ2K256", 11: "HTJ2K32"}
LINES_PER_CHUNK = {0: 1, 1: 1, 2: 1, 3: 16, 4: 32, 5: 16, 6: 32, 7: 32, 8: 32, 9: 256, 10: 256, 11: 32}
DECODED = {0, 1, 2, 3}
PIXEL_TYPES = {0: "uint", 1: "half", 2: "float"}
PIXEL_BYTES = {0: 4, 1: 2, 2: 4}
PIXEL_DTYPES = {0: "<u4", 1: "<f2", 2: "<f4"}
LINE_ORDERS = {0: "increasing Y", 1: "decreasing Y", 2: "random Y"}
MAX_ATTRIBUTES = 1000
MAX_PARTS = 64
MAX_CHANNELS_AT_LIMIT = 8      # channel samples decoded = channels x pixels, at most this many times max_pixels


@dataclass
class ExrChannel:
    name: str
    pixel_type: int
    linear: bool
    x_sampling: int
    y_sampling: int

    @property
    def type_name(self) -> str:
        return PIXEL_TYPES.get(self.pixel_type, f"type {self.pixel_type}")


@dataclass
class ExrPart:
    attributes: dict[str, tuple[str, object]] = field(default_factory=dict)       # name -> (type, value)
    channels: list[ExrChannel] = field(default_factory=list)
    offsets: list[int] = field(default_factory=list)

    def value(self, name: str, default=None):
        return self.attributes.get(name, (None, default))[1]

    @property
    def compression(self) -> int:
        return int(self.value("compression", 0))

    @property
    def compression_name(self) -> str:
        return COMPRESSIONS.get(self.compression, f"compression {self.compression}")

    @property
    def data_window(self) -> tuple[int, int, int, int]:
        return tuple(self.value("dataWindow", (0, 0, -1, -1)))                 # type: ignore[return-value]

    @property
    def width(self) -> int:
        x0, _, x1, _ = self.data_window
        return x1 - x0 + 1

    @property
    def height(self) -> int:
        _, y0, _, y1 = self.data_window
        return y1 - y0 + 1

    @property
    def kind(self) -> str:
        explicit = self.value("type")
        if explicit:
            return str(explicit)
        return "tiledimage" if "tiles" in self.attributes else "scanlineimage"


@dataclass
class ExrFile:
    version: int
    flags: int
    parts: list[ExrPart]

    @property
    def multipart(self) -> bool:
        return bool(self.flags & 0x10)

    @property
    def deep(self) -> bool:
        return bool(self.flags & 0x08) or any("deep" in p.kind for p in self.parts)


# --------------------------------------------------------------------------- #
# Header
# --------------------------------------------------------------------------- #

def _cstring(data: bytes, position: int, limit: int) -> tuple[str, int]:
    end = data.find(b"\x00", position, min(len(data), position + limit + 1))
    if end < 0:
        raise PhotoError("damaged EXR header (unterminated name)")
    return bytes(data[position:end]).decode("latin-1"), end + 1


def parse_exr(data: bytes) -> ExrFile:
    if data[:4] != MAGIC:
        raise PhotoError("not an OpenEXR file (wrong magic number)")
    word = struct.unpack("<I", data[4:8])[0]
    version, flags = word & 0xFF, word >> 8
    if version != 2:
        raise PhotoError(f"unknown OpenEXR version {version}")
    name_limit = 255 if flags & 0x04 else 31
    position = 8
    parts: list[ExrPart] = []
    while len(parts) < MAX_PARTS:
        part = ExrPart()
        for _ in range(MAX_ATTRIBUTES):
            name, position = _cstring(data, position, name_limit)
            if not name:
                break
            kind, position = _cstring(data, position, name_limit)
            size = struct.unpack("<i", data[position:position + 4])[0]
            position += 4
            if size < 0 or position + size > len(data):
                raise PhotoError(f"damaged EXR attribute {name}")
            raw = bytes(data[position:position + size])
            position += size
            part.attributes[name] = (kind, _attribute(kind, raw))
            if kind == "chlist":
                part.channels = _channels(raw)
        else:
            raise PhotoError("too many EXR attributes")
        parts.append(part)
        if not flags & 0x10:
            break
        if data[position:position + 1] == b"\x00":           # empty header: end of the multi-part headers
            position += 1
            break
    exr = ExrFile(version, flags, parts)
    for part in parts:                                       # chunk offset tables, one per part, in order
        count = _chunk_count(part)
        if position + 8 * count > len(data):
            raise PhotoError("EXR offset table outside the file")
        part.offsets = list(struct.unpack(f"<{count}Q", data[position:position + 8 * count]))
        position += 8 * count
    return exr


def _chunk_count(part: ExrPart) -> int:
    declared = part.value("chunkCount")
    if isinstance(declared, int) and declared >= 0:
        return min(declared, 10_000_000)
    if part.width <= 0 or part.height <= 0:
        return 0
    tiles = part.value("tiles")
    if tiles:
        tile_x, tile_y, _mode = tiles
        return math.ceil(part.width / max(1, tile_x)) * math.ceil(part.height / max(1, tile_y))   # level 0 only
    return math.ceil(part.height / LINES_PER_CHUNK.get(part.compression, 1))


def _channels(raw: bytes) -> list[ExrChannel]:
    channels, position = [], 0
    while position < len(raw) and raw[position] != 0:
        name, position = _cstring(raw, position, 255)
        if position + 16 > len(raw):
            raise PhotoError("damaged EXR channel list")
        pixel_type, linear, x_sampling, y_sampling = struct.unpack("<iB3xii", raw[position:position + 16])
        position += 16
        channels.append(ExrChannel(name, pixel_type, bool(linear), x_sampling, y_sampling))
    return channels


def _attribute(kind: str, raw: bytes):
    try:
        if kind == "box2i":
            return struct.unpack("<4i", raw)
        if kind == "box2f":
            return struct.unpack("<4f", raw)
        if kind in ("compression", "lineOrder", "envmap", "deepImageState"):
            return raw[0]
        if kind == "int":
            return struct.unpack("<i", raw)[0]
        if kind == "float":
            return struct.unpack("<f", raw)[0]
        if kind == "double":
            return struct.unpack("<d", raw)[0]
        if kind == "string":
            return raw.decode("utf-8", "replace")
        if kind == "stringvector":
            out, position = [], 0
            while position + 4 <= len(raw):
                size = struct.unpack("<i", raw[position:position + 4])[0]
                out.append(raw[position + 4:position + 4 + size].decode("utf-8", "replace"))
                position += 4 + size
            return out
        if kind in ("v2i", "v3i"):
            return struct.unpack(f"<{len(raw) // 4}i", raw)
        if kind in ("v2f", "v3f", "m33f", "m44f", "chromaticities"):
            return tuple(round(v, 6) for v in struct.unpack(f"<{len(raw) // 4}f", raw))
        if kind in ("v2d", "v3d", "m33d", "m44d"):
            return struct.unpack(f"<{len(raw) // 8}d", raw)
        if kind == "rational":
            numerator, denominator = struct.unpack("<iI", raw)
            return f"{numerator}/{denominator}"
        if kind == "tiledesc":
            tile_x, tile_y, mode = struct.unpack("<IIB", raw)
            return (tile_x, tile_y, mode)
        if kind == "timecode":
            return "0x%08x" % struct.unpack("<I", raw[:4])[0]
        if kind == "preview":
            width, height = struct.unpack("<II", raw[:8])
            return (width, height, raw[8:8 + 4 * width * height])
        if kind == "chlist":
            return f"{len(_channels(raw))} channels"
    except (struct.error, IndexError):
        return None
    return f"({kind}, {len(raw)} bytes)"


# --------------------------------------------------------------------------- #
# Pixels
# --------------------------------------------------------------------------- #

def _unscramble(raw: bytes) -> bytes:
    """Undo the delta coding (+128) and the byte split of RLE / ZIP chunks."""
    if not raw:
        return raw
    values = np.frombuffer(raw, np.uint8).astype(np.int16) - 128
    values[0] += 128
    t = (np.cumsum(values, dtype=np.int64) % 256).astype(np.uint8)
    t[0] = raw[0]
    out = np.empty_like(t)
    half = (len(t) + 1) // 2
    out[0::2] = t[:half]
    out[1::2] = t[half:]
    return out.tobytes()


def _scramble(raw: bytes) -> bytes:
    values = np.frombuffer(raw, np.uint8)
    t = np.concatenate([values[0::2], values[1::2]])
    d = np.empty_like(t)
    d[0] = t[0]
    d[1:] = (t[1:].astype(np.int16) - t[:-1].astype(np.int16) + 128 + 256) % 256
    return d.tobytes()


def _rle_decode(data: bytes, expected: int) -> bytes:
    out = bytearray()
    position, length = 0, len(data)
    while position < length and len(out) < expected:
        count = data[position] - 256 if data[position] > 127 else data[position]
        position += 1
        if count < 0:
            out += data[position:position - count]
            position -= count
        else:
            if position >= length:
                break
            out += bytes((data[position],)) * (count + 1)
            position += 1
    if len(out) != expected:
        raise PhotoError("damaged RLE chunk in the EXR file")
    return bytes(out)


def _rle_encode(raw: bytes) -> bytes:
    out = bytearray()
    position, length = 0, len(raw)
    while position < length:
        run = 1
        while position + run < length and run < 128 and raw[position + run] == raw[position]:
            run += 1
        if run >= 3:
            out += bytes((run - 1,)) + raw[position:position + 1]
            position += run
            continue
        start = position
        while position < length and position - start < 127:
            if (position + 2 < length and raw[position] == raw[position + 1] == raw[position + 2]):
                break
            position += 1
        out += bytes(((-(position - start)) & 0xFF,)) + raw[start:position]
    return bytes(out)


def _decompress(compression: int, data: bytes, expected: int) -> bytes:
    if len(data) == expected or compression == 0:          # stored raw (also when compression did not pay)
        if len(data) != expected:
            raise PhotoError("EXR chunk of the wrong size")
        return data
    if compression == 1:
        return _unscramble(_rle_decode(data, expected))
    if compression in (2, 3):
        decompressor = zlib.decompressobj()
        try:
            raw = decompressor.decompress(data, expected)
        except zlib.error as exc:
            raise PhotoError(f"damaged ZIP chunk in the EXR file: {exc}") from exc
        if len(raw) != expected:
            raise PhotoError("ZIP chunk of the wrong size in the EXR file")
        return _unscramble(raw)
    raise PhotoError(f"EXR compression {COMPRESSIONS.get(compression, compression)} is not decoded here")


def decode_part(data: bytes, exr: ExrFile, index: int, max_pixels: int) -> dict[str, np.ndarray]:
    """The channels of one part, full resolution (sampled channels skipped), as float32 / uint32 arrays."""
    part = exr.parts[index]
    if "deep" in part.kind:
        raise PhotoError("deep EXR data (several samples per pixel) is described, not decoded")
    if part.compression not in DECODED:
        raise PhotoError(f"EXR compression {part.compression_name} needs OpenEXR's own codec (not installed here); "
                         "NO, RLE, ZIPS and ZIP are decoded")
    width, height = part.width, part.height
    if width <= 0 or height <= 0:
        raise PhotoError("empty EXR data window")
    if width * height > max_pixels:
        raise PhotoError(f"{width}x{height} pixels is over the limit ({max_pixels // 1_000_000} MP)")
    channels = [c for c in part.channels if c.x_sampling == 1 and c.y_sampling == 1 and c.pixel_type in PIXEL_BYTES]
    if not channels:
        raise PhotoError("no full-resolution channels in this EXR part")
    if len(part.channels) * width * height > max_pixels * MAX_CHANNELS_AT_LIMIT:
        # every channel is decoded (a chunk interleaves them all): thousands of channels would exhaust the memory
        raise PhotoError(f"{len(part.channels)} channels of {width}x{height} pixels are over the limit "
                         f"({MAX_CHANNELS_AT_LIMIT} channels at {max_pixels // 1_000_000} MP)")
    planes = {c.name: np.zeros((height, width), np.uint32 if c.pixel_type == 0 else np.float32) for c in channels}
    all_channels = [c for c in part.channels if c.pixel_type in PIXEL_BYTES]
    y0 = part.data_window[1]
    tiles = part.value("tiles")
    prefix = 4 if exr.multipart else 0
    for offset in part.offsets:
        if offset <= 0 or offset + prefix + 8 > len(data):
            raise PhotoError("EXR chunk outside the file (truncated?)")
        position = offset + prefix
        if tiles:
            tile_x, tile_y, level_x, level_y, size = struct.unpack("<iiiii", data[position:position + 20])
            position += 20
            if level_x or level_y:
                continue
            left, top = tile_x * tiles[0], tile_y * tiles[1]
            block_w, block_h = min(tiles[0], width - left), min(tiles[1], height - top)
        else:
            y, size = struct.unpack("<ii", data[position:position + 8])
            position += 8
            left, top = 0, y - y0
            block_w, block_h = width, min(LINES_PER_CHUNK[part.compression], height - top)
        if block_w <= 0 or block_h <= 0 or top < 0 or left < 0 or size < 0 or position + size > len(data):
            raise PhotoError("damaged EXR chunk")
        line_bytes = sum(PIXEL_BYTES[c.pixel_type] * block_w for c in all_channels)
        raw = _decompress(part.compression, bytes(data[position:position + size]), line_bytes * block_h)
        lines = np.frombuffer(raw, np.uint8).reshape(block_h, line_bytes)
        column = 0
        for channel in all_channels:
            span = PIXEL_BYTES[channel.pixel_type] * block_w
            if channel.name in planes:
                values = lines[:, column:column + span].copy().view(PIXEL_DTYPES[channel.pixel_type])
                planes[channel.name][top:top + block_h, left:left + block_w] = values.reshape(block_h, block_w)
            column += span
    return planes


def tone_map(planes: dict[str, np.ndarray]):
    """An 8-bit RGB(A) PIL image from EXR channels (R G B [A], a layer's .R .G .B, Y, or the first channel)."""
    from PIL import Image

    def pick(*names):
        for name in names:
            if name in planes:
                return planes[name]
        return None

    layer = "" if "R" in planes or "Y" in planes else next(
        (n.rsplit(".", 1)[0] + "." for n in sorted(planes) if n.endswith((".R", ".r"))), "")
    red, green, blue = (pick(layer + c, layer + c.lower()) for c in "RGB")
    if red is not None and green is not None and blue is not None:
        rgb = np.stack([red, green, blue], axis=-1).astype(np.float32)
    else:
        source = pick("Y", layer + "Y")
        source = planes[sorted(planes)[0]] if source is None else source
        single = source.astype(np.float32)
        if source.dtype == np.uint32:                        # ids / counts: stretched to the visible range
            low, high = float(single.min()), float(single.max())
            single = (single - low) / (high - low) if high > low else np.zeros_like(single)
        rgb = np.repeat(single[..., None], 3, axis=-1)
    rgb = np.nan_to_num(rgb, nan=0.0, posinf=65504.0, neginf=0.0).clip(0, None)
    peak = float(np.percentile(rgb, 99.5)) if rgb.size else 0.0
    if peak > 1.0:                                           # scene-referred: Reinhard on the log-average key
        luminance = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
        key = float(np.exp(np.mean(np.log(luminance + 1e-4))))
        scaled = rgb * (0.18 / max(key, 1e-4))
        rgb = scaled / (1.0 + scaled)
    rgb = rgb.clip(0, 1)
    encoded = np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * np.power(rgb, 1 / 2.4) - 0.055)
    pixels = (encoded * 255 + 0.5).astype(np.uint8)
    alpha = pick(layer + "A", "A")
    if alpha is not None:
        alpha8 = (np.nan_to_num(alpha.astype(np.float32)).clip(0, 1) * 255 + 0.5).astype(np.uint8)
        return Image.fromarray(np.concatenate([pixels, alpha8[..., None]], axis=-1), "RGBA")
    return Image.fromarray(pixels, "RGB")


def preview_attribute(part: ExrPart):
    """The 8-bit RGBA preview some writers store in the header, as a PIL image (None when absent)."""
    from PIL import Image

    value = part.value("preview")
    if not value or not isinstance(value, tuple) or len(value) != 3:
        return None
    width, height, pixels = value
    if not width or not height or len(pixels) != 4 * width * height:
        return None
    return Image.frombytes("RGBA", (width, height), pixels)


# --------------------------------------------------------------------------- #
# Entry points
# --------------------------------------------------------------------------- #

@guarded
def read_exr(path: Path, max_bytes: int) -> ExrFile:
    with mapped(path, max_bytes) as data:
        return parse_exr(data)


@guarded
def exr_planes(path: Path, max_bytes: int, max_pixels: int, part: int = 0) -> tuple[ExrFile, dict[str, np.ndarray]]:
    with mapped(path, max_bytes) as data:
        exr = parse_exr(data)
        return exr, decode_part(data, exr, part, max_pixels)


@guarded
def exr_preview(path: Path, max_bytes: int, max_pixels: int):
    """(PIL image, note): the tone-mapped first part, or the stored preview when the pixels cannot be decoded."""
    with mapped(path, max_bytes) as data:
        exr = parse_exr(data)
        try:
            return tone_map(decode_part(data, exr, 0, max_pixels)), "tone-mapped preview of the HDR values"
        except PhotoError as exc:
            stored = preview_attribute(exr.parts[0])
            if stored is None:
                raise
            return stored, f"the file's own 8-bit preview attribute ({exc})"


def write_exr(path: Path, planes: dict[str, np.ndarray], compression: str = "zip", pixel_type: str = "half",
              attributes: dict[str, tuple[str, bytes]] | None = None) -> Path:
    """
    A single-part scanline EXR: channels sorted by name (the format requires it), all of the same size; pixel_type
    half / float / uint (uint channels keep uint32 values); compression none / rle / zips / zip.
    """
    codes = {"none": 0, "no": 0, "rle": 1, "zips": 2, "zip": 3}
    if compression.lower() not in codes:
        raise PhotoError(f"EXR compression {compression} is not written here (none, rle, zips, zip)")
    code = codes[compression.lower()]
    type_code = {"uint": 0, "half": 1, "float": 2}.get(pixel_type)
    if type_code is None:
        raise PhotoError(f"unknown EXR pixel type {pixel_type}")
    names = sorted(planes)
    if not names:
        raise PhotoError("no channels to write")
    height, width = np.asarray(planes[names[0]]).shape[:2]
    for name in names:
        if np.asarray(planes[name]).shape != (height, width):
            raise PhotoError("EXR channels must all have the same size")
    channel_list = b"".join(name.encode("latin-1") + b"\x00" + struct.pack("<iB3xii", type_code, 0, 1, 1)
                            for name in names) + b"\x00"
    header = [
        ("channels", "chlist", channel_list),
        ("compression", "compression", bytes((code,))),
        ("dataWindow", "box2i", struct.pack("<4i", 0, 0, width - 1, height - 1)),
        ("displayWindow", "box2i", struct.pack("<4i", 0, 0, width - 1, height - 1)),
        ("lineOrder", "lineOrder", b"\x00"),
        ("pixelAspectRatio", "float", struct.pack("<f", 1.0)),
        ("screenWindowCenter", "v2f", struct.pack("<2f", 0.0, 0.0)),
        ("screenWindowWidth", "float", struct.pack("<f", 1.0)),
    ]
    for name, (kind, raw) in (attributes or {}).items():
        header.append((name, kind, raw))
    body = bytearray(MAGIC + struct.pack("<I", 2))
    for name, kind, raw in header:
        body += name.encode("latin-1") + b"\x00" + kind.encode("latin-1") + b"\x00" + struct.pack("<i", len(raw)) + raw
    body += b"\x00"
    dtype = PIXEL_DTYPES[type_code]
    arrays = [np.asarray(planes[n]).astype(dtype) for n in names]
    lines = LINES_PER_CHUNK[code]
    chunks = []
    for top in range(0, height, lines):
        bottom = min(height, top + lines)
        raw = b"".join(arrays[i][y].tobytes() for y in range(top, bottom) for i in range(len(arrays)))
        if code == 1:
            packed = _rle_encode(_scramble(raw))
        elif code in (2, 3):
            packed = zlib.compress(_scramble(raw), 6)
        else:
            packed = raw
        if len(packed) >= len(raw):
            packed = raw
        chunks.append(struct.pack("<ii", top, len(packed)) + packed)
    table_start = len(body)
    position = table_start + 8 * len(chunks)
    offsets = []
    for chunk in chunks:
        offsets.append(position)
        position += len(chunk)
    body += struct.pack(f"<{len(offsets)}Q", *offsets)
    for chunk in chunks:
        body += chunk
    target = Path(path)
    target.write_bytes(bytes(body))
    return target
