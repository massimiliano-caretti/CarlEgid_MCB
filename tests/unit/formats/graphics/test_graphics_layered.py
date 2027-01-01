"""
I53 layered raster files (engine/formats/graphics/layered.py, xcf.py; convert_graphic, inspect_file):

  - OpenRaster and Krita written and read back (layers, offsets, opacity, blend modes, visibility, merged image,
    thumbnail / preview, mimetype stored first); Krita tiles: raw (interleaved) and LZF-compressed (channel-planar) BGRA;
  - the compositor: normal / multiply / screen over transparency, group visibility and opacity, linear light;
  - GIMP .xcf read by CarlEgid's own reader from files built here byte by byte: version 3 (32-bit pointers) and 11
    (64-bit), uncompressed / RLE / zlib tiles, several tiles, 16-bit linear precision, indexed with a colormap,
    groups (item paths), layer masks, offsets; damaged files refused;
  - with GIMP installed (skipped otherwise): a file GIMP wrote is read and GIMP's own export matches the composite;
  - convert_graphic: .xcf -> layers / ORA / PNG (builtin), images -> KRA, KRA -> ORA, an image -> a one-layer ORA;
    inspect_file / upload description.
"""

from __future__ import annotations

import asyncio
import struct
import tempfile
import zipfile
import zlib
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from engine.formats.graphics import GraphicsError, layered, xcf
from engine.formats.graphics.layered import Layer


def solid(size, colour):
    return Image.new("RGBA", size, colour)


