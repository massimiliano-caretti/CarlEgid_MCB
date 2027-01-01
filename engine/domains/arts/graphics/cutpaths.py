"""
Cut paths for vinyl plotters, die-cut stickers and laser / knife cutters.

- svg_polylines(): every shape of an SVG (path, rect, circle, ellipse, line, polyline, polygon; group transforms
  applied; defs / clip paths / masks / symbols / markers / patterns skipped; <use> not followed, said in the notes)
  flattened to polylines in millimetres: by the SVG's own physical size (width / height with units, CSS 96 px per
  inch otherwise), or scaled so the drawing is `width_mm` wide.
- outline(): the contour of a picture's opaque area (alpha, or the pixels unlike the corner colour) by marching
  squares, grown by `offset_mm` (the white border of a die-cut sticker; the growth is an octagonal approximation of
  a round offset, at most 8% short on the diagonals), simplified by Douglas-Peucker within `tolerance_mm`.
- writers: SVG in millimetres (stroke only, hairline), DXF R12 (POLYLINE entities, millimetres, layer CUT) and HPGL
  (.plt, 40 plotter units per millimetre, pen up / pen down), the formats vinyl cutters and their software read.
"""

from __future__ import annotations

import math

from engine.domains.arts.graphics import DesignError

SKIPPED = {"defs", "clipPath", "mask", "symbol", "marker", "pattern", "metadata", "title", "desc", "style", "script",
           "text", "foreignObject", "linearGradient", "radialGradient", "filter"}
HPGL_UNITS_PER_MM = 40
MAX_POINTS = 2_000_000
MAX_MASK_SIDE = 1600


# --------------------------------------------------------------------------- #
# SVG geometry
# --------------------------------------------------------------------------- #

def _shape_paths(element, kind: str) -> list:
    from engine.formats.graphics import raster
    from engine.formats.graphics.svg import _number, _points

    if kind == "path":
        return raster.parse_path(element.get("d") or "")
    if kind == "rect":
        return raster.rect_path(_number(element, "x"), _number(element, "y"), _number(element, "width"),
                                _number(element, "height"), _number(element, "rx"),
                                _number(element, "ry", default=_number(element, "rx")))
    if kind == "circle":
        r = _number(element, "r")
        return raster.ellipse_path(_number(element, "cx"), _number(element, "cy"), r, r) if r > 0 else []
    if kind == "ellipse":
        rx, ry = _number(element, "rx"), _number(element, "ry")
        return raster.ellipse_path(_number(element, "cx"), _number(element, "cy"), rx, ry) if rx > 0 and ry > 0 else []
    if kind == "line":
        return [raster.SubPath([(_number(element, "x1"), _number(element, "y1")),
                                (_number(element, "x2"), _number(element, "y2"))], False)]
    if kind in ("polyline", "polygon"):
        points = _points(element.get("points"))
        return [raster.SubPath(points, kind == "polygon")] if len(points) >= 2 else []
    return []


