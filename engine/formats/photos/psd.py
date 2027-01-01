"""
Adobe Photoshop PSD (version 1) and PSB (version 2, "large document") files.

Layout: a 26-byte header (channels, size, depth, colour mode), the colour mode data (the palette of indexed
images), the image resources (8BIM blocks: resolution, ICC profile, EXIF, the JPEG thumbnail), the layer and mask
section, and the composite ("merged") image. Lengths are 4 bytes in PSD and 8 bytes in PSB for the sections, the
channel data of layers, the RLE row counts (2 / 4 bytes) and some tagged blocks.

Read here:
  - layers: name (the Unicode "luni" block when present), bounds, opacity, blend mode, visibility, clipping, the
    groups (lsct section dividers, shown as a tree), type and smart-object layers marked; 16 / 32-bit documents
    keep their layers in the Lr16 / Lr32 tagged block, read the same way;
  - channel data: raw, RLE (PackBits, row byte counts first), ZIP and ZIP with prediction (8 / 16 bit);
  - the composite image and the layer images converted to 8-bit RGB(A): grayscale, RGB, CMYK (naive, no ICC
    profile: Photoshop stores CMYK inverted), Lab (D50 -> sRGB), indexed (palette), bitmap (1 bit), duotone and
    multichannel (shown as grayscale); 16-bit scaled, 32-bit float through the sRGB curve.
A document saved without "maximize compatibility" may have an empty composite: the thumbnail resource is then the
preview, and the description says so.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from engine.formats.photos import PhotoError, guarded
from engine.formats.photos.source import mapped

MODES = {0: "bitmap", 1: "grayscale", 2: "indexed", 3: "RGB", 4: "CMYK", 7: "multichannel", 8: "duotone", 9: "Lab"}
BLEND_MODES = {
    "pass": "pass through", "norm": "normal", "diss": "dissolve", "dark": "darken", "mul ": "multiply",
    "idiv": "color burn", "lbrn": "linear burn", "dkCl": "darker color", "lite": "lighten", "scrn": "screen",
    "div ": "color dodge", "lddg": "linear dodge (add)", "lgCl": "lighter color", "over": "overlay",
    "sLit": "soft light", "hLit": "hard light", "vLit": "vivid light", "lLit": "linear light", "pLit": "pin light",
    "hMix": "hard mix", "diff": "difference", "smud": "exclusion", "fsub": "subtract", "fdiv": "divide",
    "hue ": "hue", "sat ": "saturation", "colr": "color", "lum ": "luminosity",
}
PSB_LONG_KEYS = {b"LMsk", b"Lr16", b"Lr32", b"Layr", b"Mt16", b"Mt32", b"Mtrn", b"Alph", b"FMsk", b"lnk2", b"FEid",
                 b"FXid", b"PxSD"}
MAX_LAYERS = 4000
MAX_CHANNELS = 56
MAX_THUMBNAIL_PIXELS = 4096 * 4096   # the thumbnail resource is a small JPEG: a larger size is a hostile header


@dataclass
class Channel:
    id: int                           # 0, 1, 2... colour; -1 transparency; -2 user mask; -3 real user mask
    length: int
    offset: int = 0                   # where its data (compression + bytes) starts


@dataclass
class Layer:
    index: int                        # bottom = 0, as stored
    name: str
    top: int
    left: int
    bottom: int
    right: int
    channels: list[Channel]
    blend: str
    opacity: int                      # 0-255
    clipping: bool
    visible: bool
    kind: str = "pixel"               # pixel, group, group end, type, smart object, adjustment / fill
    depth: int = 0                    # nesting level in groups (computed)
    mask_bounds: tuple[int, int, int, int] | None = None

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)


@dataclass
class PsdFile:
    version: int                      # 1 PSD, 2 PSB
    channels: int
    width: int
    height: int
    depth: int
    mode: int
    palette: bytes = b""
    resources: dict[int, tuple[int, int]] = field(default_factory=dict)        # id -> (offset, length)
    layers: list[Layer] = field(default_factory=list)
    merged_alpha: bool = False        # negative layer count: the first extra channel is the composite's alpha
    image_offset: int = 0             # composite image data
    resolution: float = 0.0           # pixels per inch, when the resource says it
    icc: bool = False

    @property
    def format(self) -> str:
        return "PSB" if self.version == 2 else "PSD"

    @property
    def mode_name(self) -> str:
        return MODES.get(self.mode, f"mode {self.mode}")


class Reader:
    def __init__(self, data: bytes, start: int = 0, end: int | None = None):
        self.data, self.pos, self.end = data, start, len(data) if end is None else end

    def take(self, count: int) -> bytes:
        if count < 0 or self.pos + count > self.end:
            raise PhotoError("PSD data ends early (damaged or truncated file)")
        chunk = self.data[self.pos:self.pos + count]
        self.pos += count
        return chunk

    def u8(self) -> int:
        return self.take(1)[0]

    def u16(self) -> int:
        return struct.unpack(">H", self.take(2))[0]

    def i16(self) -> int:
        return struct.unpack(">h", self.take(2))[0]

    def u32(self) -> int:
        return struct.unpack(">I", self.take(4))[0]

    def i32(self) -> int:
        return struct.unpack(">i", self.take(4))[0]

    def u64(self) -> int:
        return struct.unpack(">Q", self.take(8))[0]


def parse_psd(data: bytes) -> PsdFile:
    reader = Reader(data)
    if reader.take(4) != b"8BPS":
        raise PhotoError("not a Photoshop file (no 8BPS signature)")
    version = reader.u16()
    if version not in (1, 2):
        raise PhotoError(f"unknown Photoshop file version {version}")
    reader.take(6)
    channels, height, width, depth, mode = reader.u16(), reader.u32(), reader.u32(), reader.u16(), reader.u16()
    if not 1 <= channels <= MAX_CHANNELS or depth not in (1, 8, 16, 32) or not width or not height:
        raise PhotoError(f"invalid Photoshop header ({channels} channels, {width}x{height}, {depth} bit)")
    psd = PsdFile(version, channels, width, height, depth, mode)
    long = version == 2
    length = reader.u32()                                       # colour mode data
    psd.palette = bytes(reader.take(length))
    length = reader.u32()                                       # image resources
    _resources(data, reader.pos, reader.pos + length, psd)
    reader.pos += length
    section = reader.u64() if long else reader.u32()           # layer and mask information
    section_end = reader.pos + section
    if section_end > len(data):
        raise PhotoError("PSD layer section outside the file")
    if section:
        _layer_section(data, reader.pos, section_end, psd)
    psd.image_offset = section_end
    _nest(psd.layers)
    return psd


def _resources(data: bytes, start: int, end: int, psd: PsdFile) -> None:
    reader = Reader(data, start, end)
    for _ in range(4096):
        if reader.pos + 12 > end or reader.take(4) != b"8BIM":
            return
        resource = reader.u16()
        name_length = reader.u8()
        reader.take(name_length + (0 if name_length % 2 else 1))     # Pascal string padded to an even size
        size = reader.u32()
        psd.resources[resource] = (reader.pos, size)
        if resource == 0x03ED and size >= 4:                    # ResolutionInfo: 16.16 fixed pixels per inch
            psd.resolution = struct.unpack(">I", data[reader.pos:reader.pos + 4])[0] / 65536
        if resource == 0x040F:
            psd.icc = True
        reader.take(size + size % 2)


def _layer_section(data: bytes, start: int, end: int, psd: PsdFile) -> None:
    long = psd.version == 2
    reader = Reader(data, start, end)
    info_length = reader.u64() if long else reader.u32()
    info_end = reader.pos + info_length
    if info_length:
        _layer_info(data, reader.pos, info_end, psd)
    reader.pos = info_end
    if reader.pos + 4 <= end:                                   # global layer mask info
        mask = reader.u32()
        reader.pos += mask
    # Tagged blocks: 16 / 32-bit documents keep the layers in Lr16 / Lr32
    for key, block_start, block_end in _tagged_blocks(data, reader.pos, end, long, pad=4):
        if key in (b"Lr16", b"Lr32", b"Layr") and not psd.layers:
            _layer_info(data, block_start, block_end, psd)


def _tagged_blocks(data: bytes, start: int, end: int, long: bool, pad: int = 2):
    reader = Reader(data, start, end)
    for _ in range(1024):
        if reader.pos + 12 > end:
            return
        signature = reader.take(4)
        if signature not in (b"8BIM", b"8B64"):
            return
        key = bytes(reader.take(4))
        size = reader.u64() if long and key in PSB_LONG_KEYS else reader.u32()
        if reader.pos + size > end:
            return
        yield key, reader.pos, reader.pos + size
        reader.pos += size
        if size % pad and reader.pos + (pad - size % pad) <= end and data[reader.pos:reader.pos + 4] not in (b"8BIM", b"8B64"):
            reader.pos += pad - size % pad          # padding is 2 or 4 bytes depending on the writer: tolerate both


def _layer_info(data: bytes, start: int, end: int, psd: PsdFile) -> None:
    long = psd.version == 2
    reader = Reader(data, start, end)
    count = reader.i16()
    if count < 0:
        psd.merged_alpha = True
        count = -count
    if count > MAX_LAYERS:
        raise PhotoError(f"too many layers ({count})")
    layers: list[Layer] = []
    for index in range(count):
        top, left, bottom, right = reader.i32(), reader.i32(), reader.i32(), reader.i32()
        channel_count = reader.u16()
        if channel_count > MAX_CHANNELS:
            raise PhotoError(f"layer with {channel_count} channels")
        channels = [Channel(reader.i16(), reader.u64() if long else reader.u32()) for _ in range(channel_count)]
        if reader.take(4) != b"8BIM":
            raise PhotoError("damaged layer record (no blend signature)")
        blend = bytes(reader.take(4)).decode("latin-1")
        opacity, clipping, flags = reader.u8(), reader.u8(), reader.u8()
        reader.u8()
        extra = reader.u32()
        extra_end = reader.pos + extra
        layer = Layer(index, "", top, left, bottom, right, channels, BLEND_MODES.get(blend, blend.strip()), opacity,
                      bool(clipping), not flags & 2)
        mask_length = reader.u32()
        if mask_length >= 16:
            mask = Reader(data, reader.pos, reader.pos + mask_length)
            layer.mask_bounds = (mask.i32(), mask.i32(), mask.i32(), mask.i32())
        reader.pos += mask_length
        ranges = reader.u32()                                    # blending ranges
        reader.pos += ranges
        name_length = reader.u8()
        layer.name = bytes(reader.take(name_length)).decode("mac_roman", "replace")
        reader.pos += (4 - (name_length + 1) % 4) % 4
        for key, block_start, block_end in _tagged_blocks(data, reader.pos, extra_end, long):
            if key == b"luni" and block_end - block_start >= 4:
                chars = struct.unpack(">I", data[block_start:block_start + 4])[0]
                raw = data[block_start + 4:min(block_end, block_start + 4 + 2 * chars)]
                layer.name = bytes(raw).decode("utf-16-be", "replace").rstrip("\x00")
            elif key in (b"lsct", b"lsdk") and block_end - block_start >= 4:
                kind = struct.unpack(">I", data[block_start:block_start + 4])[0]
                layer.kind = {1: "group", 2: "group", 3: "group end"}.get(kind, layer.kind)
                if block_end - block_start >= 12 and data[block_start + 4:block_start + 8] == b"8BIM":
                    layer.blend = BLEND_MODES.get(bytes(data[block_start + 8:block_start + 12]).decode("latin-1"),
                                                  layer.blend)
            elif key == b"TySh" and layer.kind == "pixel":
                layer.kind = "type"
            elif key in (b"SoLd", b"PlLd", b"SoLE") and layer.kind == "pixel":
                layer.kind = "smart object"
            elif key in (b"SoCo", b"GdFl", b"PtFl", b"brit", b"levl", b"curv", b"expA", b"vibA", b"hue ", b"hue2",
                         b"blnc", b"blwh", b"phfl", b"mixr", b"clrL", b"nvrt", b"post", b"thrs", b"grdm",
                         b"selc") and layer.kind == "pixel":
                layer.kind = "adjustment / fill"
        reader.pos = extra_end
        layers.append(layer)
    for layer in layers:                                         # the channel image data follows, in record order
        for channel in layer.channels:
            channel.offset = reader.pos
            reader.pos += channel.length
            if reader.pos > end:
                raise PhotoError("layer channel data outside the file")
    psd.layers = layers


def _nest(layers: list[Layer]) -> None:
    """Group depth from the section dividers (stored bottom-up: the "group end" marker comes first)."""
    depth = 0
    for layer in layers:
        if layer.kind == "group end":
            layer.depth = depth
            depth += 1
        elif layer.kind == "group":
            depth = max(0, depth - 1)
            layer.depth = depth
        else:
            layer.depth = depth


# --------------------------------------------------------------------------- #
# Pixel data
# --------------------------------------------------------------------------- #

def _bytes_per_row(width: int, depth: int) -> int:
    return (width + 7) // 8 if depth == 1 else width * (depth // 8)


def _decode_rows(data: bytes, compression: int, rows: int, width: int, depth: int, reader: Reader | None,
                 counts: list[int] | None, long: bool) -> np.ndarray:
    """One channel plane (rows x width), as uint8 / uint16 / float32 (bitmap: uint8 0/1)."""
    row_bytes = _bytes_per_row(width, depth)
    expected = row_bytes * rows
    if compression == 0:
        raw = reader.take(expected)
    elif compression == 1:
        if counts is None:
            counts = [reader.u32() if long else reader.u16() for _ in range(rows)]
        raw = _unpack_rows(reader.take(sum(counts)), counts, row_bytes)
    elif compression in (2, 3):
        raw = _inflate(data, expected)
        if compression == 3:
            raw = _unpredict(raw, rows, width, depth)
    else:
        raise PhotoError(f"unknown PSD channel compression {compression}")
    return _plane(raw, rows, width, depth)


def _unpack_rows(chunk: bytes, counts: list[int], row_bytes: int) -> bytes:
    """RLE rows of a channel: Pillow's C PackBits decoder for the whole channel, row by row in Python if it fails."""
    from PIL import Image

    rows = len(counts)
    if rows and row_bytes:
        try:
            return Image.frombytes("L", (row_bytes, rows), bytes(chunk), "packbits", "L").tobytes()
        except (ValueError, OSError):
            pass                                  # a row that decodes short or long: per-row decoding below
    out = bytearray()
    position = 0
    for count in counts:
        out += _packbits(chunk[position:position + count], row_bytes)
        position += count
    return bytes(out)


