"""The outline check (closed contours for cutting) and the description of a drawing."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path


from engine.formats.cad.dxf.detect import CONTOUR_TYPES, INSUNITS, MAX_FILE_BYTES, UNIT_TO_MM, detect, dwg_version
from engine.formats.cad.dxf.read import read_drawing
from engine.formats.cad.dxf.shapes import extents, shapes_of
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.cad.dxf.read import Drawing
    from engine.formats.cad.dxf.shapes import Shape


# --------------------------------------------------------------------------- #
# Outline check (laser / CNC)
# --------------------------------------------------------------------------- #

@dataclass
class OutlineReport:
    closed: int = 0
    open_chains: int = 0
    loose_ends: list[tuple[float, float]] = field(default_factory=list)
    smallest_gap: float | None = None
    branches: list[tuple[float, float]] = field(default_factory=list)
    duplicates: int = 0
    zero_length: int = 0
    pieces: int = 0
    tolerance: float = 0.0
    layers: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.open_chains == 0 and not self.branches and self.closed > 0

    def text(self, unit: str = "") -> str:
        suffix = f" {unit}" if unit else ""
        if not self.pieces:
            return "Outline check: no cut geometry (lines, arcs, circles, polylines, splines, ellipses) found."
        lines = [f"Outline check (laser/CNC) on {', '.join(self.layers) or 'all layers'}, tolerance "
                 f"{self.tolerance:.6g}{suffix}: {self.closed} closed contours, {self.open_chains} open chains"
                 f"{' - OK, every outline is closed' if self.ok else ''}"]
        if self.loose_ends:
            lines.append("Loose ends (open outline): " + ", ".join(f"({x:.4g}, {y:.4g})" for x, y in self.loose_ends[:12])
                         + (f" ... (+{len(self.loose_ends) - 12})" if len(self.loose_ends) > 12 else ""))
        if self.smallest_gap is not None:
            lines.append(f"Smallest gap between two loose ends: {self.smallest_gap:.4g}{suffix} (close it with a line or "
                         "by joining the ends)")
        if self.branches:
            lines.append("Points where more than two pieces meet (overlaps or T-junctions; a cutter would retrace): "
                         + ", ".join(f"({x:.4g}, {y:.4g})" for x, y in self.branches[:10]))
        if self.duplicates:
            lines.append(f"{self.duplicates} duplicated pieces (cut twice: delete the copies)")
        if self.zero_length:
            lines.append(f"{self.zero_length} zero-length pieces")
        return "\n".join(lines)


def outline_check(shapes: list[Shape], layers: list[str] | None = None, tolerance: float | None = None) -> OutlineReport:
    chosen = [s for s in shapes if s.kind == "path" and s.source in CONTOUR_TYPES and (not layers or s.layer in layers)]
    box = extents(chosen)
    diagonal = math.hypot(*box.size) if not box.empty else 1.0
    tol = tolerance if tolerance and tolerance > 0 else max(1e-9, diagonal * 1e-6)
    # never finer than the coordinates' own precision: a 1e-4 line at x = 1e300 made the grid cells infinite and
    # int() overflowed (review 2026-10-29)
    if not box.empty:
        tol = max(tol, max(abs(box.xmin), abs(box.xmax), abs(box.ymin), abs(box.ymax)) * 1e-12)
    report = OutlineReport(pieces=len(chosen), tolerance=tol,
                           layers=sorted(layers) if layers else sorted({s.layer for s in chosen}))
    cells: dict[tuple[int, int], list[int]] = {}
    nodes: list[tuple[float, float]] = []

    def node_of(point) -> int:
        cx, cy = int(math.floor(point[0] / tol)), int(math.floor(point[1] / tol))
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                for index in cells.get((gx, gy), ()):
                    if math.hypot(nodes[index][0] - point[0], nodes[index][1] - point[1]) <= tol:
                        return index
        nodes.append(tuple(point))
        cells.setdefault((cx, cy), []).append(len(nodes) - 1)
        return len(nodes) - 1

    parent: dict[int, int] = {}

    def find(a: int) -> int:
        parent.setdefault(a, a)
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    degree: dict[int, int] = {}
    seen_pieces: set = set()
    for shape in chosen:
        points = shape.points
        length = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:]))
        if length <= tol:
            report.zero_length += 1
            continue
        if shape.closed or math.hypot(points[0][0] - points[-1][0], points[0][1] - points[-1][1]) <= tol:
            report.closed += 1
            signature = ("closed", round(length / tol), _rounded(min(points), tol))
            if signature in seen_pieces:
                report.duplicates += 1
            seen_pieces.add(signature)
            continue
        a, b = node_of(points[0]), node_of(points[-1])
        middle = points[len(points) // 2]
        signature = (frozenset((a, b)), _rounded(middle, tol * 10), round(length / (tol * 10)))
        if signature in seen_pieces:
            report.duplicates += 1
            continue
        seen_pieces.add(signature)
        degree[a] = degree.get(a, 0) + 1
        degree[b] = degree.get(b, 0) + 1
        parent[find(a)] = find(b)
    components: dict[int, list[int]] = {}
    for index in degree:
        components.setdefault(find(index), []).append(index)
    for members in components.values():
        ends = [m for m in members if degree[m] == 1]
        if ends or any(degree[m] % 2 for m in members):
            report.open_chains += 1
            report.loose_ends.extend(nodes[m] for m in ends)
        else:
            report.closed += 1
        report.branches.extend(nodes[m] for m in members if degree[m] > 2)
    ends = report.loose_ends
    if len(ends) >= 2 and len(ends) <= 2000:
        report.smallest_gap = min(math.hypot(a[0] - b[0], a[1] - b[1]) for i, a in enumerate(ends) for b in ends[i + 1:])
    return report


def _rounded(point, step: float) -> tuple[int, int]:
    return round(point[0] / step), round(point[1] / step)


# --------------------------------------------------------------------------- #
# Description
# --------------------------------------------------------------------------- #

def describe_drawing(drawing: Drawing, max_items: int = 60) -> tuple[str, list[Shape]]:
    shapes = shapes_of(drawing)
    box = extents(shapes)
    model = drawing.model_entities()
    paper = drawing.paper_entities()
    lines = [f"DXF drawing {drawing.path.name} ({drawing.version})", f"Units: {drawing.units_text()}"]
    if box.empty:
        lines.append("Extents: nothing drawn in model space")
    else:
        width, height = box.size
        factor = UNIT_TO_MM.get(drawing.units or -1)
        in_mm = f" = {width * factor:.2f} x {height * factor:.2f} mm" if factor and factor != 1.0 else ""
        lines.append(f"Extents (computed from the geometry): {width:.4g} x {height:.4g}{in_mm}, from ({box.xmin:.4g}, "
                     f"{box.ymin:.4g}) to ({box.xmax:.4g}, {box.ymax:.4g})")
    stored_min, stored_max = drawing.header.get("$EXTMIN"), drawing.header.get("$EXTMAX")
    if stored_min and stored_max:
        values = dict(stored_min), dict(stored_max)
        try:
            lines.append(f"Extents stored in the header: ({float(values[0].get(10, 0)):.4g}, "
                         f"{float(values[0].get(20, 0)):.4g}) to ({float(values[1].get(10, 0)):.4g}, "
                         f"{float(values[1].get(20, 0)):.4g}) (may be stale)")
        except ValueError:
            pass
    counts: dict[str, int] = {}
    for entity in model:
        counts[entity.type] = counts.get(entity.type, 0) + 1
    lines.append(f"{len(model)} entities in model space"
                 + (f", {len(paper)} in paper space (layouts)" if paper else "") + ": "
                 + ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])))
    per_layer: dict[str, int] = {}
    for entity in model:
        per_layer[entity.layer] = per_layer.get(entity.layer, 0) + 1
    names = sorted(set(drawing.layers) | set(per_layer))
    lines.append(f"Layers ({len(names)}):")
    for name in names[:max_items]:
        layer = drawing.layers.get(name)
        flags = []
        if layer is not None:
            flags += [flag for flag, on in (("off", layer.off), ("frozen", layer.frozen), ("locked", layer.locked)) if on]
        colour = f"colour {abs(layer.colour)}" if layer is not None else "not in the layer table"
        lines.append(f"- {name}: {per_layer.get(name, 0)} entities, {colour}"
                     + (f", {', '.join(flags)}" if flags else ""))
    user_blocks = {name: block for name, block in drawing.blocks.items() if not name.startswith("*")}
    if user_blocks:
        uses: dict[str, int] = {}
        for entity in drawing.entities:
            if entity.type == "INSERT":
                uses[entity.get(2)] = uses.get(entity.get(2), 0) + 1
        lines.append(f"Blocks ({len(user_blocks)}): " + "; ".join(
            f"{name} ({len(block.entities)} entities, {uses.get(name, 0)} references)"
            for name, block in list(user_blocks.items())[:max_items]))
    texts = [s.text.replace("\n", " ") for s in shapes if s.kind == "text"]
    if texts:
        lines.append(f"Texts ({len(texts)}): " + " | ".join(t[:80] for t in texts[:30]))
    not_drawn = sorted({e.type for e in model} - {"LINE", "ARC", "CIRCLE", "LWPOLYLINE", "POLYLINE", "SPLINE", "ELLIPSE",
                                                  "SOLID", "TRACE", "3DFACE", "TEXT", "MTEXT", "POINT", "INSERT",
                                                  "DIMENSION", "ATTDEF"})
    if not_drawn:
        lines.append("Counted but not drawn: " + ", ".join(not_drawn)
                     + (" (3D solids / regions are ACIS data: not read)" if {"3DSOLID", "REGION", "BODY"} & set(not_drawn)
                        else ""))
    unit = INSUNITS.get(drawing.units or 0, "") if drawing.units else ""
    lines.append(outline_check(shapes).text("mm" if unit == "millimetres" else unit))
    if drawing.problems:
        lines.append("Problems: " + "; ".join(dict.fromkeys(drawing.problems)))
    return "\n".join(lines), shapes


def short_description(path: Path, max_bytes: int = MAX_FILE_BYTES) -> str:
    if detect(path) == "dwg":
        return f"DWG drawing ({dwg_version(path)}): not supported yet, export it as DXF"
    drawing = read_drawing(path, max_bytes)
    shapes = shapes_of(drawing)
    box = extents(shapes)
    size = "" if box.empty else f", {box.size[0]:.4g} x {box.size[1]:.4g}"
    units = INSUNITS.get(drawing.units, "") if drawing.units else ""
    return (f"DXF drawing ({drawing.version}): {len(drawing.model_entities())} entities, {len(drawing.layers)} layers"
            f"{size}{' ' + units if units and size else ''}")