def svg_polylines(data: bytes | str, width_mm: float | None = None) -> tuple[list[tuple[list, bool]], dict]:
    """([(points in mm, closed)], info) of every shape of the SVG."""
    from engine.formats.graphics import raster
    from engine.formats.graphics.svg import length, local, parse_svg, parse_transform, view_box

    root = parse_svg(data)
    found: list[tuple[list, bool]] = []
    notes: list[str] = []
    total = 0

    def walk(element, matrix):
        nonlocal total
        kind = local(element.tag)
        if kind in SKIPPED:
            return
        if kind == "use":
            notes.append("<use> references are not followed: ungroup / unlink clones first")
            return
        matrix = raster.multiply(matrix, parse_transform(element.get("transform")))
        for sub in _shape_paths(element, kind):
            points = [raster.apply(matrix, x, y) for x, y in sub.points]
            total += len(points)
            if total > MAX_POINTS:
                raise DesignError("too many points (more than 2 million): simplify the drawing")
            if len(points) >= 2:
                found.append((points, sub.closed))
        for child in element:
            walk(child, matrix)

    box = view_box(root)
    origin = raster.translate(-box[0], -box[1]) if box else raster.IDENTITY
    walk(root, origin)
    if not found:
        raise DesignError("no drawable shapes in the SVG (text must be converted to paths first)")
    xs = [x for points, _closed in found for x, _y in points]
    ys = [y for points, _closed in found for _x, y in points]
    bbox = (min(xs), min(ys), max(xs), max(ys))
    if width_mm:
        span = bbox[2] - bbox[0]
        if span <= 0:
            raise DesignError("the drawing has no width")
        factor = float(width_mm) / span
        shift = (bbox[0], bbox[1])
        source = f"scaled to {float(width_mm):g} mm wide"
    else:
        width_px = length(root.get("width")) if root.get("width") else None
        user_width = box[2] if box else None
        px_per_unit = (width_px / user_width) if (width_px and user_width) else 1.0
        factor = px_per_unit * 25.4 / 96
        shift = (0.0, 0.0)
        source = "the SVG's own size (96 px per inch)"
    scaled = [([((x - shift[0]) * factor, (y - shift[1]) * factor) for x, y in points], closed)
              for points, closed in found]
    xs = [x for points, _ in scaled for x, _y in points]
    ys = [y for points, _ in scaled for _x, y in points]
    info = {"paths": len(scaled), "points": sum(len(p) for p, _ in scaled), "size_source": source,
            "bbox_mm": [round(min(xs), 3), round(min(ys), 3), round(max(xs), 3), round(max(ys), 3)],
            "size_mm": [round(max(xs) - min(xs), 3), round(max(ys) - min(ys), 3)],
            "cut_length_mm": round(cut_length(scaled), 1), "notes": sorted(set(notes))}
    return scaled, info


def cut_length(polylines) -> float:
    total = 0.0
    for points, closed in polylines:
        chain = points + ([points[0]] if closed else [])
        total += sum(math.dist(a, b) for a, b in zip(chain, chain[1:]))
    return total


# --------------------------------------------------------------------------- #
# Outline of a picture
# --------------------------------------------------------------------------- #

def mask_of(image, threshold: int = 128, tolerance: int = 24):
    """Boolean numpy mask of the design: alpha above threshold, or (opaque picture) unlike the corners' colour."""
    import numpy as np

    from engine.domains.arts.graphics.layout import content_box

    rgba = np.asarray(image.convert("RGBA"))
    if rgba[..., 3].min() < 250:
        return rgba[..., 3] >= threshold
    if content_box(image, tolerance) is None:
        raise DesignError("the picture is one flat colour: nothing to outline")
    rgb = rgba[..., :3].astype(int)
    corners = np.array([rgb[0, 0], rgb[0, -1], rgb[-1, 0], rgb[-1, -1]])
    reference = np.median(corners, axis=0)
    return np.abs(rgb - reference).max(axis=-1) > tolerance


def dilate(mask, radius: int):
    """Grown by `radius` pixels, alternating 3x3 square and cross steps (an octagon)."""
    import numpy as np

    grown = mask.copy()
    for step in range(max(0, int(radius))):
        padded = np.pad(grown, 1)
        out = grown.copy()
        shifts = ((0, 1), (1, 0), (1, 2), (2, 1)) if step % 2 else \
            ((0, 0), (0, 1), (0, 2), (1, 0), (1, 2), (2, 0), (2, 1), (2, 2))
        for dy, dx in shifts:
            out |= padded[dy:dy + grown.shape[0], dx:dx + grown.shape[1]]
        grown = out
    return grown


# marching squares: corner bits tl=8 tr=4 br=2 bl=1 -> edges (t, r, b, l) joined; saddles keep the corners apart
_EDGES = {1: (("l", "b"),), 2: (("b", "r"),), 3: (("l", "r"),), 4: (("t", "r"),), 5: (("t", "r"), ("l", "b")),
          6: (("t", "b"),), 7: (("l", "t"),), 8: (("l", "t"),), 9: (("t", "b"),), 10: (("l", "t"), ("b", "r")),
          11: (("t", "r"),), 12: (("l", "r"),), 13: (("b", "r"),), 14: (("l", "b"),)}


