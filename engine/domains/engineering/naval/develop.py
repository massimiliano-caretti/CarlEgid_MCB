"""
Plate development and nesting for cutting hull panels (plywood, aluminium, steel) on a CNC router, plasma or laser.

develop: a panel bounded by two 3D edge curves (keel and chine, chine and sheer...) is resampled to the same
number of points by arc length (pairing "arc"), or used as given when both edges list matching points (pairing
"given", e.g. at the same stations); the straight lines a_i b_i are the rulings. The strip is triangulated
(a_i, b_i, a_i+1), (b_i, b_i+1, a_i+1) and unfolded triangle by triangle so that every triangle edge keeps its 3D
length. A ruled surface is developable (bends without stretching, as plywood and plate do) when consecutive
rulings lie in one plane: the check is the TWIST of each quad, the angle between the step of edge B and the plane
of the ruling and the step of edge A (0 for cones, cylinders and planes, scale independent). Above about 2 degrees
the panel needs stretching, darts, a different split, or rulings paired differently. The flat outline is the A
edge followed by the B edge reversed, closed.

nest: the developed outlines (or any closed polygons) are placed on sheets by a shelf algorithm on their
minimum-area bounding rectangles (each part rotated to its best angle), with a kerf / spacing gap: valid and
non-overlapping by construction, not optimal (true-shape nesting: Deepnest). Writers give DXF entities (for the
create_dxf machinery) and a true-scale SVG in millimetres.
"""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from engine.domains.engineering.naval import NavalError

MAX_POINTS = 2000


def _resample(curve: np.ndarray, count: int) -> np.ndarray:
    steps = np.linalg.norm(np.diff(curve, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(steps)])
    if s[-1] <= 0:
        raise NavalError("an edge curve has zero length")
    targets = np.linspace(0, s[-1], count)
    return np.column_stack([np.interp(targets, s, curve[:, k]) for k in range(3)])


def _place(p: np.ndarray, q: np.ndarray, dp: float, dq: float, away_from: np.ndarray | None) -> np.ndarray:
    """The point at distance dp from p and dq from q, on the side of pq opposite to away_from (or the left side)."""
    base = q - p
    d = float(np.hypot(*base))
    if d <= 0:
        raise NavalError("two points of the panel coincide")
    a = (dp * dp - dq * dq + d * d) / (2 * d)
    h2 = dp * dp - a * a
    h = math.sqrt(max(h2, 0.0))
    ex = base / d
    ey = np.array([-ex[1], ex[0]])
    candidates = (p + a * ex + h * ey, p + a * ex - h * ey)
    if away_from is None:
        return candidates[0]
    other = away_from - p
    side = float(base[0] * other[1] - base[1] * other[0])
    return candidates[1] if side > 0 else candidates[0]


TWIST_LIMIT_DEG = 2.0


