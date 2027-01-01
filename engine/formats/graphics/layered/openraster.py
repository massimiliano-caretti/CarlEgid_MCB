"""OpenRaster (.ora) read and written, with the zip and PNG helpers Krita shares."""

from __future__ import annotations

import io
import struct
import zipfile
from pathlib import Path
from xml.sax.saxutils import quoteattr

from engine.formats.graphics import GraphicsError, check_pixels, check_size, guarded, limits

from engine.formats.graphics.layered.model import BLEND_NAMES, Layer, LayeredImage, ORA_MIME, ORA_OPS, PixelBudget
from engine.formats.graphics.layered.compositing import composite, flatten_groups


# --------------------------------------------------------------------------- #
# Zip helpers
# --------------------------------------------------------------------------- #

def _open_zip(path: Path):
    from engine.formats.common.safety import SafeZip, UnsafeDocument

    check_size(path)
    try:
        return SafeZip(path)
    except (zipfile.BadZipFile, UnsafeDocument) as exc:
        raise GraphicsError(f"not a readable zip container: {exc}") from exc


def _png(container, name: str, budget: PixelBudget | None = None):
    from PIL import Image

    data = container.read(name)
    picture = Image.open(io.BytesIO(data))
    check_pixels(*picture.size, what=name)
    if budget is not None:
        budget.take(*picture.size, what=name)
    picture.load()
    return picture


def _float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------- #
# OpenRaster
# --------------------------------------------------------------------------- #

@guarded
def read_ora(path: Path, load_pixels: bool = True) -> LayeredImage:
    with _open_zip(path) as container:
        if "stack.xml" not in container:
            raise GraphicsError("not an OpenRaster file (no stack.xml)")
        if "mimetype" in container and container.read("mimetype", 256).strip() != ORA_MIME:
            raise GraphicsError("not an OpenRaster file (wrong mimetype)")
        root = container.xml("stack.xml")
        if root.tag != "image":
            raise GraphicsError("stack.xml has no <image> root")
        image = LayeredImage("OpenRaster", _int(root.get("w")), _int(root.get("h")))
        check_pixels(image.width, image.height)
        image.info = {key: root.get(key) for key in ("xres", "yres", "version") if root.get(key)}
        budget = PixelBudget()

        def walk(stack, depth: int, origin: tuple[int, int]) -> None:
            for child in stack:
                if len(image.layers) >= limits().max_layers:
                    image.notes.append(f"only the first {limits().max_layers} layers are read")
                    return
                if child.tag not in ("stack", "layer", "text"):
                    continue
                layer = Layer(child.get("name") or "", "group" if child.tag == "stack" else "paint",
                              origin[0] + _int(child.get("x")), origin[1] + _int(child.get("y")),
                              opacity=max(0.0, min(1.0, _float(child.get("opacity"), 1.0))),
                              visible=(child.get("visibility") or "visible") != "hidden",
                              blend=BLEND_NAMES.get(child.get("composite-op") or "svg:src-over", child.get("composite-op")),
                              depth=depth, source=child.get("src") or "")
                if child.get("selected") == "true":
                    layer.extra["selected"] = True
                image.layers.append(layer)
                if child.tag == "stack":
                    walk(child, depth + 1, (layer.x, layer.y))
                elif layer.source and load_pixels and layer.source in container:
                    try:
                        layer.image = _png(container, layer.source, budget).convert("RGBA")
                        layer.width, layer.height = layer.image.size
                    except (GraphicsError, OSError, ValueError) as exc:
                        image.notes.append(f"layer {layer.name!r} not decoded: {exc}")
                elif layer.source and layer.source in container:
                    layer.width, layer.height = _png_size(container.read(layer.source, 64 * 1024 * 1024))

        top = root.find("stack")
        walk(top if top is not None else root, 0, (0, 0))
        flatten_groups(image.layers)
        if "mergedimage.png" in container:
            try:
                image.merged = _png(container, "mergedimage.png")
            except (GraphicsError, OSError, ValueError) as exc:
                image.notes.append(f"merged image not decoded: {exc}")
        image.info["thumbnail"] = "Thumbnails/thumbnail.png" in container
    return image


def _png_size(data: bytes) -> tuple[int, int]:
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        return struct.unpack(">II", data[16:24])
    return 0, 0


def _write_zip(target: Path, mimetype: bytes, members: list[tuple[str, bytes]]) -> None:
    partial = target.with_name(target.name + ".partial")
    with zipfile.ZipFile(partial, "w") as archive:
        archive.writestr(zipfile.ZipInfo("mimetype"), mimetype, compress_type=zipfile.ZIP_STORED)
        for name, data in members:
            archive.writestr(name, data, compress_type=zipfile.ZIP_STORED if name.endswith(".png")
                             else zipfile.ZIP_DEFLATED)
    partial.replace(target)


def _png_bytes(picture) -> bytes:
    buffer = io.BytesIO()
    picture.save(buffer, "PNG")
    return buffer.getvalue()


def _thumbnail(picture, size: int = 256):
    copy = picture.copy()
    copy.thumbnail((size, size))
    return copy


def prepare_layers(layers: list[Layer], width: int | None, height: int | None) -> tuple[int, int]:
    """Canvas size (given, else the union of the layers) after checking every layer has pixels."""
    if not layers:
        raise GraphicsError("no layers to write")
    if len(layers) > limits().max_layers:
        raise GraphicsError(f"too many layers (at most {limits().max_layers})")
    for layer in layers:
        if layer.kind != "group" and layer.image is None:
            raise GraphicsError(f"layer {layer.name!r} has no image")
    pixel = [layer for layer in layers if layer.image is not None]
    width = width or max(layer.x + layer.image.width for layer in pixel)
    height = height or max(layer.y + layer.image.height for layer in pixel)
    check_pixels(width, height)
    return int(width), int(height)


def write_ora(target: Path, layers: list[Layer], width: int | None = None, height: int | None = None,
              merged=None) -> Path:
    """An OpenRaster file from layers (top first; flat, no groups) with its merged image (given, else CarlEgid's
    composite) and thumbnail."""
    width, height = prepare_layers(layers, width, height)
    for layer in layers:
        layer.image = layer.image.convert("RGBA")
    if merged is None:
        merged, _notes = composite(LayeredImage("OpenRaster", width, height, layers))
    stack = []
    members: list[tuple[str, bytes]] = []
    for number, layer in enumerate(layers):
        source = f"data/layer{number}.png"
        members.append((source, _png_bytes(layer.image)))
        stack.append(f'  <layer name={quoteattr(layer.name or f"Layer {number + 1}")} src="{source}" x="{layer.x}" '
                     f'y="{layer.y}" opacity="{max(0.0, min(1.0, layer.opacity)):.3f}" '
                     f'visibility="{"visible" if layer.visible else "hidden"}" '
                     f'composite-op="{ORA_OPS.get(layer.blend, "svg:src-over")}"/>')
    stack_xml = (f'<?xml version="1.0" encoding="UTF-8"?>\n<image version="0.0.5" w="{width}" h="{height}">\n'
                 f' <stack>\n' + "\n".join(stack) + "\n </stack>\n</image>\n")
    members = [("stack.xml", stack_xml.encode("utf-8"))] + members + [
        ("mergedimage.png", _png_bytes(merged)), ("Thumbnails/thumbnail.png", _png_bytes(_thumbnail(merged)))]
    _write_zip(target, ORA_MIME, members)
    return target