def contours(mask) -> list[list[tuple[float, float]]]:
    """Closed contours of a boolean mask (pixel units, half-pixel precision), outer and inner."""
    import numpy as np

    padded = np.pad(mask.astype(np.uint8), 1)
    index = (padded[:-1, :-1] * 8 + padded[:-1, 1:] * 4 + padded[1:, 1:] * 2 + padded[1:, :-1])
    neighbours: dict[tuple[int, int], list[tuple[int, int]]] = {}
    rows, cols = np.nonzero((index > 0) & (index < 15))
    for i, j, case in zip(rows.tolist(), cols.tolist(), index[rows, cols].tolist()):
        point = {"t": (2 * j + 1, 2 * i), "r": (2 * j + 2, 2 * i + 1), "b": (2 * j + 1, 2 * i + 2),
                 "l": (2 * j, 2 * i + 1)}
        for a, b in _EDGES[case]:
            neighbours.setdefault(point[a], []).append(point[b])
            neighbours.setdefault(point[b], []).append(point[a])
    loops, seen = [], set()
    for start in neighbours:
        if start in seen:
            continue
        loop, previous, current = [start], None, start
        seen.add(start)
        while True:
            options = [p for p in neighbours[current] if p != previous]
            following = options[0] if options else None
            if following is None or following == start:
                break
            if following in seen:
                break
            seen.add(following)
            loop.append(following)
            previous, current = current, following
        if len(loop) >= 3:
            # padded and doubled coordinates -> pixel coordinates of the original picture
            loops.append([(x / 2 - 0.5, y / 2 - 0.5) for x, y in loop])
    return loops


def simplify(points: list, tolerance: float, closed: bool = True) -> list:
    """Douglas-Peucker (iterative); a closed loop is split at its farthest point first."""
    if len(points) < 4 or tolerance <= 0:
        return list(points)
    if closed:
        far = max(range(len(points)), key=lambda k: math.dist(points[0], points[k]))
        first = simplify(points[:far + 1], tolerance, False)
        second = simplify(points[far:] + [points[0]], tolerance, False)
        return first[:-1] + second[:-1]
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        start, end = stack.pop()
        (x1, y1), (x2, y2) = points[start], points[end]
        length = math.hypot(x2 - x1, y2 - y1)
        best, best_index = 0.0, -1
        for k in range(start + 1, end):
            x0, y0 = points[k]
            distance = (abs((y2 - y1) * x0 - (x2 - x1) * y0 + x2 * y1 - y2 * x1) / length if length
                        else math.dist(points[k], points[start]))
            if distance > best:
                best, best_index = distance, k
        if best > tolerance and best_index > 0:
            keep[best_index] = True
            stack += [(start, best_index), (best_index, end)]
    return [p for p, kept in zip(points, keep) if kept]


def outline(image, width_mm: float, offset_mm: float = 0.0, tolerance_mm: float = 0.1,
            outer_only: bool = True) -> tuple[list[tuple[list, bool]], dict]:
    """([(points in mm, True)], info) of the picture's contour at a printed width of `width_mm`."""
    import numpy as np
    from PIL import Image

    if width_mm <= 0 or offset_mm < 0:
        raise DesignError("width_mm must be positive, offset_mm 0 or more")
    picture = image
    if max(picture.size) > MAX_MASK_SIDE:
        picture = picture.copy()
        picture.thumbnail((MAX_MASK_SIDE, MAX_MASK_SIDE), Image.Resampling.LANCZOS)
    mask = mask_of(picture)
    mm_per_px = width_mm / mask.shape[1]
    radius = int(round(offset_mm / mm_per_px)) if offset_mm else 0
    if radius:
        mask = np.pad(mask, radius)
        mask = dilate(mask, radius)
    loops = contours(mask)
    if not loops:
        raise DesignError("no contour found")
    if outer_only:
        loops = _outer_loops(loops)
    result = []
    for loop in loops:
        points = simplify(loop, tolerance_mm / mm_per_px)
        result.append(([((x - radius) * mm_per_px, (y - radius) * mm_per_px) for x, y in points], True))
    xs = [x for points, _ in result for x, _y in points]
    ys = [y for points, _ in result for _x, y in points]
    info = {"contours": len(result), "points": sum(len(p) for p, _ in result), "offset_mm": offset_mm,
            "mm_per_pixel": round(mm_per_px, 4), "size_mm": [round(max(xs) - min(xs), 2), round(max(ys) - min(ys), 2)],
            "cut_length_mm": round(cut_length(result), 1),
            "note": "outer contours only (holes ignored)" if outer_only else "outer and inner contours"}
    return result, info


