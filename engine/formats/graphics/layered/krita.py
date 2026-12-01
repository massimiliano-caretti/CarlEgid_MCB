"""Krita (.kra) read and written (LZF tiles, maindoc.xml), and read_layered for every layered format."""

from __future__ import annotations

import re
from pathlib import Path
from xml.sax.saxutils import quoteattr

from engine.formats.graphics import GraphicsError, check_pixels, guarded, limits

from engine.formats.graphics.layered.model import (
    BLEND_NAMES, KRA_LINEAR_PROFILE, KRA_LINEAR_SPACE, KRA_MIME, KRA_OPS, Layer, LayeredImage, PixelBudget, TILE,
)
from engine.formats.graphics.layered.compositing import composite, flatten_groups
from engine.formats.graphics.layered.openraster import (
    _int, _open_zip, _png, _png_bytes, _thumbnail, _write_zip, prepare_layers, read_ora,
)


# --------------------------------------------------------------------------- #
# Krita
# --------------------------------------------------------------------------- #

KRA_NODE_KINDS = {"paintlayer": "paint", "grouplayer": "group", "shapelayer": "vector", "adjustmentlayer": "filter",
                  "generatorlayer": "fill", "filelayer": "file", "clonelayer": "clone"}
KRA_PIXEL_FORMATS = {"RGBA": (4, "bgra8"), "RGBA16": (8, "bgra16"), "GRAYA": (2, "graya8"), "GRAYA16": (4, "graya16"),
                     "RGBAF16": (8, "rgbaf16"), "RGBAF32": (16, "rgbaf32")}


def lzf_decompress(data: bytes, expected: int) -> bytes:
    """LZF (liblzf) decompression, bounded by the expected size."""
    out = bytearray()
    index, size = 0, len(data)
    while index < size:
        control = data[index]
        index += 1
        if control < 32:
            count = control + 1
            if index + count > size:
                raise GraphicsError("damaged LZF data (literal past the end)")
            out += data[index:index + count]
            index += count
        else:
            count = control >> 5
            reference = len(out) - ((control & 0x1F) << 8) - 1
            if count == 7:
                count += data[index]
                index += 1
            reference -= data[index]
            index += 1
            count += 2
            if reference < 0:
                raise GraphicsError("damaged LZF data (back reference before the start)")
            if reference + count <= len(out):            # the usual case: the copied bytes are already there
                out += out[reference:reference + count]
            else:                                        # an overlapping copy repeats the bytes it is writing
                for _ in range(count):
                    out.append(out[reference])
                    reference += 1
        if len(out) > expected:
            raise GraphicsError("LZF data larger than its tile")
    return bytes(out)


def _display(values, linear: bool, peak: float):
    """Integer channel values -> 8-bit display values (linear: gamma-encoded to sRGB first)."""
    import numpy as np

    from engine.formats.graphics.layered.compositing import _to_srgb

    scaled = values.astype(np.float64) / peak
    return (np.clip(_to_srgb(scaled) if linear else scaled, 0, 1) * 255 + 0.5).astype(np.uint8)


def _tile_pixels(data: bytes, pixel_size: int, pixel_format: str, planar: bool = True, linear: bool = False):
    """
    A 64 x 64 RGBA numpy tile from Krita's tile bytes: channel-planar once LZF-decompressed (Krita linearises the
    bytes before compressing them), interleaved pixel by pixel in a raw tile (flag 0, copied as it is in memory).
    linear: integer channels in linear light (a linear profile), converted to sRGB display values.
    """
    import numpy as np

    count = TILE * TILE
    values = np.frombuffer(data, dtype=np.uint8)[:count * pixel_size]
    interleaved = values.reshape(pixel_size, count).T.copy() if planar else values
    raw = interleaved.reshape(TILE, TILE, pixel_size)
    if pixel_format == "bgra8":
        rgba = raw[..., [2, 1, 0, 3]]
        return np.dstack([_display(rgba[..., :3], True, 255), rgba[..., 3]]) if linear else rgba
    if pixel_format == "graya8":
        gray = _display(raw[..., 0], True, 255) if linear else raw[..., 0]
        return np.dstack([gray, gray, gray, raw[..., 1]])
    if pixel_format == "bgra16":
        values = raw.view("<u2").reshape(TILE, TILE, 4)[..., [2, 1, 0, 3]]
        if linear:
            return np.dstack([_display(values[..., :3], True, 65535), (values[..., 3] >> 8).astype(np.uint8)])
        return (values >> 8).astype(np.uint8)
    if pixel_format == "graya16":
        values = raw.view("<u2").reshape(TILE, TILE, 2)
        gray = _display(values[..., 0], True, 65535) if linear else (values[..., 0] >> 8).astype(np.uint8)
        return np.dstack([gray, gray, gray, (values[..., 1] >> 8).astype(np.uint8)])
    dtype = "<f2" if pixel_format == "rgbaf16" else "<f4"
    values = raw.view(dtype).reshape(TILE, TILE, 4).astype(np.float32)
    rgb = np.clip(values[..., :3], 0, 1) ** (1 / 2.2)                 # linear floats -> display values
    return (np.dstack([rgb, np.clip(values[..., 3:4], 0, 1)]) * 255 + 0.5).astype(np.uint8)


