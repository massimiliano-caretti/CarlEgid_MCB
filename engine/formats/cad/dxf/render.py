"""PNG and SVG previews of a drawing."""

from __future__ import annotations

import re
from pathlib import Path

from engine.formats.cad.render import Plot, padded

from engine.formats.cad.dxf.detect import ACI, MAX_SHAPES
from engine.formats.cad.dxf.shapes import extents
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.cad.dxf.read import Drawing
    from engine.formats.cad.dxf.shapes import Shape


# --------------------------------------------------------------------------- #
# Previews
# --------------------------------------------------------------------------- #

def _colour(shape: Shape, drawing: Drawing, dark_default: str = "#212529") -> str:
    code = shape.colour
    if code in (0, 256):
        layer = drawing.layers.get(shape.layer)
        code = abs(layer.colour) if layer is not None else 7
    return ACI.get(code, "#868e96") if code != 7 else dark_default


def _visible(shape: Shape, drawing: Drawing) -> bool:
    layer = drawing.layers.get(shape.layer)
    return layer is None or not (layer.off or layer.frozen)


def render_png(drawing: Drawing, shapes: list[Shape], target: Path, width: int = 1200) -> Path:
    box = extents(shapes)
    size = box.size
    plot = Plot(padded(box.tuple(), 0.04), width, f"{drawing.path.name}",
                f"{size[0]:.4g} x {size[1]:.4g} ({drawing.units_text().split(':')[0]}). Drawn by CarlEgid from the "
                "file, not a CAD program's rendering.", y_up=True)
    for shape in shapes:
        if not _visible(shape, drawing):
            continue
        colour = _colour(shape, drawing)
        if shape.kind == "path":
            plot.line(shape.points + (shape.points[:1] if shape.closed else []), colour, width=1)
        elif shape.kind == "point":
            plot.dot(shape.points[0][0], shape.points[0][1], 2, colour)
        else:
            pixels = max(9, min(40, int(plot.length(shape.height) * 1.2)))
            x, y = shape.points[0]
            plot.text(x, y + shape.height, shape.text.split("\n")[0], colour=colour, size=pixels)
    return plot.save(target)


XML_FORBIDDEN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def _xml(text: str) -> str:
    text = XML_FORBIDDEN.sub("", text)                  # a DXF text may carry control codes XML 1.0 forbids
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def render_svg(drawing: Drawing, shapes: list[Shape], target: Path) -> Path:
    """An SVG in the drawing's own units (Y flipped so it looks as in the CAD program)."""
    box = extents(shapes)
    xmin, ymin, xmax, ymax = padded(box.tuple(), 0.02)
    width, height = xmax - xmin, ymax - ymin
    stroke = max(width, height) / 1000
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{xmin:.6g} {-ymax:.6g} {width:.6g} {height:.6g}" '
             f'width="{min(2000, 1000):d}" height="{int(1000 * height / width) if width else 1000:d}">',
             f"<title>{_xml(drawing.path.name)}</title>",
             f'<g fill="none" stroke-width="{stroke:.6g}" stroke-linecap="round" stroke-linejoin="round">']
    count = 0
    for shape in shapes:
        if not _visible(shape, drawing):
            continue
        count += 1
        if count > MAX_SHAPES:
            break
        colour = _colour(shape, drawing)
        if shape.kind == "path":
            data = " ".join(f"{x:.6g},{-y:.6g}" for x, y in shape.points)
            tag = "polygon" if shape.closed else "polyline"
            parts.append(f'<{tag} points="{data}" stroke="{colour}"/>')
        elif shape.kind == "point":
            x, y = shape.points[0]
            parts.append(f'<circle cx="{x:.6g}" cy="{-y:.6g}" r="{stroke * 2:.6g}" fill="{colour}"/>')
        else:
            x, y = shape.points[0]
            parts.append(f'<text x="{x:.6g}" y="{-y:.6g}" font-size="{max(shape.height, stroke * 8):.6g}" '
                         f'fill="{colour}" stroke="none" font-family="sans-serif">'
                         f"{_xml(shape.text.splitlines()[0] if shape.text else '')}</text>")
    parts.append("</g></svg>")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(parts), encoding="utf-8")
    return target