def _packbits(chunk: bytes, size: int) -> bytes:
    out = bytearray()
    position, length = 0, len(chunk)
    while position < length and len(out) < size:
        header = chunk[position]
        position += 1
        if header < 128:
            out += chunk[position:position + header + 1]
            position += header + 1
        elif header > 128:
            if position < length:
                out += bytes((chunk[position],)) * (257 - header)
            position += 1
    if len(out) < size:
        out += bytes(size - len(out))
    return bytes(out[:size])


def _inflate(data: bytes, expected: int) -> bytes:
    decompressor = zlib.decompressobj()
    try:
        raw = decompressor.decompress(data, expected)
    except zlib.error as exc:
        raise PhotoError(f"damaged ZIP channel: {exc}") from exc
    return raw + bytes(max(0, expected - len(raw)))


def _unpredict(raw: bytes, rows: int, width: int, depth: int) -> bytes:
    if depth == 8:
        plane = np.frombuffer(raw, np.uint8).reshape(rows, width)
        return np.cumsum(plane, axis=1, dtype=np.uint8).tobytes()
    if depth == 16:
        plane = np.frombuffer(raw, ">u2").reshape(rows, width).astype(np.uint16)
        return np.cumsum(plane, axis=1, dtype=np.uint16).astype(">u2").tobytes()
    if depth == 32:
        # bytes of each row are split in 4 planes (all high bytes first), each delta-coded
        planes = np.frombuffer(raw, np.uint8).reshape(rows, width * 4)
        planes = np.cumsum(planes, axis=1, dtype=np.uint8).reshape(rows, 4, width)
        return planes.transpose(0, 2, 1).tobytes()
    raise PhotoError("ZIP prediction on a bitmap channel")