def linear_profile(name: str) -> bool:
    """A Krita profile name of linear light (sRGB-elle-V2-g10.icc, the g100 built-in, a 'linear' one)."""
    lowered = (name or "").lower()
    return "-g10." in lowered or "g100" in lowered or "linear" in lowered


def decode_kra_tiles(data: bytes, colorspace: str, budget: PixelBudget | None = None, linear: bool = False):
    """(RGBA image, x offset, y offset) of a Krita tile file: the layer's pixels within their bounding box (linear:
    integer channels in linear light, shown gamma-encoded)."""
    import numpy as np
    from PIL import Image

    if colorspace not in KRA_PIXEL_FORMATS:
        raise GraphicsError(f"Krita colour space {colorspace} is not decoded here")
    pixel_size, pixel_format = KRA_PIXEL_FORMATS[colorspace]
    position = 0
    header: dict[str, str] = {}
    while True:
        end = data.index(b"\n", position)
        line = data[position:end].decode("ascii", errors="replace")
        position = end + 1
        key, _, value = line.partition(" ")
        header[key] = value.strip()
        if key == "DATA":
            break
        if len(header) > 16:
            raise GraphicsError("not a Krita tile file")
    if header.get("VERSION") != "2" or int(header.get("TILEWIDTH", 0)) != TILE or int(header.get("TILEHEIGHT", 0)) != TILE:
        raise GraphicsError(f"unsupported Krita tile file (version {header.get('VERSION')})")
    if int(header.get("PIXELSIZE", 0)) != pixel_size:
        raise GraphicsError(f"pixel size {header.get('PIXELSIZE')} does not match the colour space {colorspace}")
    count = int(header["DATA"])
    tiles = []
    expected = TILE * TILE * pixel_size
    for _ in range(count):
        end = data.index(b"\n", position)
        fields = data[position:end].decode("ascii").split(",")
        position = end + 1
        x, y, size = int(fields[0]), int(fields[1]), int(fields[3])
        chunk = data[position:position + size]
        position += size
        if len(chunk) != size or size < 1:
            raise GraphicsError("Krita tile data cut short")
        compressed = chunk[0] == 1
        pixels = lzf_decompress(chunk[1:], expected) if compressed else chunk[1:]
        if len(pixels) < expected:
            raise GraphicsError("Krita tile smaller than 64 x 64 pixels")
        tiles.append((x, y, pixels, compressed))
    if not tiles:
        return None, 0, 0

    left, top = min(t[0] for t in tiles), min(t[1] for t in tiles)
    right, bottom = max(t[0] for t in tiles) + TILE, max(t[1] for t in tiles) + TILE
    check_pixels(right - left, bottom - top, "Krita layer")
    if budget is not None:
        budget.take(right - left, bottom - top, "Krita layer")
    canvas = np.zeros((bottom - top, right - left, 4), dtype=np.uint8)
    for x, y, pixels, compressed in tiles:
        canvas[y - top:y - top + TILE, x - left:x - left + TILE] = _tile_pixels(pixels, pixel_size, pixel_format,
                                                                                planar=compressed, linear=linear)
    picture = Image.fromarray(canvas, "RGBA")
    box = picture.getchannel("A").getbbox()            # tiles are 64-pixel aligned: keep the painted area
    if box is None:
        return None, 0, 0
    return picture.crop(box), left + box[0], top + box[1]


