"""CAM geometry: the outlines of a DXF or SVG drawing in millimetres, open pieces chained end to end."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

from engine.domains.engineering.fabrication import FabricationError

from engine.domains.engineering.fabrication.cam.polygons import Point, _open

DXF_UNIT_MM = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0, 8: 25.4e-6, 9: 0.0254, 10: 914.4, 13: 0.001,
               14: 100.0, 21: 304.8006096}    # $INSUNITS: 8 microinches, 9 mils, 14 decimetres, 21 US survey feet
SVG_UNIT_MM = {"mm": 1.0, "cm": 10.0, "in": 25.4, "pt": 25.4 / 72, "pc": 25.4 / 6, "px": 25.4 / 96, "": 25.4 / 96}
MAX_POINTS = 200_000
MAX_POCKET_LOOPS = 2000


@dataclass
class Outline:
    points: list[Point]
    closed: bool
    layer: str = ""
    circle: tuple[Point, float] | None = None    # (centre, diameter) of a full circle


@dataclass
class Geometry:
    outlines: list[Outline] = field(default_factory=list)
    unit_note: str = ""
    source: str = ""


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def _circle_of(points: list[Point]) -> tuple[Point, float] | None:
    points = _open(points) if len(points) > 2 else points          # the repeated closing point would bias the centre
    if len(points) < 8:
        return None
    cx = sum(p[0] for p in points) / len(points)
    cy = sum(p[1] for p in points) / len(points)
    radii = [math.hypot(p[0] - cx, p[1] - cy) for p in points]
    mean = sum(radii) / len(radii)
    if mean > 0 and max(abs(r - mean) for r in radii) <= mean * 0.01:
        return (cx, cy), 2 * mean
    return None


def read_dxf(path: Path, layers: list[str] | None = None, unit_mm: float | None = None) -> Geometry:
    from engine.formats.cad import dxf

    drawing = dxf.read_drawing(path)
    shapes = [s for s in dxf.shapes_of(drawing) if s.kind == "path" and s.source in dxf.CONTOUR_TYPES
              and (not layers or s.layer in layers)]
    if unit_mm is None:
        code = drawing.units
        if code in DXF_UNIT_MM:
            unit_mm, note = DXF_UNIT_MM[code], f"DXF units: {dxf.INSUNITS.get(code)}"
        else:
            unit_mm, note = 1.0, "DXF units not stated: 1 unit = 1 mm ASSUMED (give unit_mm if not)"
    else:
        note = f"1 drawing unit = {unit_mm:g} mm (given)"
    outlines = []
    for shape in shapes:
        points = [(x * unit_mm, y * unit_mm) for x, y in shape.points]
        circle = _circle_of(points) if shape.source == "CIRCLE" else None
        outlines.append(Outline(points, bool(shape.closed), shape.layer, circle))
    return Geometry(_chain(outlines), note, path.name)


def read_svg(path: Path, unit_mm: float | None = None) -> Geometry:
    import re

    from engine.formats.graphics import raster, svg

    root = svg.parse_svg(svg.svg_bytes(path))
    box = svg.view_box(root)
    if unit_mm is None:
        width = str(root.get("width") or "")
        match = re.fullmatch(r"\s*([\d.]+)\s*([a-z%]*)\s*", width)
        if match and box and match.group(2) in SVG_UNIT_MM and float(match.group(1)) > 0:
            unit_mm = float(match.group(1)) * SVG_UNIT_MM[match.group(2)] / box[2]
            note = f"SVG size {width}: 1 user unit = {unit_mm:.6g} mm"
        else:
            unit_mm = SVG_UNIT_MM["px"]
            note = "SVG size not in physical units: 96 px per inch ASSUMED (give unit_mm if not)"
    else:
        note = f"1 SVG unit = {unit_mm:g} mm (given)"
    outlines: list[Outline] = []

    def visit(element, matrix) -> None:
        name = svg.local(element.tag)
        if name in ("defs", "clipPath", "mask", "symbol", "metadata", "title", "desc", "style", "pattern",
                    "marker", "text"):
            return
        matrix = raster.multiply(matrix, svg.parse_transform(element.get("transform")))
        subpaths: list = []
        if name == "rect":
            subpaths = raster.rect_path(float(element.get("x") or 0), float(element.get("y") or 0),
                                        float(svg.length(element.get("width")) or 0),
                                        float(svg.length(element.get("height")) or 0))
        elif name in ("circle", "ellipse"):
            rx = float(svg.length(element.get("r") or element.get("rx")) or 0)
            ry = float(svg.length(element.get("r") or element.get("ry")) or 0)
            if rx > 0 and ry > 0:
                subpaths = raster.ellipse_path(float(element.get("cx") or 0), float(element.get("cy") or 0), rx, ry)
        elif name == "line":
            subpaths = [raster.SubPath([(float(element.get("x1") or 0), float(element.get("y1") or 0)),
                                        (float(element.get("x2") or 0), float(element.get("y2") or 0))])]
        elif name in ("polyline", "polygon"):
            numbers = [float(v) for v in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?",
                                                    element.get("points") or "")]
            points = list(zip(numbers[0::2], numbers[1::2]))
            subpaths = [raster.SubPath(points, name == "polygon")]
        elif name == "path":
            try:
                subpaths = raster.parse_path(element.get("d") or "")
            except (ValueError, IndexError):
                subpaths = []
        for sub in subpaths:
            # SVG y grows downwards: flip so the drawing is not mirrored on the machine
            points = [raster.apply(matrix, x, y) for x, y in sub.points]
            points = [(x * unit_mm, -y * unit_mm) for x, y in points]
            if len(points) >= 2:
                closed = sub.closed or math.dist(points[0], points[-1]) < 1e-6
                circle = _circle_of(points) if name == "circle" else None
                outlines.append(Outline(points, closed, element.get("id") or name, circle))
        for child in element:
            visit(child, matrix)

    visit(root, raster.IDENTITY)
    if sum(len(o.points) for o in outlines) > MAX_POINTS:
        raise FabricationError(f"the drawing has more than {MAX_POINTS:,} points: simplify it")
    return Geometry(_chain(outlines), note, path.name)


def read_geometry(path: Path, layers: list[str] | None = None, unit_mm: float | None = None) -> Geometry:
    suffix = path.suffix.lower()
    if suffix == ".dxf":
        return read_dxf(path, layers, unit_mm)
    if suffix == ".svg":
        return read_svg(path, unit_mm)
    raise FabricationError("CAM reads 2D drawings: DXF or SVG (for STEP / STL 3D machining use FreeCAD CAM)")


def _chain(outlines: list[Outline], tolerance: float = 0.01) -> list[Outline]:
    """Open pieces joined end to end into longer chains (closed when they come back to their start)."""
    closed = [o for o in outlines if o.closed]
    pieces = [list(o.points) for o in outlines if not o.closed]
    layers = [o.layer for o in outlines if not o.closed]
    chains: list[Outline] = []
    while pieces:
        chain, layer = pieces.pop(0), layers.pop(0)
        grown = True
        while grown:
            grown = False
            for index, piece in enumerate(pieces):
                if math.dist(chain[-1], piece[0]) <= tolerance:
                    chain += piece[1:]
                elif math.dist(chain[-1], piece[-1]) <= tolerance:
                    chain += piece[::-1][1:]
                elif math.dist(chain[0], piece[-1]) <= tolerance:
                    chain = piece[:-1] + chain
                elif math.dist(chain[0], piece[0]) <= tolerance:
                    chain = piece[::-1][:-1] + chain
                else:
                    continue
                pieces.pop(index)
                layers.pop(index)
                grown = True
                break
        is_closed = len(chain) > 2 and math.dist(chain[0], chain[-1]) <= tolerance
        chains.append(Outline(chain, is_closed, layer))
    return closed + chains