def develop(edge_a: Sequence[Sequence[float]], edge_b: Sequence[Sequence[float]], points: int = 40,
            name: str = "panel", pairing: str = "arc") -> dict:
    a3, b3 = np.asarray(edge_a, dtype=float), np.asarray(edge_b, dtype=float)
    if a3.ndim != 2 or b3.ndim != 2 or a3.shape[1] != 3 or b3.shape[1] != 3 or len(a3) < 2 or len(b3) < 2:
        raise NavalError("each edge is a list of at least 2 points [x, y, z] (metres)")
    if pairing == "given":
        if len(a3) != len(b3) or len(a3) < 3:
            raise NavalError("pairing 'given' needs the same number of points (at least 3) on both edges")
        n = len(a3)
    else:
        n = int(points)
        if not 3 <= n <= MAX_POINTS:
            raise NavalError(f"points between 3 and {MAX_POINTS}")
        a3, b3 = _resample(a3, n), _resample(b3, n)
    a2, b2 = np.zeros((n, 2)), np.zeros((n, 2))
    b2[0] = [0.0, -float(np.linalg.norm(b3[0] - a3[0]))]
    if b2[0][1] == 0:
        raise NavalError("the two edges start at the same point: start the panel where they are apart")

    def dist(u: np.ndarray, v: np.ndarray) -> float:
        return float(np.linalg.norm(u - v))

    for i in range(n - 1):
        previous = b2[i - 1] if i > 0 else None
        a2[i + 1] = _place(a2[i], b2[i], dist(a3[i + 1], a3[i]), dist(a3[i + 1], b3[i]), previous)
        b2[i + 1] = _place(b2[i], a2[i + 1], dist(b3[i + 1], b3[i]), dist(b3[i + 1], a3[i + 1]), a2[i])
    twists = []
    for i in range(n - 1):
        step_a, step_b, ruling = a3[i + 1] - a3[i], b3[i + 1] - b3[i], b3[i] - a3[i]
        normal = np.cross(step_a, ruling)
        size = np.linalg.norm(normal) * np.linalg.norm(step_b)
        if size > 0:
            twists.append(math.degrees(math.asin(min(1.0, abs(float(normal @ step_b)) / size))))
    outline = np.vstack([a2, b2[::-1]])
    area_flat = abs(_shoelace(outline))
    area_3d = 0.0
    for i in range(n - 1):
        area_3d += 0.5 * np.linalg.norm(np.cross(b3[i] - a3[i], a3[i + 1] - a3[i]))
        area_3d += 0.5 * np.linalg.norm(np.cross(b3[i + 1] - b3[i], a3[i + 1] - b3[i]))
    worst = max(twists) if twists else 0.0
    out = {"name": name, "points_per_edge": n, "pairing": pairing, "outline_m": outline.tolist(),
           "flat_area_m2": area_flat, "surface_area_3d_m2": float(area_3d),
           "edge_lengths_m": {"a": float(np.sum(np.linalg.norm(np.diff(a3, axis=0), axis=1))),
                              "b": float(np.sum(np.linalg.norm(np.diff(b3, axis=0), axis=1)))},
           "max_twist_deg": worst,
           "check": {"method": f"consecutive rulings coplanar (twist of every quad at most {TWIST_LIMIT_DEG:g} deg)",
                     "agrees": bool(worst <= TWIST_LIMIT_DEG)}}
    if worst > TWIST_LIMIT_DEG:
        out["warnings"] = [f"the panel is not developable along these rulings (twist up to {worst:.1f} deg): it "
                           "would need stretching; split it, add darts, change the edge curves or pair the edge "
                           "points along the true rulings (pairing 'given')"]
    return out


def _shoelace(points: np.ndarray) -> float:
    x, y = points[:, 0], points[:, 1]
    return float((x * np.roll(y, -1) - np.roll(x, -1) * y).sum() / 2)


def _best_rotation(points: np.ndarray) -> tuple[np.ndarray, float]:
    best, best_angle, best_area = points, 0.0, math.inf
    centre = points.mean(axis=0)
    for degrees in np.arange(0.0, 180.0, 1.0):
        t = math.radians(degrees)
        rot = np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]])
        moved = (points - centre) @ rot.T
        size = moved.max(axis=0) - moved.min(axis=0)
        area = size[0] * size[1]
        if area < best_area - 1e-12:
            best, best_angle, best_area = moved, degrees, area
    if (best.max(axis=0) - best.min(axis=0))[1] > (best.max(axis=0) - best.min(axis=0))[0]:
        best = best @ np.array([[0, -1], [1, 0]]).T
        best_angle += 90
    return best - best.min(axis=0), best_angle