def make_context(services, conversation_id="graphics-layers"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def convert(services, arguments, conversation_id="graphics-layers"):
    from engine.tools.media.graphics import ConvertGraphicTool

    context = make_context(services, conversation_id)
    return asyncio.run(ConvertGraphicTool().run(arguments, context)), context


# --------------------------------------------------------------------------- #
# OpenRaster / Krita
# --------------------------------------------------------------------------- #

def two_layers():
    top = Layer("Red box", x=10, y=20, opacity=0.6, blend="multiply", image=solid((50, 40), (255, 255, 0, 255)))
    bottom = Layer("Background", image=solid((120, 80), (0, 0, 255, 255)))
    return [top, bottom]


@pytest.mark.parametrize("fmt", ["ora", "kra"])
def test_layered_files_round_trip(tmp_path, fmt):
    target = tmp_path / f"art.{fmt}"
    writer = layered.write_ora if fmt == "ora" else layered.write_kra
    writer(target, two_layers(), 120, 80)
    with zipfile.ZipFile(target) as archive:
        first = archive.infolist()[0]
        assert first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED
        assert "mergedimage.png" in archive.namelist()
    image = layered.read_layered(target)
    assert (image.width, image.height) == (120, 80)
    names = [(l.name, l.x, l.y, round(l.opacity, 2), l.blend, l.image.size) for l in image.layers]
    assert names == [("Red box", 10, 20, 0.6, "multiply", (50, 40)), ("Background", 0, 0, 1.0, "normal", (120, 80))]
    merged, note = layered.composite_image(image)
    assert "merged image stored" in note
    assert merged.getpixel((20, 30)) == (0, 0, 102, 255) and merged.getpixel((5, 5)) == (0, 0, 255, 255)
    composed, _notes = layered.composite(image)
    assert composed.getpixel((20, 30)) == merged.getpixel((20, 30))


def lzf_literal_and_run(raw: bytes) -> bytes:
    """A valid LZF stream: the first byte as a literal, the rest as back references of distance 1."""
    out = bytearray([0, raw[0]])
    remaining = len(raw) - 1
    while remaining > 0:
        count = min(remaining, 264)                       # 7 + 255 + 2
        length = count - 2
        if length < 7:
            out += bytes([(length << 5) | 0, 0])
        else:
            out += bytes([(7 << 5) | 0, length - 7, 0])
        remaining -= count
    return bytes(out)


def test_krita_lzf_tiles_and_damage():
    plane = bytes([7]) * (64 * 64 * 4)
    assert layered.lzf_decompress(lzf_literal_and_run(plane), len(plane)) == plane
    header = b"VERSION 2\nTILEWIDTH 64\nTILEHEIGHT 64\nPIXELSIZE 4\nDATA 1\n"
    compressed = lzf_literal_and_run(bytes([200]) * (64 * 64 * 4))
    tile = f"64,0,LZF,{len(compressed) + 1}\n".encode() + b"\x01" + compressed
    picture, x, y = layered.decode_kra_tiles(header + tile, "RGBA")
    assert (x, y) == (64, 0) and picture.size == (64, 64) and picture.getpixel((0, 0)) == (200, 200, 200, 200)
    with pytest.raises(GraphicsError):
        layered.lzf_decompress(b"\x20\x05", 100)          # a back reference before the start
    with pytest.raises(GraphicsError, match="not decoded"):
        layered.decode_kra_tiles(header, "CMYKA")


def test_compositor_groups_and_linear_light():
    group = Layer("Group", "group", visible=False)
    child = Layer("child", depth=1, image=solid((4, 4), (255, 0, 0, 255)))
    base = Layer("base", image=solid((4, 4), (0, 0, 255, 255)))
    image = layered.LayeredImage("test", 4, 4, [group, child, base])
    layered.flatten_groups(image.layers)
    assert child.hidden_by_group
    assert layered.composite(image)[0].getpixel((0, 0)) == (0, 0, 255, 255)
    half = Layer("half", opacity=0.5, image=solid((4, 4), (255, 255, 0, 255)))
    pair = layered.LayeredImage("test", 4, 4, [half, base])
    assert layered.composite(pair)[0].getpixel((0, 0))[:3] == (128, 128, 128)
    assert layered.composite(pair, linear=True)[0].getpixel((0, 0))[:3] == (188, 188, 188)


# --------------------------------------------------------------------------- #
# GIMP XCF, built byte by byte
# --------------------------------------------------------------------------- #

def rle_plane(data: bytes) -> bytes:
    """XCF RLE of one byte plane: runs of equal bytes (short / long), the rest as literals."""
    out = bytearray()
    index = 0
    while index < len(data):
        run = 1
        while index + run < len(data) and data[index + run] == data[index] and run < 65535:
            run += 1
        if run >= 3:
            out += bytes([run - 1]) + data[index:index + 1] if run <= 127 else bytes([127]) + struct.pack(">H", run) + data[index:index + 1]
            index += run
        else:
            count = 1
            while index + count < len(data) and count < 127 and not (
                    index + count + 2 < len(data) and data[index + count] == data[index + count + 1] == data[index + count + 2]):
                count += 1
            out += bytes([256 - count]) + data[index:index + count]
            index += count
    return bytes(out)


class XcfBuilder:
    """A small XCF writer for the tests (the format of GIMP's devel-docs/xcf.txt)."""

    def __init__(self, width, height, version=3, compression=0, precision=None, base=0, colormap=None):
        self.width, self.height, self.version = width, height, version
        self.compression, self.precision, self.base, self.colormap = compression, precision, base, colormap
        self.layers = []
        self.pointer = ">Q" if version >= 11 else ">I"

    def add(self, name, array, kind=1, x=0, y=0, opacity=255, visible=True, mode=None, group=False, path=None,
            mask=None):
        self.layers.append(dict(name=name, array=array, kind=kind, x=x, y=y, opacity=opacity, visible=visible,
                                mode=mode, group=group, path=path, mask=mask))

    def _tile_bytes(self, raw_tile: bytes, bpp: int) -> bytes:
        if self.compression == 0:
            return raw_tile
        if self.compression == 2:
            return zlib.compress(raw_tile)
        planes = [raw_tile[i::bpp] for i in range(bpp)]
        return b"".join(rle_plane(p) for p in planes)

    def build(self) -> bytes:
        ptr = struct.calcsize(self.pointer)
        tag = b"file" if self.version == 0 else f"v{self.version:03d}".encode()
        head = b"gimp xcf " + tag + b"\x00" + struct.pack(">III", self.width, self.height, self.base)
        if self.precision is not None:
            head += struct.pack(">I", self.precision)
        props = struct.pack(">IIB", 17, 1, self.compression)
        if self.colormap:
            payload = struct.pack(">I", len(self.colormap)) + b"".join(bytes(c) for c in self.colormap)
            props += struct.pack(">II", 1, len(payload)) + payload
        props += struct.pack(">II", 0, 0)
        layer_table_at = len(head) + len(props)
        body_at = layer_table_at + ptr * (len(self.layers) + 1) + ptr
        body = bytearray()
        pointers = []

        def at() -> int:
            return body_at + len(body)

        def hierarchy(array) -> int:
            h, w = array.shape[:2]
            bpp = array.shape[2] * array.dtype.itemsize
            raw = array.astype(array.dtype.newbyteorder(">")).tobytes() if array.dtype.itemsize > 1 else array.tobytes()
            tiles_x, tiles_y = (w + 63) // 64, (h + 63) // 64
            tile_data = []
            for ty in range(tiles_y):
                for tx in range(tiles_x):
                    rows = []
                    for row in range(ty * 64, min(h, ty * 64 + 64)):
                        start = (row * w + tx * 64) * bpp
                        rows.append(raw[start:start + min(64, w - tx * 64) * bpp])
                    tile_data.append(self._tile_bytes(b"".join(rows), bpp))
            level_at = at() + 12 + ptr * 2
            tiles_at = level_at + 8 + ptr * (len(tile_data) + 1)
            hierarchy_at = at()
            body.extend(struct.pack(">III", w, h, bpp) + struct.pack(self.pointer, level_at) + struct.pack(self.pointer, 0))
            offsets, cursor = [], tiles_at
            for data in tile_data:
                offsets.append(cursor)
                cursor += len(data)
            body.extend(struct.pack(">II", w, h) + b"".join(struct.pack(self.pointer, o) for o in offsets)
                        + struct.pack(self.pointer, 0))
            for data in tile_data:
                body.extend(data)
            return hierarchy_at

        for layer in self.layers:
            array = layer["array"]
            h, w = array.shape[:2]
            mask_at = 0
            if layer["mask"] is not None:
                mask_hier = hierarchy(layer["mask"][..., None])
                mask_at = at()
                body.extend(struct.pack(">II", w, h) + struct.pack(">I", 5) + b"mask\x00" + struct.pack(">II", 0, 0)
                            + struct.pack(self.pointer, mask_hier))
            hier = hierarchy(array)
            pointers.append(at())
            name = layer["name"].encode() + b"\x00"
            lp = struct.pack(">III", w, h, layer["kind"]) + struct.pack(">I", len(name)) + name
            lp += struct.pack(">III", 6, 4, layer["opacity"]) + struct.pack(">III", 8, 4, 1 if layer["visible"] else 0)
            lp += struct.pack(">IIii", 15, 8, layer["x"], layer["y"])
            if layer["mode"] is not None:
                lp += struct.pack(">III", 7, 4, layer["mode"])
            if layer["group"]:
                lp += struct.pack(">II", 29, 0)
            if layer["path"] is not None:
                lp += struct.pack(">II", 30, 4 * len(layer["path"])) + b"".join(struct.pack(">I", p) for p in layer["path"])
            lp += struct.pack(">II", 0, 0) + struct.pack(self.pointer, hier) + struct.pack(self.pointer, mask_at)
            body.extend(lp)
        table = b"".join(struct.pack(self.pointer, p) for p in pointers) + struct.pack(self.pointer, 0) * 2
        return head + props + table + bytes(body)


def rgba(width, height, colour):
    array = np.zeros((height, width, 4), dtype=np.uint8)
    array[...] = colour
    return array


@pytest.mark.parametrize("version, compression", [(3, 0), (3, 1), (8, 2), (11, 1), (11, 2)])
def test_xcf_reader_tiles_pointers_and_compressions(tmp_path, version, compression):
    builder = XcfBuilder(150, 70, version, compression, precision=150 if version >= 7 else None)
    pattern = rgba(150, 70, (0, 0, 255, 255))
    pattern[:, 100:] = (10, 200, 30, 255)                  # crosses a tile boundary
    pattern[65:, :] = (1, 2, 3, 255)
    builder.add("Top", rgba(30, 20, (255, 255, 0, 255)), x=5, y=6, opacity=153, mode=30)
    builder.add("Hidden", rgba(10, 10, (255, 0, 0, 255)), visible=False)
    builder.add("Base", pattern)
    path = tmp_path / "pic.xcf"
    path.write_bytes(builder.build())
    image = xcf.read_xcf(path)
    assert image.info["version"] == version and image.info["compression"] == {0: "none", 1: "RLE", 2: "zlib"}[compression]
    assert [l.name for l in image.layers] == ["Top", "Hidden", "Base"]
    top = image.layers[0]
    assert (top.x, top.y, round(top.opacity, 2), top.blend, top.linear) == (5, 6, 0.6, "multiply", True)
    base = image.layers[2].image
    assert base.getpixel((99, 10)) == (0, 0, 255, 255) and base.getpixel((120, 10)) == (10, 200, 30, 255)
    assert base.getpixel((149, 69)) == (1, 2, 3, 255)
    composite, note = xcf.xcf_composite(image)
    # multiply of GIMP 2.10+ (mode 30) blends in linear light, like GIMP: (0, 0, 170); the legacy mode 3 does not
    assert composite.getpixel((0, 0)) == (0, 0, 255, 255) and composite.getpixel((10, 10))[:3] == (0, 0, 170)
    assert "composited by CarlEgid" in note
    image.layers[0].linear = False
    assert xcf.xcf_composite(image)[0].getpixel((10, 10))[:3] == (0, 0, 102)


def test_xcf_precision_indexed_groups_and_masks(tmp_path):
    builder = XcfBuilder(8, 8, 12, 2, precision=200)          # 16-bit linear integers
    value = np.zeros((8, 8, 4), dtype=np.uint16)
    value[...] = (65535, 13107, 0, 65535)                    # 0.2 linear -> 124 in sRGB
    builder.add("Linear", value)
    path = tmp_path / "deep.xcf"
    path.write_bytes(builder.build())
    image = xcf.read_xcf(path)
    assert image.info["precision"] == "16-bit integer, linear"
    assert image.layers[0].image.getpixel((0, 0)) == (255, 124, 0, 255)

    indexed = XcfBuilder(4, 4, 3, 1, base=2, colormap=[(10, 20, 30), (200, 100, 50)])
    indices = np.zeros((4, 4, 2), dtype=np.uint8)
    indices[..., 0] = 1
    indices[..., 1] = 255
    indices[0, 0, 0] = 0
    indexed.add("Indexed", indices, kind=5)
    path = tmp_path / "indexed.xcf"
    path.write_bytes(indexed.build())
    picture = xcf.read_xcf(path).layers[0].image
    assert picture.getpixel((0, 0)) == (10, 20, 30, 255) and picture.getpixel((3, 3)) == (200, 100, 50, 255)

    grouped = XcfBuilder(4, 4, 11, 1, precision=150)
    mask = np.zeros((4, 4), dtype=np.uint8)
    mask[:, 2:] = 255
    grouped.add("Group", rgba(4, 4, (255, 0, 0, 255)), group=True, path=[0])
    grouped.add("Child", rgba(4, 4, (255, 0, 0, 255)), path=[0, 0], mask=mask)
    grouped.add("Base", rgba(4, 4, (0, 0, 255, 255)), path=[1])
    path = tmp_path / "group.xcf"
    path.write_bytes(grouped.build())
    image = xcf.read_xcf(path)
    assert [(l.name, l.kind, l.depth) for l in image.layers] == [("Group", "group", 0), ("Child", "paint", 1),
                                                                  ("Base", "paint", 0)]
    child = image.layers[1].image
    assert child.getpixel((0, 0))[3] == 0 and child.getpixel((3, 0))[3] == 255        # the mask applied
    described = __import__("engine.formats.graphics.formats", fromlist=["describe"]).describe(path)
    assert "GIMP XCF file group.xcf: 4x4 pixels, 2 layers, 1 groups" in described and "    - Child" in described


@pytest.mark.parametrize("data, message", [
    (b"not an xcf at all, really not", "not a GIMP XCF"),
    (b"gimp xcf v011\x00" + struct.pack(">III", 10, 10, 0) + struct.pack(">I", 999), "precision"),
])
def test_damaged_xcf_is_refused(tmp_path, data, message):
    path = tmp_path / "bad.xcf"
    path.write_bytes(data)
    with pytest.raises(GraphicsError, match=message):
        xcf.read_xcf(path)


def test_truncated_xcf_is_refused(tmp_path):
    builder = XcfBuilder(70, 70, 11, 1, precision=150)
    builder.add("Base", rgba(70, 70, (0, 0, 255, 255)))
    data = builder.build()
    path = tmp_path / "cut.xcf"
    path.write_bytes(data[:-40])
    image = xcf.read_xcf(path)                          # the layer is reported as not read
    assert not image.layers and any("not read" in note for note in image.notes)


# --------------------------------------------------------------------------- #
# GIMP itself (installed on the user's computer: decision in TODO I53)
# --------------------------------------------------------------------------- #

def _gimp():
    return xcf.find_gimp()


GIMP_SCRIPT = """(let* ((image (car (gimp-image-new 120 80 RGB)))
       (bg (car (gimp-layer-new image "Background" 120 80 RGBA-IMAGE 100 LAYER-MODE-NORMAL)))
       (top (car (gimp-layer-new image "Box" 50 40 RGBA-IMAGE 60 LAYER-MODE-MULTIPLY)))
       (group (car (gimp-group-layer-new image "My group"))))
  (gimp-image-insert-layer image bg 0 0)
  (gimp-context-set-foreground '(0 0 255))
  (gimp-drawable-fill bg FILL-FOREGROUND)
  (gimp-image-insert-layer image group 0 0)
  (gimp-image-insert-layer image top group 0)
  (gimp-context-set-foreground '(255 255 0))
  (gimp-drawable-fill top FILL-FOREGROUND)
  (gimp-layer-set-offsets top 10 20)
  (gimp-file-save RUN-NONINTERACTIVE image "%s" -1))"""


@pytest.mark.skipif(_gimp() is None, reason="GIMP not installed")
def test_gimp_file_read_and_gimp_export_matches_carlegid_composite():
    import subprocess

    # A snap GIMP sees only non-hidden folders of the home: a temporary folder there for this run (removed after)
    with tempfile.TemporaryDirectory(prefix="carlegid-test-gimp-", dir=Path.home()) as folder:
        source = Path(folder) / "made.xcf"
        made = subprocess.run([_gimp(), "-i", "--no-data", "--no-fonts", "--quit",
                               "--batch-interpreter=plug-in-script-fu-eval", "-b", GIMP_SCRIPT % source],
                              capture_output=True, text=True, timeout=240)
        if not source.is_file():
            pytest.skip(f"this GIMP could not run the GIMP 3 test script: {made.stderr[-200:]}")
        image = xcf.read_xcf(source)
        assert [(l.name, l.kind, l.depth) for l in image.layers] == [("My group", "group", 0), ("Box", "paint", 1),
                                                                      ("Background", "paint", 0)]
        target = Path(folder) / "out" / "made.png"
        from types import SimpleNamespace
        allowed = SimpleNamespace(gimp="auto", gimp_allow_snap=True)
        if xcf._is_snap(xcf.find_gimp(allowed)):
            # A snap GIMP cannot run inside CarlEgid's sandbox: refused unless the user allowed it explicitly
            with pytest.raises(xcf.GraphicsError, match="gimp_allow_snap"):
                xcf.gimp_export(source, target)
        assert xcf.gimp_export(source, target, allowed).startswith("GIMP")
        exported = Image.open(target).convert("RGB")
        ours, _note = xcf.xcf_composite(image)
        assert exported.size == (120, 80)
        for point in ((20, 30), (100, 70)):
            assert all(abs(a - b) <= 2 for a, b in zip(exported.getpixel(point), ours.getpixel(point)[:3]))


# --------------------------------------------------------------------------- #
# The tool and the wiring
# --------------------------------------------------------------------------- #

def write_xcf(path: Path) -> Path:
    builder = XcfBuilder(120, 80, 11, 1, precision=150)
    builder.add("Top", rgba(50, 40, (255, 255, 0, 255)), x=10, y=20, opacity=153, mode=30)
    builder.add("Base", rgba(120, 80, (0, 0, 255, 255)))
    path.write_bytes(builder.build())
    return path


def test_convert_graphic_layered_paths(services, tmp_path):
    source = write_xcf(tmp_path / "scene.xcf")
    layers, context = convert(services, {"path": str(source), "format": "layers"})
    assert layers.ok, layers.output
    assert [Path(f).name for f in layers.files] == ["scene_layer01_Top.png", "scene_layer02_Base.png"]
    assert "Top: at (10, 20), multiply, opacity 60%" in layers.output
    ora, _ = convert(services, {"path": str(source), "format": "ora"})
    assert ora.ok and layered.read_ora(Path(ora.files[0])).layers[0].name == "Top"
    png, _ = convert(services, {"path": str(source), "format": "png", "engine": "builtin"})
    assert png.ok and Image.open(png.files[0]).getpixel((20, 30))[:3] == (0, 0, 170)
    first, second = tmp_path / "a.png", tmp_path / "b.png"
    solid((40, 30), (255, 0, 0, 255)).save(first)
    solid((20, 20), (0, 255, 0, 128)).save(second)
    kra, _ = convert(services, {"paths": [str(first), str(second)], "format": "kra", "names": ["Red", "Green"]})
    assert kra.ok, kra.output
    document = layered.read_kra(Path(kra.files[0]))
    assert [l.name for l in document.layers] == ["Red", "Green"] and (document.width, document.height) == (40, 30)
    again, _ = convert(services, {"path": kra.files[0], "format": "ora"})
    assert again.ok and "from Krita" in again.output
    single, _ = convert(services, {"path": str(first), "format": "ora"})
    assert single.ok and len(layered.read_ora(Path(single.files[0])).layers) == 1
    wrong, _ = convert(services, {"path": str(source), "format": "gpl"})
    assert wrong.ok                                     # a palette of the composite's colours


def test_inspect_file_and_upload_describe_layered_files(services, tmp_path):
    from engine.api.routes.files.files import describe_graphic_upload
    from engine.tools.files.inspect import InspectFileTool

    source = write_xcf(tmp_path / "scene.xcf")
    kra = layered.write_kra(tmp_path / "art.kra", two_layers(), 120, 80)
    context = make_context(services)
    for path, needle in ((source, "GIMP XCF file scene.xcf: 120x80 pixels, 2 layers"),
                         (kra, "Krita file art.kra: 120x80 pixels, 2 layers")):
        result = asyncio.run(InspectFileTool().run({"path": str(path)}, context))
        assert result.ok and needle in result.output, result.output
        assert any(Path(f).name.endswith("_preview.png") for f in result.files)
    info = services.files.save_bytes("upload-layers", "art.kra", kra.read_bytes())
    assert asyncio.run(describe_graphic_upload(services, info))["description"] == "Krita 120x80, 2 layers"
