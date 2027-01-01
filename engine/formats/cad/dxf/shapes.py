"""The entities as shapes: arcs, bulges, splines, ellipses, block references, text; their extents."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from engine.formats.cad.render import BoundingBox, arc_points

from engine.formats.cad.dxf.detect import MAX_COPIES, MAX_INSERT_DEPTH, MAX_SHAPES
from engine.formats.cad.dxf.read import _finite
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.cad.dxf.read import Drawing, Entity


# --------------------------------------------------------------------------- #
# Geometry
# --------------------------------------------------------------------------- #

@dataclass
class Shape:
    kind: str                          # path | text | point
    points: list[tuple[float, float]]
    closed: bool
    layer: str
    source: str                        # entity type
    text: str = ""
    height: float = 0.0
    colour: int = 256                  # 256 = by layer


class Transform:
    """Block reference placement: scale, rotation, translation (applied after the block base point)."""

    def __init__(self, sx=1.0, sy=1.0, angle=0.0, dx=0.0, dy=0.0, base=(0.0, 0.0), parent: "Transform | None" = None):
        self.sx, self.sy, self.dx, self.dy, self.base, self.parent = sx, sy, dx, dy, base, parent
        self.cos, self.sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))

    def __call__(self, x: float, y: float) -> tuple[float, float]:
        x, y = (x - self.base[0]) * self.sx, (y - self.base[1]) * self.sy
        x, y = x * self.cos - y * self.sin + self.dx, x * self.sin + y * self.cos + self.dy
        return self.parent(x, y) if self.parent else (x, y)

    @property
    def scale(self) -> float:
        own = math.sqrt(abs(self.sx * self.sy))
        return own * (self.parent.scale if self.parent else 1.0)


def _mirror_ocs(entity: Entity, points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """A 2D entity drawn with extrusion (0, 0, -1) is the mirror image in X of its stored coordinates."""
    return [(-x, y) for x, y in points] if entity.float(230, 1.0) < 0 else points


def bulge_points(p1, p2, bulge: float, segments: int = 32) -> list[tuple[float, float]]:
    if abs(bulge) < 1e-12:
        return [p1, p2]
    angle = 4 * math.atan(bulge)
    chord = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
    if chord < 1e-15:
        return [p1, p2]
    radius = chord / (2 * math.sin(abs(angle) / 2))
    mx, my = (p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2
    sagitta_to_centre = math.sqrt(max(radius * radius - (chord / 2) ** 2, 0.0))
    nx, ny = -(p2[1] - p1[1]) / chord, (p2[0] - p1[0]) / chord          # left normal of the chord
    side = 1 if (bulge > 0) == (abs(angle) < math.pi) else -1
    cx, cy = mx + nx * sagitta_to_centre * side, my + ny * sagitta_to_centre * side
    start = math.degrees(math.atan2(p1[1] - cy, p1[0] - cx))
    end = math.degrees(math.atan2(p2[1] - cy, p2[0] - cx))
    points = arc_points(cx, cy, radius, start, end, ccw=bulge > 0, segments=max(8, segments))
    points[0], points[-1] = tuple(p1), tuple(p2)
    return points


def _spline_points(entity: Entity, samples: int = 64) -> tuple[list[tuple[float, float]], bool]:
    degree = max(1, min(10, entity.int(71, 3)))          # NURBS in DXF are degree 1-10; 0 or -1 would mis-index
    knots = [_finite(v) for v in entity.all(40)]
    weights = [_finite(v, 1.0) for v in entity.all(41)]
    xs, ys = entity.all(10), entity.all(20)
    control = [(_finite(x), _finite(y)) for x, y in zip(xs, ys)]
    fit = [(_finite(x), _finite(y)) for x, y in zip(entity.all(11), entity.all(21))]
    closed = bool(entity.int(70) & 1)
    if len(control) < 2 or len(knots) != len(control) + degree + 1:
        return fit or control, closed                       # no usable knot vector: through the fit / control points
    if len(weights) != len(control):
        weights = [1.0] * len(control)
    low, high = knots[degree], knots[len(control)]
    points = []
    for step in range(samples + 1):
        t = low + (high - low) * step / samples
        points.append(_de_boor(t, degree, knots, control, weights))
    return points, closed


def _de_boor(t, degree, knots, control, weights):
    n = len(control)
    span = degree
    while span < n - 1 and t >= knots[span + 1]:
        span += 1
    d = [(control[j][0] * weights[j], control[j][1] * weights[j], weights[j]) for j in range(span - degree, span + 1)]
    for r in range(1, degree + 1):
        for j in range(degree, r - 1, -1):
            i = j + span - degree
            denominator = knots[i + degree - r + 1] - knots[i]
            alpha = 0.0 if denominator == 0 else (t - knots[i]) / denominator
            d[j] = tuple((1 - alpha) * a + alpha * b for a, b in zip(d[j - 1], d[j]))
    x, y, w = d[degree]
    return (x / w, y / w) if w else (x, y)


def _ellipse_points(entity: Entity) -> tuple[list[tuple[float, float]], bool]:
    cx, cy = entity.float(10), entity.float(20)
    mx, my = entity.float(11), entity.float(21)
    ratio = entity.float(40, 1.0)
    start, end = entity.float(41, 0.0), entity.float(42, 2 * math.pi)
    sweep = (end - start) % (2 * math.pi) or 2 * math.pi
    minor = (-my * ratio, mx * ratio)
    if entity.float(230, 1.0) < 0:
        minor = (-minor[0], -minor[1])
    steps = max(8, int(64 * sweep / (2 * math.pi)))
    points = [(cx + mx * math.cos(start + sweep * k / steps) + minor[0] * math.sin(start + sweep * k / steps),
               cy + my * math.cos(start + sweep * k / steps) + minor[1] * math.sin(start + sweep * k / steps))
              for k in range(steps + 1)]
    return points, abs(sweep - 2 * math.pi) < 1e-9


def entity_shapes(entity: Entity, drawing: Drawing, transform: Transform | None = None, depth: int = 0,
                  budget: list[int] | None = None):
    """The shapes of one entity (block references expanded) in drawing coordinates."""
    budget = budget if budget is not None else [MAX_COPIES]
    place = transform or (lambda x, y: (x, y))
    kind = entity.type
    layer = entity.layer
    colour = entity.int(62, 256)

    def path(points, closed=False):
        return Shape("path", [place(x, y) for x, y in points], closed, layer, kind, colour=colour)

    if kind == "LINE":
        yield path([(entity.float(10), entity.float(20)), (entity.float(11), entity.float(21))])
    elif kind in ("CIRCLE", "ARC"):
        cx, cy, radius = entity.float(10), entity.float(20), entity.float(40)
        if radius <= 0:
            return
        if kind == "CIRCLE":
            points = arc_points(cx, cy, radius, 0, 360, segments=360)        # extents within 4e-5 of the radius
        else:
            points = arc_points(cx, cy, radius, entity.float(50), entity.float(51), segments=360)
        yield path(_mirror_ocs(entity, points), kind == "CIRCLE")
    elif kind == "LWPOLYLINE":
        vertices, bulges = [], []
        for code, value in entity.tags:                    # 42 belongs to the vertex just before it
            if code == 10:
                vertices.append([_finite(value), 0.0])
                bulges.append(0.0)
            elif code == 20 and vertices:
                vertices[-1][1] = _finite(value)
            elif code == 42 and bulges:
                bulges[-1] = _finite(value)
        closed = bool(entity.int(70) & 1)
        yield path(_mirror_ocs(entity, _poly_points([tuple(v) for v in vertices], bulges, closed)), closed)
    elif kind == "POLYLINE":
        flags = entity.int(70)
        if flags & (16 | 64):                              # polygon mesh / polyface mesh: their edges as lines
            points = [(v.float(10), v.float(20)) for v in entity.children if not v.int(70) & 128]
            if len(points) >= 2:
                yield path(points)
            return
        vertices = [(v.float(10), v.float(20)) for v in entity.children]
        bulges = [v.float(42) for v in entity.children]
        closed = bool(flags & 1)
        if len(vertices) >= 2:
            yield path(_mirror_ocs(entity, _poly_points(vertices, bulges, closed)), closed)
    elif kind == "SPLINE":
        points, closed = _spline_points(entity)
        if len(points) >= 2:
            yield path(points, closed)
    elif kind == "ELLIPSE":
        points, closed = _ellipse_points(entity)
        yield path(points, closed)
    elif kind in ("SOLID", "TRACE", "3DFACE"):
        corners = [(entity.float(10 + k), entity.float(20 + k)) for k in range(4)]
        if kind != "3DFACE":
            corners = [corners[0], corners[1], corners[3], corners[2]]     # SOLID stores the corners as a Z
        yield path(_mirror_ocs(entity, corners) if kind != "3DFACE" else corners, True)
    elif kind in ("TEXT", "MTEXT", "ATTRIB", "ATTDEF"):
        text = entity.get(1)
        if kind == "MTEXT":
            text = "".join(entity.all(3)) + text
        text = clean_text(text)
        if text and kind != "ATTDEF":
            x, y = place(entity.float(10), entity.float(20))
            scale = transform.scale if transform else 1.0
            yield Shape("text", [(x, y)], False, layer, kind, text=text, height=entity.float(40, 1.0) * scale,
                        colour=colour)
    elif kind == "POINT":
        yield Shape("point", [place(entity.float(10), entity.float(20))], False, layer, kind, colour=colour)
    elif kind in ("INSERT", "DIMENSION"):
        name = entity.get(2)
        block = drawing.blocks.get(name)
        if block is None or depth >= MAX_INSERT_DEPTH:
            if block is None and kind == "INSERT":
                drawing.problems.append(f"block {name} is referenced but not defined")
            return
        if kind == "DIMENSION":
            budget[0] -= max(1, len(block.entities))          # counted like a block reference: blocks of
            if budget[0] < 0:                                 # dimensions of dimensions would multiply
                drawing.problems.append(f"block references expand to too many shapes: drawing stopped "
                                        f"(limit {MAX_COPIES:,})")
                return
            inner = Transform(parent=transform)               # a dimension's block is already in place
            for child in block.entities:
                yield from entity_shapes(child, drawing, inner, depth + 1, budget)
            return
        columns, rows = max(1, entity.int(70, 1)), max(1, entity.int(71, 1))
        for row in range(rows):
            for column in range(columns):
                budget[0] -= max(1, len(block.entities))
                if budget[0] < 0:
                    drawing.problems.append(f"block references expand to too many shapes: drawing stopped "
                                            f"(limit {MAX_COPIES:,})")
                    return
                ix, iy = entity.float(10), entity.float(20)
                angle = entity.float(50)
                ox, oy = column * entity.float(44), row * entity.float(45)
                ox, oy = (ox * math.cos(math.radians(angle)) - oy * math.sin(math.radians(angle)),
                          ox * math.sin(math.radians(angle)) + oy * math.cos(math.radians(angle)))
                sx = entity.float(41, 1.0) * (-1 if entity.float(230, 1.0) < 0 else 1)
                if entity.float(230, 1.0) < 0:            # extrusion (0, 0, -1): x -> -x after the whole OCS
                    ix, ox, angle = -ix, -ox, -angle      # placement, so the rotation turns the other way too
                    # (a mirrored rotated INSERT came out upside down: review 2026-10-29)
                inner = Transform(sx, entity.float(42, 1.0), angle, ix + ox, iy + oy, block.base, transform)
                for child in block.entities:
                    yield from entity_shapes(child, drawing, inner, depth + 1, budget)
        for attribute in entity.children:
            yield from entity_shapes(attribute, drawing, transform, depth + 1, budget)


def _poly_points(vertices, bulges, closed: bool) -> list[tuple[float, float]]:
    if len(vertices) < 2:
        return list(vertices)
    points = [vertices[0]]
    count = len(vertices) if closed else len(vertices) - 1
    for k in range(count):
        a, b = vertices[k], vertices[(k + 1) % len(vertices)]
        points.extend(bulge_points(a, b, bulges[k] if k < len(bulges) else 0.0)[1:])
    return points


MTEXT_CODES = re.compile(r"\\[ACcFfHhQqTtWw][^;]*;|\\[LlOoKk]|\\S([^;]*);|[{}]")


def _unicode_escape(match: re.Match) -> str:
    """\\U+XXXX as its character; a lone surrogate (not a character: it cannot be written as UTF-8) as U+FFFD."""
    code = int(match.group(1), 16)
    return "\ufffd" if 0xD800 <= code <= 0xDFFF else chr(code)


def clean_text(text: str) -> str:
    """Plain text of TEXT / MTEXT: formatting codes removed, \\P paragraphs, %%c / %%d / %%p, \\U+XXXX decoded."""
    text = re.sub(r"\\U\+([0-9A-Fa-f]{4})", _unicode_escape, text)
    text = text.replace("\\P", "\n").replace("\\~", " ")
    text = MTEXT_CODES.sub(lambda m: (m.group(1) or "").replace("^", "/").replace("#", "/"), text)
    for code, char in (("%%c", "Ø"), ("%%C", "Ø"), ("%%d", "°"), ("%%D", "°"), ("%%p", "±"), ("%%P", "±"),
                       ("%%%", "%")):
        text = text.replace(code, char)
    return text.strip()


def shapes_of(drawing: Drawing, paper: bool = False) -> list[Shape]:
    shapes, budget = [], [MAX_COPIES]
    for entity in (drawing.paper_entities() if paper else drawing.model_entities()):
        for shape in entity_shapes(entity, drawing, None, 0, budget):
            shapes.append(shape)
            if len(shapes) >= MAX_SHAPES:
                drawing.problems.append(f"more than {MAX_SHAPES:,} shapes: the rest is not drawn or measured")
                return shapes
    return shapes


def extents(shapes: list[Shape]) -> BoundingBox:
    box = BoundingBox()
    for shape in shapes:
        for x, y in shape.points:
            box.add(x, y)
    return box
