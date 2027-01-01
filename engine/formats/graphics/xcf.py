"""
GIMP .xcf: a pure reader of the layers (and their composite), and the faithful export through GIMP when installed.

File layout (GIMP's devel-docs/xcf.txt), all integers big-endian:
  "gimp xcf " + version ("file" = 0, "v001" ...) + NUL, width, height, base type (RGB / grayscale / indexed),
  precision (version 4+), the image properties (type, length, payload ... PROP_END), the layer pointers then the
  channel pointers (each list ends with 0; pointers are 32-bit, 64-bit from version 11).
  A layer: width, height, type, name, properties (opacity, float opacity, visibility, offsets, mode, group item,
  item path, apply mask, parasites...), a hierarchy pointer and a layer-mask pointer. A hierarchy: width, height,
  bytes per pixel, the level pointers (only the first level is real). A level: width, height, the tile pointers:
  64 x 64 tiles row by row, stored raw, RLE (per byte plane: short and long runs / literals) or zlib-compressed;
  multi-byte channels are big-endian.
Precision: 8 / 16 / 32-bit integers, half and single (and double) floats, linear or perceptual; converted to 8-bit
sRGB-like values for the preview (linear values are gamma-encoded). Indexed images use the colormap.
The composite: XCF stores no merged image. CarlEgid composites the visible top-level layers (a group layer's
stored projection when present, else its children) with normal / multiply / screen / addition / darken / lighten /
difference / overlay, layer masks applied, each layer in GIMP's own spaces (gimp_space: legacy modes perceptual,
the legacy overlay drawn as the soft light it really is; 2.10+ modes composited in linear light); other modes are
drawn as normal and the notes say so. The faithful
composite (every mode, effects, text re-rendering) is GIMP's own: gimp_export() runs GIMP in batch mode.

Every pointer and length is bounds-checked against the file, tile sizes against the level, decompression capped.
"""

from __future__ import annotations

import functools
import logging
import struct
import zlib
from pathlib import Path

from engine.formats.graphics import GraphicsError, check_pixels, check_size, guarded, limits
from engine.formats.graphics.layered import Layer, LayeredImage, PixelBudget, PixelBudgetExceeded, composite, flatten_groups
from engine.formats.graphics.layered.compositing import LayerSpace
from engine.formats.graphics.layered.model import LEGACY_SOFT_LIGHT

logger = logging.getLogger(__name__)

TILE = 64
BASE_TYPES = {0: "RGB", 1: "grayscale", 2: "indexed"}
LAYER_CHANNELS = {0: 3, 1: 4, 2: 1, 3: 2, 4: 1, 5: 2}
LAYER_TYPES = {0: "RGB", 1: "RGBA", 2: "gray", 3: "gray + alpha", 4: "indexed", 5: "indexed + alpha"}
COMPRESSIONS = {0: "none", 1: "RLE", 2: "zlib", 3: "fractal"}
MODES = {0: "normal", 1: "dissolve", 2: "behind", 3: "multiply", 4: "screen", 5: "overlay", 6: "difference",
         7: "addition", 8: "subtract", 9: "darken", 10: "lighten", 11: "hue", 12: "saturation", 13: "color",
         14: "value", 15: "divide", 16: "color dodge", 17: "color burn", 18: "hard light", 19: "soft light",
         20: "grain extract", 21: "grain merge", 22: "color erase", 23: "overlay", 24: "LCH hue", 25: "LCH chroma",
         26: "LCH color", 27: "LCH lightness", 28: "normal", 29: "behind", 30: "multiply", 31: "screen",
         32: "difference", 33: "addition", 34: "subtract", 35: "darken", 36: "lighten", 37: "hue",
         38: "saturation", 39: "color", 40: "value", 41: "divide", 42: "color dodge", 43: "color burn",
         44: "hard light", 45: "soft light", 46: "grain extract", 47: "grain merge", 48: "vivid light",
         49: "pin light", 50: "linear light", 51: "hard mix", 52: "exclusion", 53: "linear burn",
         54: "luma darken", 55: "luma lighten", 56: "luminance", 57: "color erase", 58: "erase", 59: "merge",
         60: "split", 61: "pass through"}
