"""
The geometry of the composer's placement (layout.py): boxes of real size with their origin at the bottom centre,
their overlap and containment, the candidate points of a search, and the regions a container offers inside it and a
support offers on top. Pure Python, no state.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.scene3d.layout import Placed

Box = tuple[float, float, float, float, float, float]          # x0, y0, z0, x1, y1, z1
EPS = 0.004


def box_of(location, size, yaw: float = 0.0) -> Box:
    x, y, z = location
    w, d, h = size
    a = math.radians(yaw)
    c, s = abs(math.cos(a)), abs(math.sin(a))
    hx, hy = (w * c + d * s) / 2, (w * s + d * c) / 2
    return (x - hx, y - hy, z, x + hx, y + hy, z + h)


def overlaps(a: Box, b: Box) -> bool:
    return (a[0] < b[3] - EPS and b[0] < a[3] - EPS and a[1] < b[4] - EPS and b[1] < a[4] - EPS
            and a[2] < b[5] - EPS and b[2] < a[5] - EPS)


def inside_rect(box: Box, rect) -> bool:
    return box[0] >= rect[0] - EPS and box[1] >= rect[1] - EPS and box[3] <= rect[2] + EPS and box[4] <= rect[3] + EPS


def spiral(cx: float, cy: float, step: float, rings: int = 14):
    """Candidate points: the centre, then rings of points further and further out (8 more per ring)."""
    yield cx, cy
    for ring in range(1, rings + 1):
        count = 8 * ring
        for k in range(count):
            angle = 2 * math.pi * k / count + (0.0 if ring % 2 else math.pi / count)
            yield cx + math.cos(angle) * step * ring, cy + math.sin(angle) * step * ring


def inner_region(container: Placed) -> dict | None:
    """The inner volume of a container instance, in world coordinates (None: not a container)."""
    inner = container.item.inner
    if not inner:
        return None
    x, y, z = container.location
    w, d, h = container.size
    fill = container.water or container.item.water
    top_water = z + fill * h if fill else None
    if inner[0] == "sphere":
        _shape, centre_z, radius = inner
        region = {"shape": "sphere", "centre": [x, y, z + centre_z * h], "radius": radius * min(w, d),
                  "zmin": z + 0.07 * h, "zmax": z + 0.96 * h}
    else:
        _shape, inset, bottom, top = inner
        region = {"shape": "box", "min": [x - w / 2 + inset * w, y - d / 2 + inset * d, z + bottom * h],
                  "max": [x + w / 2 - inset * w, y + d / 2 - inset * d, z + top * h]}
        if inner[0] == "cylinder":
            region["shape"] = "cylinder"
            region["centre"] = [x, y]
            region["radius"] = (0.5 - inset) * min(w, d)
            region["zmin"], region["zmax"] = region["min"][2], region["max"][2]
    if top_water is not None:
        region["water"] = top_water
    return _rounded(region)


def _rounded(value):
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, list):
        return [_rounded(v) for v in value]
    if isinstance(value, dict):
        return {k: _rounded(v) for k, v in value.items()}
    return value


def region_half_extent(region: dict) -> tuple[float, float, float]:
    """Half sizes of the largest box that fits in a region (x, y, z)."""
    if region["shape"] == "sphere":
        r = region["radius"]
        low = max(region["zmin"], region["centre"][2] - r)
        high = min(region.get("water", region["zmax"]), region["zmax"], region["centre"][2] + r)
        return r * 0.62, r * 0.62, max(0.0, (high - low) / 2)
    if region["shape"] == "cylinder":
        r = region["radius"]
        high = min(region.get("water", region["zmax"]), region["zmax"])
        return r * 0.7, r * 0.7, max(0.0, (high - region["zmin"]) / 2)
    high = min(region.get("water", region["max"][2]), region["max"][2])
    return ((region["max"][0] - region["min"][0]) / 2, (region["max"][1] - region["min"][1]) / 2,
            max(0.0, (high - region["min"][2]) / 2))


def top_region(ref: Placed) -> tuple[tuple[float, float, float, float], float]:
    """The rectangle things rest on (world) and its height: the top, or a seat's front part."""
    w, d, h = ref.size
    top = ref.item.top
    local = (-w / 2 + 0.04 * w, -d / 2 + 0.04 * d, w / 2 - 0.04 * w, d / 2 - 0.04 * d)
    if top < 0.99:                                                  # a seat: its front part, away from the back
        local = (-w / 2 + 0.12 * w, -d / 2 + 0.06 * d, w / 2 - 0.12 * w, d / 2 - 0.32 * d)
    corners = [_rotate(px, py, ref.yaw) for px in (local[0], local[2]) for py in (local[1], local[3])]
    xs = [ref.location[0] + c[0] for c in corners]
    ys = [ref.location[1] + c[1] for c in corners]
    return (min(xs), min(ys), max(xs), max(ys)), ref.location[2] + top * h


def _rotate(x: float, y: float, yaw: float) -> tuple[float, float]:
    a = math.radians(yaw)
    return x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)