@guarded
def read_kra(path: Path, load_pixels: bool = True) -> LayeredImage:
    with _open_zip(path) as container:
        if "maindoc.xml" not in container:
            raise GraphicsError("not a Krita file (no maindoc.xml)")
        if "mimetype" in container and container.read("mimetype", 256).strip() != KRA_MIME:
            raise GraphicsError("not a Krita file (wrong mimetype)")
        root = container.xml("maindoc.xml")
        _strip_namespaces(root)                  # maindoc.xml has a default namespace: read it namespace-free
        main = root.find("IMAGE")
        if main is None:
            raise GraphicsError("maindoc.xml has no IMAGE")
        image = LayeredImage("Krita", _int(main.get("width")), _int(main.get("height")))
        check_pixels(image.width, image.height)
        image.info = {"name": main.get("name") or "", "colour space": main.get("colorspacename") or "",
                      "profile": main.get("profile") or "", "resolution": main.get("x-res") or "",
                      "syntax": root.get("syntaxVersion") or "", "editor": root.get("editor") or "",
                      "krita version": root.get("kritaVersion") or ""}
        image.info["linear light"] = linear_profile(image.info["profile"])     # Krita composites in that space
        folder = (main.get("name") or "") + "/layers/"
        animated = False
        budget = PixelBudget()

        def walk(container_element, depth: int) -> None:
            nonlocal animated
            for child in container_element.findall("layer"):
                if len(image.layers) >= limits().max_layers:
                    image.notes.append(f"only the first {limits().max_layers} layers are read")
                    return
                node = child.get("nodetype") or ""
                layer = Layer(child.get("name") or "", KRA_NODE_KINDS.get(node, "other"), _int(child.get("x")),
                              _int(child.get("y")), opacity=_int(child.get("opacity"), 255) / 255,
                              visible=child.get("visible", "1") != "0",
                              blend=BLEND_NAMES.get(child.get("compositeop") or "normal", child.get("compositeop") or "normal"),
                              depth=depth, source=folder + (child.get("filename") or ""))
                layer.extra = {"colorspace": child.get("colorspacename") or image.info["colour space"],
                               "locked": child.get("locked") == "1"}
                if child.get("keyframes"):
                    animated = True
                masks = child.find("masks")
                if masks is not None:
                    layer.extra["masks"] = [m.get("nodetype") or "mask" for m in masks.findall("mask")]
                image.layers.append(layer)
                inner = child.find("layers")
                if layer.kind == "group" and inner is not None:
                    walk(inner, depth + 1)
                elif layer.kind == "paint" and load_pixels and layer.source in container:
                    try:
                        picture, dx, dy = decode_kra_tiles(container.read(layer.source), layer.extra["colorspace"],
                                                           budget, linear_profile(image.info["profile"]))
                        if picture is not None:
                            layer.image = picture
                            layer.x, layer.y = layer.x + dx, layer.y + dy
                            layer.width, layer.height = picture.size
                    except (GraphicsError, ValueError, IndexError) as exc:
                        image.notes.append(f"layer {layer.name!r} not decoded: {exc}")

        layers = main.find("layers")
        if layers is not None:
            walk(layers, 0)
        flatten_groups(image.layers)
        image.info["animated"] = animated or main.find("animation") is not None and bool(
            main.find("animation").findall(".//range"))
        if "mergedimage.png" in container:
            try:
                image.merged = _png(container, "mergedimage.png")
            except (GraphicsError, OSError, ValueError) as exc:
                image.notes.append(f"merged image not decoded: {exc}")
        image.info["preview"] = "preview.png" in container
    return image


def encode_kra_tiles(picture, linear: bool = False) -> bytes:
    """
    Krita's tile file of an RGBA image (8-bit, tiles stored raw: flag 0, BGRA interleaved pixel by pixel, which is
    what Krita reads from a raw tile; planar bytes are only for LZF-compressed tiles). linear: 16-bit integer
    channels in linear light (KRA_LINEAR_SPACE), the sRGB values converted.
    """
    import numpy as np

    if linear:
        from engine.formats.graphics.layered.compositing import _to_linear

        values = np.asarray(picture.convert("RGBA"), dtype=np.float64) / 255.0
        values[..., :3] = _to_linear(values[..., :3])
        pixels = np.round(values * 65535).astype("<u2")[..., [2, 1, 0, 3]]
    else:
        pixels = np.asarray(picture.convert("RGBA"), dtype=np.uint8)[..., [2, 1, 0, 3]]
    height, width = pixels.shape[:2]
    chunks = []
    for y in range(0, height, TILE):
        for x in range(0, width, TILE):
            tile = np.zeros((TILE, TILE, 4), dtype=pixels.dtype)
            piece = pixels[y:y + TILE, x:x + TILE]
            tile[:piece.shape[0], :piece.shape[1]] = piece
            if not tile[..., 3].any():
                continue                                      # empty tiles are the default pixel: not stored
            data = tile.tobytes()
            chunks.append(f"{x},{y},LZF,{len(data) + 1}\n".encode("ascii") + b"\x00" + data)
    header = (f"VERSION 2\nTILEWIDTH {TILE}\nTILEHEIGHT {TILE}\nPIXELSIZE {pixels.dtype.itemsize * 4}\n"
              f"DATA {len(chunks)}\n").encode("ascii")
    return header + b"".join(chunks)