# precision -> (bytes per channel, "int" | "float", linear)
PRECISIONS_V4 = {0: (1, "int", False), 1: (2, "int", False), 2: (4, "int", True), 3: (2, "float", True),
                 4: (4, "float", True)}
PRECISIONS_V5 = {100: (1, "int", True), 150: (1, "int", False), 200: (2, "int", True), 250: (2, "int", False),
                 300: (4, "int", True), 350: (4, "int", False), 400: (2, "float", True), 450: (2, "float", False),
                 500: (4, "float", True), 550: (4, "float", False)}
PRECISIONS_V7 = {100: (1, "int", True), 150: (1, "int", False), 200: (2, "int", True), 250: (2, "int", False),
                 300: (4, "int", True), 350: (4, "int", False), 500: (2, "float", True), 550: (2, "float", False),
                 600: (4, "float", True), 650: (4, "float", False), 700: (8, "float", True), 750: (8, "float", False)}
PROP_END, PROP_COLORMAP, PROP_OPACITY, PROP_MODE, PROP_VISIBLE = 0, 1, 6, 7, 8
PROP_APPLY_MASK, PROP_OFFSETS, PROP_COMPRESSION, PROP_RESOLUTION = 11, 15, 17, 19
PROP_PARASITES, PROP_TEXT_LAYER_FLAGS, PROP_GROUP_ITEM, PROP_ITEM_PATH, PROP_FLOAT_OPACITY = 21, 26, 29, 30, 33
MAX_PROPERTIES = 10_000
MAX_PROPERTY_BYTES = 64 * 1024 * 1024


class _Reader:
    def __init__(self, data: bytes, pointer_size: int):
        self.data = data
        self.pointer_size = pointer_size

    def u32(self, offset: int) -> int:
        if offset < 0 or offset + 4 > len(self.data):
            raise GraphicsError("XCF field past the end of the file")
        return struct.unpack_from(">I", self.data, offset)[0]

    def pointer(self, offset: int) -> int:
        if self.pointer_size == 8:
            if offset + 8 > len(self.data):
                raise GraphicsError("XCF pointer past the end of the file")
            return struct.unpack_from(">Q", self.data, offset)[0]
        return self.u32(offset)

    def string(self, offset: int) -> tuple[str, int]:
        size = self.u32(offset)
        if size > 1024 * 1024 or offset + 4 + size > len(self.data):
            raise GraphicsError("XCF string too long")
        raw = self.data[offset + 4:offset + 4 + size]
        return raw.rstrip(b"\x00").decode("utf-8", errors="replace"), offset + 4 + size

    def properties(self, offset: int) -> tuple[dict[int, bytes], int, list[str]]:
        """{type: payload} of a property list, the offset after it and the parasite names."""
        found: dict[int, bytes] = {}
        parasites: list[str] = []
        for _ in range(MAX_PROPERTIES):
            kind, size = self.u32(offset), self.u32(offset + 4)
            offset += 8
            if kind == PROP_END:
                return found, offset, parasites
            if size > MAX_PROPERTY_BYTES or offset + size > len(self.data):
                raise GraphicsError(f"XCF property {kind} past the end of the file")
            payload = self.data[offset:offset + size]
            if kind == PROP_PARASITES:
                parasites += _parasite_names(payload)
            found[kind] = payload
            offset += size
        raise GraphicsError("too many XCF properties")


def _parasite_names(payload: bytes) -> list[str]:
    names, offset = [], 0
    while offset + 4 <= len(payload) and len(names) < 200:
        size = struct.unpack_from(">I", payload, offset)[0]
        name = payload[offset + 4:offset + 4 + size].rstrip(b"\x00").decode("utf-8", errors="replace")
        offset += 4 + size
        if offset + 8 > len(payload):
            break
        _flags, length = struct.unpack_from(">II", payload, offset)
        offset += 8 + length
        names.append(name)
    return names