def nest(parts: Sequence[dict], sheet_width: float, sheet_height: float, gap: float = 0.005) -> dict:
    """Shelf nesting on bounding rectangles; sizes in metres. parts: [{name, outline [[x, y], ...], count?}]."""
    if sheet_width <= 0 or sheet_height <= 0:
        raise NavalError("sheet size must be positive")
    items = []
    for part in parts:
        outline = np.asarray(part.get("outline") or part.get("outline_m") or [], dtype=float)
        if outline.ndim != 2 or len(outline) < 3:
            raise NavalError("each part needs an outline [[x, y], ...]")
        placed, angle = _best_rotation(outline)
        size = placed.max(axis=0)
        if size[0] + 2 * gap > sheet_width or size[1] + 2 * gap > sheet_height:
            if size[1] + 2 * gap <= sheet_width and size[0] + 2 * gap <= sheet_height:
                placed = (placed @ np.array([[0, -1], [1, 0]]).T)
                placed -= placed.min(axis=0)
                angle += 90
                size = placed.max(axis=0)
            else:
                raise NavalError(f"part {part.get('name') or ''} ({size[0]:.3f} x {size[1]:.3f} m) does not fit the "
                                 f"sheet: scarf or butt-join it, or use a larger sheet")
        for copy in range(int(part.get("count") or 1)):
            items.append({"name": f"{part.get('name') or 'part'}" + (f"_{copy + 1}" if part.get("count") else ""),
                          "points": placed, "size": size, "angle": angle,
                          "area": abs(_shoelace(placed))})
    items.sort(key=lambda item: -item["size"][1])
    sheets: list[list[dict]] = []
    x = y = shelf = 0.0
    current: list[dict] = []
    for item in items:
        w, h = item["size"]
        if x + w + gap > sheet_width:
            x, y, shelf = 0.0, y + shelf + gap, 0.0
        if y + h + gap > sheet_height:
            sheets.append(current)
            current, x, y, shelf = [], 0.0, 0.0, 0.0
        offset = np.array([x + gap, y + gap])
        current.append({"name": item["name"], "rotation_deg": item["angle"], "at_m": offset.tolist(),
                        "outline_m": (item["points"] + offset).tolist(), "area_m2": item["area"]})
        x += w + gap
        shelf = max(shelf, h)
    if current:
        sheets.append(current)
    sheet_area = sheet_width * sheet_height
    used = sum(p["area_m2"] for s in sheets for p in s)
    return {"sheets": [{"index": i + 1, "parts": s} for i, s in enumerate(sheets)], "sheet_count": len(sheets),
            "sheet_size_m": [sheet_width, sheet_height], "gap_m": gap,
            "material_use": used / (sheet_area * len(sheets)) if sheets else 0.0,
            "method": "shelf nesting on minimum bounding rectangles (valid, not optimal; Deepnest for true-shape "
                      "nesting)"}


def dxf_entities(sheet: dict, sheet_size: Sequence[float]) -> list[dict]:
    """create_dxf entities in millimetres: the sheet border (layer SHEET), each outline (CUT), its name (TEXT)."""
    w, h = (v * 1000 for v in sheet_size)
    entities = [{"type": "rectangle", "corner": [0, 0], "size": [w, h], "layer": "SHEET"}]
    for part in sheet["parts"]:
        points = [[round(px * 1000, 3), round(py * 1000, 3)] for px, py in part["outline_m"]]
        entities.append({"type": "polyline", "points": points, "closed": True, "layer": "CUT"})
        centre = np.mean(np.asarray(points), axis=0)
        entities.append({"type": "text", "at": [round(float(centre[0]), 1), round(float(centre[1]), 1)],
                         "height": max(5.0, min(40.0, h / 60)), "text": part["name"], "layer": "TEXT"})
    return entities


def svg(sheet: dict, sheet_size: Sequence[float]) -> str:
    """True-scale SVG (millimetres, y downward as SVG wants: the drawing is mirrored back so it reads as the DXF)."""
    w, h = (v * 1000 for v in sheet_size)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.3f}mm" height="{h:.3f}mm" '
             f'viewBox="0 0 {w:.3f} {h:.3f}">',
             f'<rect x="0" y="0" width="{w:.3f}" height="{h:.3f}" fill="none" stroke="#999" stroke-width="0.5"/>']
    for part in sheet["parts"]:
        points = " ".join(f"{px * 1000:.3f},{h - py * 1000:.3f}" for px, py in part["outline_m"])
        name = str(part["name"]).replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")
        parts.append(f'<polygon id="{name}" points="{points}" fill="none" stroke="#d00" stroke-width="0.3"/>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"