def _area(points) -> float:
    return 0.5 * sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]))


def _inside(point, polygon) -> bool:
    x, y = point
    inside = False
    for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _outer_loops(loops: list) -> list:
    """The loops not contained in another loop."""
    ordered = sorted(loops, key=lambda loop: -abs(_area(loop)))
    outer = []
    for loop in ordered:
        if not any(_inside(loop[0], other) for other in outer):
            outer.append(loop)
    return outer


# --------------------------------------------------------------------------- #
# Writers
# --------------------------------------------------------------------------- #

def _extent(polylines) -> tuple[float, float, float, float]:
    xs = [x for points, _ in polylines for x, _y in points]
    ys = [y for points, _ in polylines for _x, y in points]
    return min(xs), min(ys), max(xs), max(ys)


def to_svg(polylines, margin_mm: float = 0.0, stroke: str = "#FF0000") -> str:
    x0, y0, x1, y1 = _extent(polylines)
    width, height = x1 - x0 + 2 * margin_mm, y1 - y0 + 2 * margin_mm
    paths = []
    for points, closed in polylines:
        d = "M" + " L".join(f"{x - x0 + margin_mm:.3f},{y - y0 + margin_mm:.3f}" for x, y in points) + \
            (" Z" if closed else "")
        paths.append(f'  <path d="{d}"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.3f}mm" height="{height:.3f}mm" '
            f'viewBox="0 0 {width:.3f} {height:.3f}">\n'
            f'<g id="cut" fill="none" stroke="{stroke}" stroke-width="0.1">\n' + "\n".join(paths) + "\n</g>\n</svg>\n")


def to_dxf(polylines) -> str:
    """DXF R12, millimetres, Y up (the drawing is flipped from SVG's Y down)."""
    _x0, _y0, _x1, y1 = _extent(polylines)
    lines = ["0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009", "9", "$INSUNITS", "70", "4",
             "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    for points, closed in polylines:
        lines += ["0", "POLYLINE", "8", "CUT", "66", "1", "70", "1" if closed else "0"]
        for x, y in points:
            lines += ["0", "VERTEX", "8", "CUT", "10", f"{x:.4f}", "20", f"{y1 - y:.4f}", "30", "0.0"]
        lines += ["0", "SEQEND", "8", "CUT"]
    lines += ["0", "ENDSEC", "0", "EOF"]
    return "\n".join(lines) + "\n"


def to_hpgl(polylines) -> str:
    """HPGL for cutters: 40 units per mm, origin at the lower left of the drawing, Y up."""
    x0, _y0, _x1, y1 = _extent(polylines)
    commands = ["IN;", "SP1;"]
    for points, closed in polylines:
        chain = points + ([points[0]] if closed else [])
        coordinates = [(round((x - x0) * HPGL_UNITS_PER_MM), round((y1 - y) * HPGL_UNITS_PER_MM)) for x, y in chain]
        commands.append(f"PU{coordinates[0][0]},{coordinates[0][1]};")
        commands.append("PD" + ",".join(f"{x},{y}" for x, y in coordinates[1:]) + ";")
    commands += ["PU;", "SP0;"]
    return "\n".join(commands) + "\n"