def rle_decode(data: bytes, start: int, expected: int, limit: int) -> tuple[bytes, int]:
    """One byte plane of an RLE tile: (expected bytes, the offset after them)."""
    out = bytearray()
    offset = start
    while len(out) < expected:
        if offset >= limit:
            raise GraphicsError("XCF RLE data cut short")
        n = data[offset]
        offset += 1
        if n >= 128:                     # literal bytes
            if n == 128:
                count = (data[offset] << 8) | data[offset + 1]
                offset += 2
            else:
                count = 256 - n
            if offset + count > limit:
                raise GraphicsError("XCF RLE literal past the end")
            out += data[offset:offset + count]
            offset += count
        else:                            # a run of one value
            if n == 127:
                count = (data[offset] << 8) | data[offset + 1]
                offset += 2
            else:
                count = n + 1
            out += bytes([data[offset]]) * count
            offset += 1
        if len(out) > expected:
            raise GraphicsError("XCF RLE run larger than its tile")
    return bytes(out), offset


def _to_rgba8(raw: bytes, width: int, height: int, channels: int, depth: tuple, colormap: list | None):
    """Big-endian channel data of one tile / level -> an RGBA uint8 numpy array (linear values gamma-encoded)."""
    import numpy as np

    size, kind, linear = depth
    count = width * height * channels
    if kind == "int":
        dtype = {1: ">u1", 2: ">u2", 4: ">u4"}[size]
        values = np.frombuffer(raw, dtype=dtype, count=count).astype(np.float64) / float((1 << (8 * size)) - 1)
    else:
        dtype = {2: ">f2", 4: ">f4", 8: ">f8"}[size]
        values = np.nan_to_num(np.frombuffer(raw, dtype=dtype, count=count).astype(np.float64))
    values = np.clip(values, 0.0, 1.0).reshape(height, width, channels)
    if colormap is not None:
        indices = np.clip(np.round(values[..., 0] * ((1 << (8 * size)) - 1)).astype(np.int64), 0, len(colormap) - 1)
        palette = np.array(colormap, dtype=np.uint8)
        rgb = palette[indices]
        alpha = (values[..., 1] * 255 + 0.5).astype(np.uint8) if channels == 2 else np.full((height, width), 255, np.uint8)
        return np.dstack([rgb, alpha])
    colour_channels = 3 if channels >= 3 else 1
    colour = values[..., :colour_channels]
    if linear:
        colour = np.where(colour <= 0.0031308, colour * 12.92, 1.055 * np.power(colour, 1 / 2.4) - 0.055)
    colour = (np.clip(colour, 0, 1) * 255 + 0.5).astype(np.uint8)
    if colour_channels == 1:
        colour = np.repeat(colour, 3, axis=2)
    if channels in (2, 4):
        alpha = (values[..., channels - 1] * 255 + 0.5).astype(np.uint8)
    else:
        alpha = np.full((height, width), 255, np.uint8)
    return np.dstack([colour, alpha])


