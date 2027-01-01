"""
Cross-section properties: area, centroid, second moments, section moduli, radii of gyration, polar moment, computed
from the section's outline (a polygon, arcs discretised) with the shoelace / Green formulas. The standard shapes have
closed forms too: a shape computed both ways carries a "check" (the two must agree).

Rolled steel profiles IPE / HEA / HEB are built from their nominal dimensions (h, b, tw, tf, root radius r; EN 10365
/ the former DIN 1025 / Euronorm 19-57) as polygons with the four root fillets, so A, Iy, Iz, Wel are computed, not
copied from a table (a catalogue value differs by rounding only). Units: inputs through units.q (bare numbers in
metres); outputs in mm, mm², cm⁴, cm³ — the units of the steel catalogues.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from engine.domains.engineering.mechanics.units import q

# h, b, tw, tf, r (mm)
IPE = {80: (80, 46, 3.8, 5.2, 5), 100: (100, 55, 4.1, 5.7, 7), 120: (120, 64, 4.4, 6.3, 7),
       140: (140, 73, 4.7, 6.9, 7), 160: (160, 82, 5.0, 7.4, 9), 180: (180, 91, 5.3, 8.0, 9),
       200: (200, 100, 5.6, 8.5, 12), 220: (220, 110, 5.9, 9.2, 12), 240: (240, 120, 6.2, 9.8, 15),
       270: (270, 135, 6.6, 10.2, 15), 300: (300, 150, 7.1, 10.7, 15), 330: (330, 160, 7.5, 11.5, 18),
       360: (360, 170, 8.0, 12.7, 18), 400: (400, 180, 8.6, 13.5, 21), 450: (450, 190, 9.4, 14.6, 21),
       500: (500, 200, 10.2, 16.0, 21), 550: (550, 210, 11.1, 17.2, 24), 600: (600, 220, 12.0, 19.0, 24)}
HEA = {100: (96, 100, 5.0, 8.0, 12), 120: (114, 120, 5.0, 8.0, 12), 140: (133, 140, 5.5, 8.5, 12),
       160: (152, 160, 6.0, 9.0, 15), 180: (171, 180, 6.0, 9.5, 15), 200: (190, 200, 6.5, 10.0, 18),
       220: (210, 220, 7.0, 11.0, 18), 240: (230, 240, 7.5, 12.0, 21), 260: (250, 260, 7.5, 12.5, 24),
       280: (270, 280, 8.0, 13.0, 24), 300: (290, 300, 8.5, 14.0, 27)}
HEB = {100: (100, 100, 6.0, 10.0, 12), 120: (120, 120, 6.5, 11.0, 12), 140: (140, 140, 7.0, 12.0, 12),
       160: (160, 160, 8.0, 13.0, 15), 180: (180, 180, 8.5, 14.0, 15), 200: (200, 200, 9.0, 15.0, 18),
       220: (220, 220, 9.5, 16.0, 18), 240: (240, 240, 10.0, 17.0, 21), 260: (260, 260, 10.0, 17.5, 24),
       280: (280, 280, 10.5, 18.0, 24), 300: (300, 300, 11.0, 19.0, 27)}
PROFILES = {"IPE": IPE, "HEA": HEA, "HEB": HEB}
PROFILE_SOURCE = "nominal dimensions of EN 10365 (IPE / HE); properties computed from the outline with root fillets"


class SectionError(ValueError):
    pass


def polygon_properties(points: Sequence[Sequence[float]]) -> dict:
    """A, centroid, Ix, Iy, Ixy about the centroid (same units as the points, to the 2nd / 4th power)."""
    pts = [(float(x), float(y)) for x, y in points]
    if len(pts) < 3:
        raise SectionError("a polygon needs at least 3 points")
    a = cx = cy = ixx = iyy = ixy = 0.0
    for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]):
        cross = x0 * y1 - x1 * y0
        a += cross
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
        ixx += (y0 * y0 + y0 * y1 + y1 * y1) * cross
        iyy += (x0 * x0 + x0 * x1 + x1 * x1) * cross
        ixy += (x0 * y1 + 2 * x0 * y0 + 2 * x1 * y1 + x1 * y0) * cross
    a /= 2
    if abs(a) < 1e-30:
        raise SectionError("the polygon has no area")
    sign = 1 if a > 0 else -1                  # clockwise outlines give negative sums: normalise
    a, cx, cy = abs(a), cx / (6 * a * sign), cy / (6 * a * sign)
    ixx, iyy, ixy = sign * ixx / 12, sign * iyy / 12, sign * ixy / 24
    return {"area": a, "cx": cx, "cy": cy, "ix": ixx - a * cy * cy, "iy": iyy - a * cx * cx,
            "ixy": ixy - a * cx * cy}


def _arc(cx: float, cy: float, r: float, start: float, end: float, steps: int = 24) -> list[tuple[float, float]]:
    return [(cx + r * math.cos(start + (end - start) * i / steps), cy + r * math.sin(start + (end - start) * i / steps))
            for i in range(steps + 1)]


def i_outline(h: float, b: float, tw: float, tf: float, r: float = 0.0) -> list[tuple[float, float]]:
    """Outline of a doubly symmetric I section centred on the origin, root fillets of radius r (counter-clockwise)."""
    if tw >= b or 2 * tf >= h:
        raise SectionError("web / flange thickness too large for the section")
    x, y = tw / 2, h / 2 - tf
    pts: list[tuple[float, float]] = [(-b / 2, -h / 2), (b / 2, -h / 2), (b / 2, -y)]
    # bottom right fillet: from the flange (y = -y) to the web (x = +x)
    pts += _arc(x + r, -y + r, r, -math.pi / 2, -math.pi) if r > 0 else [(x, -y)]
    pts += _arc(x + r, y - r, r, math.pi, math.pi / 2) if r > 0 else [(x, y)]
    pts += [(b / 2, y), (b / 2, h / 2), (-b / 2, h / 2), (-b / 2, y)]
    pts += _arc(-x - r, y - r, r, math.pi / 2, 0) if r > 0 else [(-x, y)]
    pts += _arc(-x - r, -y + r, r, 0, -math.pi / 2) if r > 0 else [(-x, -y)]
    pts += [(-b / 2, -y)]
    return pts


def _circle(r: float, steps: int = 720) -> list[tuple[float, float]]:
    return [(r * math.cos(2 * math.pi * i / steps), r * math.sin(2 * math.pi * i / steps)) for i in range(steps)]


def _finish(name: str, area: float, ix: float, iy: float, ymax: float, xmax: float, j: float | None = None,
            outline_check: dict | None = None, extra: dict | None = None) -> dict:
    """Properties in catalogue units from SI-like mm values (all inputs in mm here)."""
    out = {"section": name, "A_mm2": area, "Ix_cm4": ix / 1e4, "Iy_cm4": iy / 1e4,
           "Wx_cm3": ix / ymax / 1e3, "Wy_cm3": iy / xmax / 1e3, "ix_mm": math.sqrt(ix / area),
           "iy_mm": math.sqrt(iy / area), "y_max_mm": ymax, "x_max_mm": xmax}
    if j is not None:
        out["Ip_cm4"] = j / 1e4
    if extra:
        out.update(extra)
    if outline_check is not None:
        rel = max(abs(outline_check["area"] - area) / area, abs(outline_check["ix"] - ix) / ix)
        out["check"] = {"method": "polygon outline (Green's theorem) vs closed form",
                        "A_mm2": outline_check["area"], "Ix_cm4": outline_check["ix"] / 1e4,
                        "agrees": rel < 2e-3}
    return out


def section(shape: str, **dims: Any) -> dict:
    """
    shape: rectangle {b, h} | circle {d} | tube {d, t | d_inner} | box {b, h, t} | i_beam {h, b, tw, tf, r} |
    tee {h, b, tw, tf} | polygon {points [[x, y]] in mm} | IPE / HEA / HEB {size: 200}. The x axis is horizontal
    (strong axis of a beam standing upright: Ix uses the height h).
    """
    kind = shape.strip()
    upper = kind.upper()
    if upper in PROFILES:
        size = int(float(dims.get("size") or 0))
        table = PROFILES[upper]
        if size not in table:
            raise SectionError(f"{upper} {size} not in the table: sizes {', '.join(map(str, table))}")
        h, b, tw, tf, r = table[size]
        props = polygon_properties(i_outline(h, b, tw, tf, r))
        plain = polygon_properties(i_outline(h, b, tw, tf, 0))
        result = _finish(f"{upper} {size}", props["area"], props["ix"], props["iy"], h / 2, b / 2,
                         extra={"dimensions_mm": {"h": h, "b": b, "tw": tw, "tf": tf, "r": r},
                                "mass_kg_m": props["area"] * 1e-6 * 7850, "source": PROFILE_SOURCE})
        closed = (b * h ** 3 - (b - tw) * (h - 2 * tf) ** 3) / 12
        # exact area of the rolled profile (EN 10365): plates plus the four fillets (4 - π)·r²
        area_closed = 2 * b * tf + (h - 2 * tf) * tw + (4 - math.pi) * r * r
        result["check"] = {"method": "closed-form area with the fillets; Ix without them must be slightly smaller",
                           "A_mm2_closed_form": area_closed, "Ix_cm4_no_fillets": closed / 1e4,
                           "A_mm2_no_fillets": plain["area"],
                           "agrees": abs(area_closed - props["area"]) < 1e-3 * area_closed
                           and 0.9 < closed / props["ix"] <= 1.0}
        return result
    kind = kind.lower()

    def mm_(key: str) -> float:
        if dims.get(key) is None:
            raise SectionError(f"give {key}")
        value = q(dims[key], "length", key) * 1e3
        if value <= 0:
            raise SectionError(f"{key} must be positive")
        return value

    if kind in ("rectangle", "rect", "rectangular"):
        b, h = mm_("b"), mm_("h")
        outline = polygon_properties([(0, 0), (b, 0), (b, h), (0, h)])
        return _finish("rectangle", b * h, b * h ** 3 / 12, h * b ** 3 / 12, h / 2, b / 2,
                       j=None, outline_check=outline,
                       extra={"J_torsion_cm4": _rect_torsion(b, h) / 1e4})
    if kind in ("circle", "round", "solid_circle"):
        d = mm_("d")
        i = math.pi * d ** 4 / 64
        return _finish("circle", math.pi * d ** 2 / 4, i, i, d / 2, d / 2, j=2 * i,
                       outline_check=polygon_properties(_circle(d / 2)))
    if kind in ("tube", "hollow_circle", "pipe", "ring"):
        d = mm_("d")
        di = mm_("d_inner") if dims.get("d_inner") is not None else d - 2 * mm_("t")
        if not 0 <= di < d:
            raise SectionError("the inner diameter must be smaller than the outer one")
        i = math.pi * (d ** 4 - di ** 4) / 64
        outer, inner = polygon_properties(_circle(d / 2)), polygon_properties(_circle(di / 2)) if di else None
        check = {"area": outer["area"] - (inner["area"] if inner else 0),
                 "ix": outer["ix"] - (inner["ix"] if inner else 0)}
        return _finish("tube", math.pi * (d ** 2 - di ** 2) / 4, i, i, d / 2, d / 2, j=2 * i, outline_check=check,
                       extra={"d_inner_mm": di})
    if kind in ("box", "hollow_rectangle", "rhs", "shs"):
        b, h, t = mm_("b"), mm_("h"), mm_("t")
        if 2 * t >= min(b, h):
            raise SectionError("wall too thick for the box")
        bi, hi = b - 2 * t, h - 2 * t
        outer, inner = polygon_properties([(0, 0), (b, 0), (b, h), (0, h)]), polygon_properties(
            [(0, 0), (bi, 0), (bi, hi), (0, hi)])
        check = {"area": outer["area"] - inner["area"], "ix": outer["ix"] - inner["ix"]}
        # thin-walled closed section (Bredt): J = 4 Am² t / perimeter of the mid line
        am, perimeter = (b - t) * (h - t), 2 * ((b - t) + (h - t))
        return _finish("box (sharp corners)", b * h - bi * hi, (b * h ** 3 - bi * hi ** 3) / 12,
                       (h * b ** 3 - hi * bi ** 3) / 12, h / 2, b / 2, outline_check=check,
                       extra={"J_torsion_cm4": 4 * am * am * t / perimeter / 1e4})
    if kind in ("i_beam", "i", "ibeam", "h_beam"):
        h, b, tw, tf = mm_("h"), mm_("b"), mm_("tw"), mm_("tf")
        r = q(dims.get("r", 0), "length", "r") * 1e3 if dims.get("r") else 0.0
        props = polygon_properties(i_outline(h, b, tw, tf, r))
        if r:
            return _finish("I section", props["area"], props["ix"], props["iy"], h / 2, b / 2)
        closed = (b * h ** 3 - (b - tw) * (h - 2 * tf) ** 3) / 12
        area = 2 * b * tf + (h - 2 * tf) * tw
        return _finish("I section", area, closed, (2 * tf * b ** 3 + (h - 2 * tf) * tw ** 3) / 12, h / 2, b / 2,
                       outline_check=props)
    if kind in ("tee", "t"):
        h, b, tw, tf = mm_("h"), mm_("b"), mm_("tw"), mm_("tf")
        pts = [(-tw / 2, 0), (tw / 2, 0), (tw / 2, h - tf), (b / 2, h - tf), (b / 2, h), (-b / 2, h),
               (-b / 2, h - tf), (-tw / 2, h - tf)]
        props = polygon_properties(pts)
        out = _finish("tee", props["area"], props["ix"], props["iy"], max(props["cy"], h - props["cy"]), b / 2)
        out["centroid_from_bottom_mm"] = props["cy"]
        return out
    if kind == "polygon":
        points = dims.get("points") or []
        props = polygon_properties([(float(x), float(y)) for x, y in points])
        xs = [float(p[0]) for p in points]
        ys = [float(p[1]) for p in points]
        out = _finish("polygon (mm)", props["area"], props["ix"], props["iy"],
                      max(max(ys) - props["cy"], props["cy"] - min(ys)),
                      max(max(xs) - props["cx"], props["cx"] - min(xs)))
        out.update({"centroid_mm": [props["cx"], props["cy"]], "Ixy_cm4": props["ixy"] / 1e4})
        avg, diff = (props["ix"] + props["iy"]) / 2, (props["ix"] - props["iy"]) / 2
        radius = math.hypot(diff, props["ixy"])
        out["principal_cm4"] = [(avg + radius) / 1e4, (avg - radius) / 1e4]
        out["principal_angle_deg"] = math.degrees(0.5 * math.atan2(-2 * props["ixy"], props["ix"] - props["iy"]))
        return out
    raise SectionError(f"unknown section {shape!r}: rectangle, circle, tube, box, i_beam, tee, polygon, IPE, HEA, HEB")


def _rect_torsion(b: float, h: float) -> float:
    """Saint-Venant torsion constant of a solid rectangle (series solution, a >= b)."""
    a, c = max(b, h), min(b, h)
    total = 0.0
    for n in range(1, 40, 2):
        total += math.tanh(n * math.pi * a / (2 * c)) / n ** 5
    return a * c ** 3 / 3 * (1 - 192 * c / (math.pi ** 5 * a) * total)


def si_properties(spec: dict | None) -> dict:
    """{"A": m², "I": m⁴ (strong axis), "W": m³, "y_max": m} of a section spec ({shape, ...}) for the solvers."""
    if not spec:
        return {}
    props = section(str(spec.get("shape") or spec.get("profile") or ""),
                    **{k: v for k, v in spec.items() if k not in ("shape", "profile")})
    return {"A": props["A_mm2"] * 1e-6, "I": props["Ix_cm4"] * 1e-8, "W": props["Wx_cm3"] * 1e-6,
            "y_max": props["y_max_mm"] * 1e-3, "name": props["section"]}