def write_kra(target: Path, layers: list[Layer], width: int | None = None, height: int | None = None,
              name: str = "Image", linear: bool = False, merged=None, description: str = "") -> Path:
    """
    A Krita document from layers (top first; flat): 8-bit sRGB paint layers (linear: a 16-bit linear-light document,
    where Krita composites like GIMP's 2.10+ modes), merged image (given, else CarlEgid's composite) and preview;
    description: the document's description (Krita: Image > Properties).
    """
    width, height = prepare_layers(layers, width, height)
    for layer in layers:
        layer.image = layer.image.convert("RGBA")
    if merged is None:
        merged, _notes = composite(LayeredImage("Krita", width, height, layers))
    space, profile = (KRA_LINEAR_SPACE, KRA_LINEAR_PROFILE) if linear else ("RGBA", "sRGB-elle-V2-srgbtrc.icc")
    name = re.sub(r"[^\w .-]+", "_", name).strip() or "Image"
    entries, members = [], []
    for number, layer in enumerate(layers):
        filename = f"layer{number + 1}"
        members.append((f"{name}/layers/{filename}", encode_kra_tiles(layer.image, linear)))
        members.append((f"{name}/layers/{filename}.defaultpixel", b"\x00" * (8 if linear else 4)))
        entries.append(f'   <layer name={quoteattr(layer.name or f"Layer {number + 1}")} filename="{filename}" '
                       f'nodetype="paintlayer" x="{layer.x}" y="{layer.y}" '
                       f'opacity="{round(max(0.0, min(1.0, layer.opacity)) * 255)}" visible="{1 if layer.visible else 0}" '
                       f'locked="0" collapsed="0" intimeline="0" colorlabel="0" channelflags="" '
                       f'compositeop="{KRA_OPS.get(layer.blend, "normal")}" colorspacename="{space}" '
                       f'uuid="{{{_uuid()}}}"/>')
    maindoc = ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE DOC PUBLIC \'-//KDE//DTD krita 2.0//EN\' '
               '\'http://www.calligra.org/DTD/krita-2.0.dtd\'>\n'
               '<DOC xmlns="http://www.calligra.org/DTD/krita" syntaxVersion="2.0" editor="Krita" kritaVersion="5.2.0">\n'
               f' <IMAGE name={quoteattr(name)} mime="application/x-kra" width="{width}" height="{height}" '
               f'colorspacename="{space}" profile="{profile}" x-res="300" y-res="300" '
               f'description={quoteattr(description)}>\n'
               '  <layers>\n' + "\n".join(entries) + '\n  </layers>\n </IMAGE>\n</DOC>\n')
    info = ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE document-info PUBLIC "-//KDE//DTD document-info 1.1//EN" '
            '"http://www.calligra.org/DTD/document-info-1.1.dtd">\n<document-info xmlns="http://www.calligra.org/DTD/'
            'document-info"><about><title>' + quoteattr(name)[1:-1] + '</title><editing-cycles>1</editing-cycles>'
            '</about><author/></document-info>\n')
    members = [("maindoc.xml", maindoc.encode("utf-8")), ("documentinfo.xml", info.encode("utf-8"))] + members + [
        ("mergedimage.png", _png_bytes(merged)), ("preview.png", _png_bytes(_thumbnail(merged)))]
    _write_zip(target, KRA_MIME, members)
    return target


def _uuid() -> str:
    import uuid

    return str(uuid.uuid4())


def _strip_namespaces(root) -> None:
    for element in root.iter():
        if isinstance(element.tag, str) and "}" in element.tag:
            element.tag = element.tag.split("}", 1)[1]


def read_layered(path: Path, load_pixels: bool = True) -> LayeredImage:
    """An .ora / .kra / .xcf file read into the shared model."""
    suffix = Path(path).suffix.lower()
    if suffix == ".ora":
        return read_ora(path, load_pixels)
    if suffix == ".kra":
        return read_kra(path, load_pixels)
    if suffix == ".xcf":
        from engine.formats.graphics.xcf import read_xcf

        return read_xcf(path, load_pixels)
    raise GraphicsError(f"{suffix} is not a layered image format")