class XcfFile:
    def __init__(self, data: bytes):
        if not data.startswith(b"gimp xcf ") or len(data) < 26:
            raise GraphicsError("not a GIMP XCF file")
        tag = data[9:13]
        self.version = 0 if tag == b"file" else int(tag[1:].decode("ascii")) if tag[:1] == b"v" else -1
        if self.version < 0 or data[13] != 0:
            raise GraphicsError("unknown XCF version")
        self.reader = _Reader(data, 8 if self.version >= 11 else 4)
        self.budget = PixelBudget()                  # layers (and their masks) decoded together
        self.notes: list[str] = []
        r = self.reader
        self.width, self.height, self.base = r.u32(14), r.u32(18), r.u32(22)
        check_pixels(self.width, self.height)
        offset = 26
        precision = 150
        if self.version >= 4:
            precision = r.u32(offset)
            offset += 4
        table = PRECISIONS_V4 if self.version == 4 else PRECISIONS_V5 if self.version in (5, 6) else PRECISIONS_V7
        if self.version < 4:
            self.depth = (1, "int", False)
        elif precision in table:
            self.depth = table[precision]
        else:
            raise GraphicsError(f"unknown XCF precision {precision}")
        self.precision = precision
        properties, offset, self.parasites = r.properties(offset)
        self.compression = properties.get(PROP_COMPRESSION, b"\x00")[0]
        if self.compression not in (0, 1, 2):
            raise GraphicsError(f"XCF compression {COMPRESSIONS.get(self.compression, self.compression)} not supported")
        self.colormap = None
        if PROP_COLORMAP in properties:
            payload = properties[PROP_COLORMAP]
            count = struct.unpack_from(">I", payload, 0)[0]
            self.colormap = [tuple(payload[4 + 3 * i:7 + 3 * i]) for i in range(min(count, (len(payload) - 4) // 3))]
        self.resolution = struct.unpack(">ff", properties[PROP_RESOLUTION][:8]) if PROP_RESOLUTION in properties else None
        self.layer_pointers: list[int] = []
        while True:
            pointer = r.pointer(offset)
            offset += r.pointer_size
            if pointer == 0:
                break
            if pointer >= len(data):
                raise GraphicsError("XCF layer pointer past the end of the file")
            self.layer_pointers.append(pointer)
            if len(self.layer_pointers) > limits().max_layers * 4:
                raise GraphicsError("too many XCF layers")
        self.channel_count = 0
        while r.pointer(offset):
            offset += r.pointer_size
            self.channel_count += 1
            if self.channel_count > 10_000:
                break

    @property
    def data(self) -> bytes:
        return self.reader.data

    def layer(self, pointer: int, load_pixels: bool) -> Layer:
        r = self.reader
        width, height, kind = r.u32(pointer), r.u32(pointer + 4), r.u32(pointer + 8)
        name, offset = r.string(pointer + 12)
        properties, offset, parasites = r.properties(offset)
        hierarchy = r.pointer(offset)
        mask = r.pointer(offset + r.pointer_size)
        layer = Layer(name, "group" if PROP_GROUP_ITEM in properties else "paint", width=width, height=height,
                      source=f"offset {pointer}")
        if "gimp-text-layer" in parasites or PROP_TEXT_LAYER_FLAGS in properties:
            layer.kind = "text"
        if PROP_OFFSETS in properties:
            layer.x, layer.y = struct.unpack(">ii", properties[PROP_OFFSETS][:8])
        if PROP_FLOAT_OPACITY in properties:
            layer.opacity = max(0.0, min(1.0, struct.unpack(">f", properties[PROP_FLOAT_OPACITY][:4])[0]))
        elif PROP_OPACITY in properties:
            layer.opacity = min(1.0, struct.unpack(">I", properties[PROP_OPACITY][:4])[0] / 255)
        if PROP_VISIBLE in properties:
            layer.visible = struct.unpack(">I", properties[PROP_VISIBLE][:4])[0] != 0
        if PROP_MODE in properties:
            mode = struct.unpack(">I", properties[PROP_MODE][:4])[0]
            layer.blend = MODES.get(mode, f"mode {mode}")
            layer.linear = mode >= 23                        # GIMP 2.10+ modes: linear light (gimp_space)
        if PROP_ITEM_PATH in properties:
            path = properties[PROP_ITEM_PATH]
            layer.depth = max(0, len(path) // 4 - 1)
        layer.extra = {"type": LAYER_TYPES.get(kind, str(kind)), "mask": bool(mask),
                       "apply mask": PROP_APPLY_MASK not in properties
                       or struct.unpack(">I", properties[PROP_APPLY_MASK][:4])[0] != 0,
                       "legacy mode": not layer.linear and layer.blend != "normal"}
        if load_pixels and hierarchy:
            channels = LAYER_CHANNELS.get(kind)
            if channels is None:
                raise GraphicsError(f"unknown XCF layer type {kind}")
            try:
                layer.image = self.hierarchy_image(hierarchy, width, height, channels, kind in (4, 5))
                mask_image = self.channel_image(mask) if mask and layer.extra["apply mask"] else None
            except PixelBudgetExceeded as exc:              # the layer stays listed, without its pixels
                self.notes.append(f"layer {name!r}: {exc}")
                layer.image = mask_image = None
            if mask_image is not None and layer.image is not None:
                if mask_image.size == layer.image.size:
                    from PIL import ImageChops

                    alpha = ImageChops.multiply(layer.image.getchannel("A"), mask_image)
                    layer.image.putalpha(alpha)
        return layer

    def channel_image(self, pointer: int):
        r = self.reader
        width, height = r.u32(pointer), r.u32(pointer + 4)
        _name, offset = r.string(pointer + 8)
        _properties, offset, _parasites = r.properties(offset)
        hierarchy = r.pointer(offset)
        image = self.hierarchy_image(hierarchy, width, height, 1, False) if hierarchy else None
        return image.getchannel("R") if image is not None else None

    def hierarchy_image(self, pointer: int, width: int, height: int, channels: int, indexed: bool):
        import numpy as np
        from PIL import Image

        r = self.reader
        h_width, h_height, bpp = r.u32(pointer), r.u32(pointer + 4), r.u32(pointer + 8)
        if (h_width, h_height) != (width, height):
            raise GraphicsError("XCF hierarchy size does not match its layer")
        check_pixels(width, height, "XCF layer")
        self.budget.take(width, height, "XCF layer")
        size = self.depth[0]
        if bpp != channels * size:
            raise GraphicsError(f"XCF layer has {bpp} bytes per pixel, expected {channels * size}")
        level = r.pointer(pointer + 12)
        if r.u32(level) != width or r.u32(level + 4) != height:
            raise GraphicsError("XCF level size does not match its layer")
        offset = level + 8
        tiles_x, tiles_y = (width + TILE - 1) // TILE, (height + TILE - 1) // TILE
        pointers = []
        for _ in range(tiles_x * tiles_y):
            pointers.append(r.pointer(offset))
            offset += r.pointer_size
        canvas = np.zeros((height, width, 4), dtype=np.uint8)
        colormap = self.colormap if indexed else None
        if indexed and not colormap:
            raise GraphicsError("indexed XCF without a colormap")
        data = self.data
        for number, tile_pointer in enumerate(pointers):
            if tile_pointer == 0 or tile_pointer >= len(data):
                raise GraphicsError("XCF tile pointer past the end of the file")
            tx, ty = number % tiles_x, number // tiles_x
            tw, th = min(TILE, width - tx * TILE), min(TILE, height - ty * TILE)
            expected = tw * th * bpp
            following = pointers[number + 1] if number + 1 < len(pointers) else len(data)
            limit = following if following > tile_pointer else len(data)
            raw = self._tile(tile_pointer, limit, expected, tw * th, bpp)
            canvas[ty * TILE:ty * TILE + th, tx * TILE:tx * TILE + tw] = _to_rgba8(raw, tw, th, channels, self.depth,
                                                                                   colormap)
        return Image.fromarray(canvas, "RGBA")

    def _tile(self, pointer: int, limit: int, expected: int, pixels: int, bpp: int) -> bytes:
        data = self.data
        if self.compression == 0:
            if pointer + expected > len(data):
                raise GraphicsError("XCF tile past the end of the file")
            return data[pointer:pointer + expected]
        if self.compression == 2:
            inflater = zlib.decompressobj()                  # a view: no copy of the rest of the file per tile
            raw = inflater.decompress(memoryview(data)[pointer:limit], expected)
            if len(raw) < expected:
                raise GraphicsError("XCF zlib tile cut short")
            return raw
        planes = []
        offset = pointer
        for _ in range(bpp):
            plane, offset = rle_decode(data, offset, pixels, len(data))
            planes.append(plane)
        import numpy as np

        return np.stack([np.frombuffer(p, dtype=np.uint8) for p in planes], axis=1).tobytes()


@guarded
def read_xcf(path: Path, load_pixels: bool = True) -> LayeredImage:
    check_size(path)
    xcf = XcfFile(Path(path).read_bytes())
    image = LayeredImage("GIMP XCF", xcf.width, xcf.height)
    image.info = {"version": xcf.version, "base": BASE_TYPES.get(xcf.base, str(xcf.base)),
                  "precision": _precision_text(xcf.depth), "compression": COMPRESSIONS.get(xcf.compression),
                  "channels": xcf.channel_count}
    if xcf.resolution:
        image.info["resolution"] = f"{xcf.resolution[0]:g} x {xcf.resolution[1]:g} ppi"
    for pointer in xcf.layer_pointers[:limits().max_layers]:
        try:
            image.layers.append(xcf.layer(pointer, load_pixels))
        except GraphicsError as exc:
            image.notes.append(f"a layer was not read: {exc}")
    if len(xcf.layer_pointers) > limits().max_layers:
        image.notes.append(f"only the first {limits().max_layers} layers are read")
    image.notes += xcf.notes
    flatten_groups(image.layers)
    return image


def _precision_text(depth: tuple) -> str:
    size, kind, linear = depth
    return f"{size * 8}-bit {'float' if kind == 'float' else 'integer'}, {'linear' if linear else 'perceptual'}"


# GIMP 2.10+ modes composite in linear light; these blend in perceptual values first (GIMP's layer-mode table,
# checked against GIMP 3.2's own export of every mode)
PERCEPTUAL_BLENDS = frozenset({"screen", "overlay", "difference"})


def gimp_space(layer: Layer) -> LayerSpace:
    """How GIMP draws this layer: legacy modes all in perceptual values (clipped), 2.10+ modes as above."""
    if not layer.linear:
        legacy = LEGACY_SOFT_LIGHT if layer.blend in ("overlay", "soft light") else layer.blend
        return LayerSpace(legacy)
    return LayerSpace(layer.blend, layer.blend not in PERCEPTUAL_BLENDS, True, clamp=False)


def xcf_composite(image: LayeredImage):
    """(RGBA image, note): CarlEgid's composite of the visible top-level layers (group projections used)."""
    top = [layer for layer in image.layers if layer.depth == 0]
    groups_with_pixels = all(layer.image is not None for layer in top if layer.kind == "group")
    chosen = top if groups_with_pixels else [layer for layer in image.layers if layer.kind != "group"]
    if not any(layer.image is not None for layer in chosen):
        raise GraphicsError("no layer pixels could be decoded")
    result, notes = composite(image, chosen, spaces=gimp_space)
    note = "composited by CarlEgid from the visible layers (GIMP's own rendering: convert_graphic with GIMP)"
    return result, note + (f"; {'; '.join(notes)}" if notes else "")


# --------------------------------------------------------------------------- #
# Export through GIMP
# --------------------------------------------------------------------------- #

GIMP_TIMEOUT_S = 240
GIMP_FORMATS = {"png": ".png", "jpeg": ".jpg", "tiff": ".tif", "webp": ".webp", "psd": ".psd", "ora": ".ora",
                "pdf": ".pdf"}


def find_gimp(settings=None) -> str | None:
    """GIMP's executable (graphics.gimp: auto = PATH / extra folders / the snap; off = never)."""
    from engine.core.platform.program_paths import find_configured, which_any

    choice = str(getattr(settings, "gimp", "auto") or "auto").strip()
    if choice.lower() == "off":
        return None
    if choice.lower() != "auto":
        return find_configured(choice)
    return which_any("gimp-console", "gimp-console-3.0", "gimp-console-2.10", "gimp", "gimp-3.0", "gimp-2.10")


def _script_fu_string(path: Path) -> str:
    text = str(path)
    if any(ch in text for ch in '"\\\n\r'):
        raise GraphicsError("the path cannot be passed to GIMP safely")
    return f'"{text}"'


def gimp_export(source: Path, target: Path, settings=None, flatten: bool = True) -> str:
    """
    The XCF exported by GIMP in batch mode (no user interface, no plug-in data or fonts loaded) to target's format;
    returns GIMP's name and version line. The source is copied into a fresh work folder first; GIMP runs through the
    sandbox of format_programs.run_program (a snap package cannot run inside bubblewrap: it then runs under the
    snap's own confinement, with the resource limits and the timeout, and this is logged).
    """
    import shutil
    import tempfile

    from engine.formats.common.programs import run_program

    program = find_gimp(settings)
    if program is None:
        raise GraphicsError("GIMP is not installed (or graphics.gimp is off)")
    suffix = target.suffix.lower()
    if suffix not in GIMP_FORMATS.values():
        raise GraphicsError(f"GIMP export to {suffix} is not offered")
    snap = _is_snap(program)
    if snap and not getattr(getattr(settings, "graphics", settings), "gimp_allow_snap", False):
        # A snap cannot start inside bubblewrap: running it would mean leaving CarlEgid's sandbox (and its network
        # block). That is the user's explicit choice (graphics.gimp_allow_snap), never the default
        raise GraphicsError("GIMP is a snap package and cannot run inside CarlEgid's sandbox; the built-in "
                            "composite is used (set graphics.gimp_allow_snap: true to allow the snap's own "
                            "confinement instead)")
    if snap and any(part.startswith(".") for part in target.resolve().parent.parts):
        raise GraphicsError("GIMP is a snap package and cannot reach hidden folders (a folder name starting with "
                            "a dot) where the result would go")
    # A snap sees only the user's non-hidden home folders: the work folder goes there (the outputs folder's parent)
    base = target.parent if snap else None
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="carlegid-gimp-", dir=base) as folder:
        work = Path(folder)
        local = work / f"input{Path(source).suffix.lower()}"
        shutil.copyfile(source, local)
        produced = work / f"output{suffix}"
        merge = ("(let* ((layer (car (gimp-image-merge-visible-layers image CLIP-TO-IMAGE)))) layer)" if not flatten
                 else "(gimp-image-flatten image)") if suffix not in (".psd", ".ora", ".pdf") else "#t"
        script = (f"(let* ((image (car (gimp-file-load RUN-NONINTERACTIVE {_script_fu_string(local)})))) "
                  f"{merge} (gimp-file-save RUN-NONINTERACTIVE image {_script_fu_string(produced)}"
                  f"{' -1' if _gimp3(program) else ''}))")
        command = [program, "-i", "--no-data", "--no-fonts", "--quit"]
        if _gimp3(program):
            command += ["--batch-interpreter=plug-in-script-fu-eval"]
        command += ["-b", script]
        if not _gimp3(program):
            command += ["-b", "(gimp-quit 0)"]
        log = run_program(command, work, timeout_s=GIMP_TIMEOUT_S, readable=[local], allow_snap=snap)
        if not produced.is_file():
            raise GraphicsError(f"GIMP did not export the file: {log.strip()[-300:] or 'no output'}")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(produced), target)
    return "GIMP" + (" (snap, under the snap's own confinement)" if snap else "")


def _is_snap(program: str) -> bool:
    import os

    return os.path.realpath(program).endswith("/snap") or str(program).startswith("/snap/")


@functools.lru_cache(maxsize=8)
def _gimp3(program: str) -> bool:
    """GIMP 3 needs --batch-interpreter and gimp-file-save's fourth argument; 2.10 takes (gimp-quit 0)."""
    import re

    name = Path(program).name
    if re.search(r"2\.\d+", name):
        return False
    if _is_snap(program):
        return True
    try:
        import subprocess

        output = subprocess.run([program, "--version"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return True
    match = re.search(r"version (\d+)", output)
    return not match or int(match.group(1)) >= 3