def _plane(raw: bytes, rows: int, width: int, depth: int) -> np.ndarray:
    if depth == 1:
        bits = np.unpackbits(np.frombuffer(raw, np.uint8).reshape(rows, -1), axis=1)[:, :width]
        return bits
    dtype = {8: np.uint8, 16: ">u2", 32: ">f4"}[depth]
    return np.frombuffer(raw, dtype).reshape(rows, width)


def to_uint8(plane: np.ndarray, depth: int) -> np.ndarray:
    if depth == 8:
        return plane.astype(np.uint8, copy=False)
    if depth == 16:
        return (plane.astype(np.uint32) >> 8).astype(np.uint8)
    if depth == 32:
        values = np.nan_to_num(plane.astype(np.float32), nan=0.0, posinf=1.0, neginf=0.0).clip(0, 1)
        return (srgb_encode(values) * 255 + 0.5).astype(np.uint8)
    return ((1 - plane) * 255).astype(np.uint8)                  # bitmap: 1 = black


def srgb_encode(linear: np.ndarray) -> np.ndarray:
    return np.where(linear <= 0.0031308, linear * 12.92, 1.055 * np.power(np.maximum(linear, 0), 1 / 2.4) - 0.055)


def composite_planes(data: bytes, psd: PsdFile, count: int | None = None) -> list[np.ndarray]:
    """The composite image channels as uint8 planes (the first `count` only: spot / alpha channels are not shown)."""
    reader = Reader(data, psd.image_offset)
    if reader.pos + 2 > len(data):
        raise PhotoError("the file has no composite image data")
    compression = reader.u16()
    rows, width, long = psd.height, psd.width, psd.version == 2
    size = _bytes_per_row(width, psd.depth) * rows
    wanted = psd.channels if count is None else max(1, min(count, psd.channels))
    planes = []
    if compression in (2, 3):                                     # one zlib stream for all the channels
        # A view of the rest of the file, not a copy (a PSB can be gigabytes)
        joined = _inflate(memoryview(data)[reader.pos:], size * wanted)
        for index in range(wanted):
            raw = joined[index * size:(index + 1) * size]
            if compression == 3:
                raw = _unpredict(raw, rows, width, psd.depth)
            planes.append(to_uint8(_plane(raw, rows, width, psd.depth), psd.depth))
        return planes
    counts_all = [reader.u32() if long else reader.u16() for _ in range(rows * psd.channels)] if compression == 1 else None
    for index in range(wanted):
        counts = counts_all[index * rows:(index + 1) * rows] if counts_all else None
        planes.append(to_uint8(_decode_rows(b"", compression, rows, width, psd.depth, reader, counts, long), psd.depth))
    return planes


def planes_to_rgba(planes: list[np.ndarray], psd: PsdFile, alpha: np.ndarray | None = None) -> np.ndarray:
    """uint8 planes of the document's colour mode -> an RGB or RGBA array."""
    mode = psd.mode
    if mode == 3 and len(planes) >= 3:
        rgb = np.stack(planes[:3], axis=-1)
    elif mode == 4 and len(planes) >= 4:
        c, m, y, k = (p.astype(np.uint16) for p in planes[:4])     # stored inverted: 255 = no ink
        rgb = np.stack([(c * k + 127) // 255, (m * k + 127) // 255, (y * k + 127) // 255], axis=-1).astype(np.uint8)
    elif mode == 9 and len(planes) >= 3:
        rgb = _lab_to_rgb(*planes[:3])
    elif mode == 2 and planes:
        palette = np.frombuffer(psd.palette[:768].ljust(768, b"\x00"), np.uint8).reshape(3, 256).T
        rgb = palette[planes[0]]
    elif planes:
        rgb = np.repeat(planes[0][..., None], 3, axis=-1)
    else:
        raise PhotoError("no colour channels")
    if alpha is not None:
        return np.concatenate([rgb, alpha[..., None]], axis=-1)
    return rgb


def _lab_to_rgb(l_plane, a_plane, b_plane) -> np.ndarray:
    lightness = l_plane.astype(np.float32) * 100 / 255
    a = a_plane.astype(np.float32) - 128
    b = b_plane.astype(np.float32) - 128
    fy = (lightness + 16) / 116
    fx, fz = fy + a / 500, fy - b / 200

    def inverse(t):
        return np.where(t > 6 / 29, t ** 3, 3 * (6 / 29) ** 2 * (t - 4 / 29))

    x, y, z = 0.9642 * inverse(fx), inverse(fy), 0.8249 * inverse(fz)      # D50 white
    matrix = np.array([[3.1339, -1.6169, -0.4906], [-0.9788, 1.9161, 0.0335], [0.0719, -0.2290, 1.4052]])  # D50->sRGB
    rgb = np.stack([x, y, z], axis=-1) @ matrix.T
    return (srgb_encode(rgb.clip(0, 1)) * 255 + 0.5).astype(np.uint8)


def layer_rgba(data: bytes, psd: PsdFile, layer: Layer) -> np.ndarray | None:
    """The pixels of one layer (its bounds) as RGBA uint8, or None for an empty layer."""
    if not layer.width or not layer.height or psd.depth == 1:
        return None
    long = psd.version == 2
    planes: dict[int, np.ndarray] = {}
    for channel in layer.channels:
        if channel.id < -1 or channel.length < 2:
            continue                                               # masks: not applied
        reader = Reader(data, channel.offset, channel.offset + channel.length)
        compression = reader.u16()
        body = bytes(data[reader.pos:channel.offset + channel.length]) if compression in (2, 3) else b""
        plane = _decode_rows(body, compression, layer.height, layer.width, psd.depth, reader, None, long)
        planes[channel.id] = to_uint8(plane, psd.depth)
    colour_ids = sorted(i for i in planes if i >= 0)
    if not colour_ids:
        return None
    alpha = planes.get(-1)
    if alpha is None:
        alpha = np.full((layer.height, layer.width), 255, np.uint8)
    return planes_to_rgba([planes[i] for i in colour_ids], psd, alpha)


# --------------------------------------------------------------------------- #
# Entry points
# --------------------------------------------------------------------------- #

@guarded
def read_psd(path: Path, max_bytes: int) -> PsdFile:
    with mapped(path, max_bytes) as data:
        return parse_psd(data)


@guarded
def embedded_metadata(path: Path, max_bytes: int) -> tuple[bytes | None, bytes | None]:
    """(ICC profile, EXIF block) from the image resources 0x040F and 0x0422; None for each one the file lacks."""
    with mapped(path, max_bytes) as data:
        psd = parse_psd(data)
        found: list[bytes | None] = []
        for resource in (0x040F, 0x0422):
            offset, size = psd.resources.get(resource, (0, 0))
            found.append(bytes(data[offset:offset + size]) if size and offset + size <= len(data) else None)
    return found[0], found[1]


@guarded
def composite_image(path: Path, max_bytes: int, max_pixels: int):
    """(PIL image of the composite, note): the merged image, or the thumbnail resource when it is empty."""
    from PIL import Image

    with mapped(path, max_bytes) as data:
        psd = parse_psd(data)
        if psd.width * psd.height > max_pixels:
            thumbnail = _thumbnail(data, psd)
            if thumbnail is not None:
                return thumbnail, (f"{psd.width}x{psd.height} is over the pixel limit: the embedded thumbnail "
                                   f"({thumbnail.width}x{thumbnail.height}) is shown")
            raise PhotoError(f"{psd.width}x{psd.height} pixels is over the limit ({max_pixels // 1_000_000} MP)")
        colours = {3: 3, 4: 4, 9: 3}.get(psd.mode, 1)
        planes = composite_planes(data, psd, colours + (1 if psd.merged_alpha else 0))
        alpha = planes[colours] if psd.merged_alpha and len(planes) > colours else None
        image = Image.fromarray(planes_to_rgba(planes, psd, alpha))
        if psd.layers and alpha is None and all(int(p.min()) == int(p.max()) for p in planes[:colours]):
            thumbnail = _thumbnail(data, psd)
            if thumbnail is not None:
                return thumbnail, "the composite image is empty (saved without maximize compatibility): thumbnail shown"
        return image, "composite (merged) image"


def _thumbnail(data: bytes, psd: PsdFile):
    from io import BytesIO

    from PIL import Image

    for resource in (0x040C, 0x0409):
        if resource in psd.resources:
            offset, size = psd.resources[resource]
            if size > 28:
                try:
                    with Image.open(BytesIO(bytes(data[offset + 28:offset + size]))) as image:
                        if image.width * image.height > MAX_THUMBNAIL_PIXELS:
                            continue
                        image.load()
                        thumb = image.convert("RGB")
                    if resource == 0x0409:                       # Photoshop 4 thumbnails are BGR
                        r, g, b = thumb.split()
                        thumb = Image.merge("RGB", (b, g, r))
                    return thumb
                except Exception:
                    continue
    return None


@guarded
def layer_images(path: Path, max_bytes: int, max_pixels: int, max_layers: int):
    """[(layer, PIL RGBA image or None)] for the pixel layers (bounded count and total pixels)."""
    from PIL import Image

    out = []
    with mapped(path, max_bytes) as data:
        psd = parse_psd(data)
        budget = max_pixels
        for layer in psd.layers:
            if layer.kind in ("group", "group end") or len(out) >= max_layers:
                continue
            pixels = layer.width * layer.height
            if pixels > budget:
                out.append((layer, None))
                continue
            array = layer_rgba(data, psd, layer)
            budget -= pixels
            out.append((layer, Image.fromarray(array, "RGBA") if array is not None else None))
    return psd, out
