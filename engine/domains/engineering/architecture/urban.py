"""
Urban planning, property and condominium computations (the geometra's desk):

  polygon_area        area (Gauss / shoelace), perimeter and centroid of a lot or a room from its coordinates; the
                      trapezoid formula as the independent check
  split_area          FRAZIONAMENTO: the line parallel to a side that cuts off a given area (bisection on the
                      offset, Sutherland-Hodgman clipping); both parts and the dividing line
  urban_indices       volume, IF (m³/m²), RC (cover ratio), height, compared with the limits of the plan (PRG / PGT /
                      PUC, municipal building rules) the user gives; DM 1444/68 art. 9 distance (10 m between facing
                      walls with windows) when distances are given
  commercial_area     DPR 138/98 Annex C commercial (cadastral) area of a dwelling
  millesimal          millesimal tables: virtual areas (area x coefficients), thousandths rounded by the largest
                      remainder so that they add up exactly to 1000
  stair_table         stairs and lift table (art. 1124 c.c.: half by value, half by the height of each floor)
  expense_split       an expense shared on a table, to the cent, adding up exactly
  valuation           market comparison of comparables with percentage adjustments, the OMI range as a reference
  cadastral_value     IMU / registration tax base from the cadastral income (rendita x 1.05 x coefficient)

Coordinates and lengths in metres unless a unit is written.
"""

from __future__ import annotations

import math
import statistics
from typing import Any, Sequence

from engine.domains.engineering.architecture import PROFESSIONAL_NOTE, ArchitectureError
from engine.domains.engineering.mechanics.units import q

IMU_COEFFICIENTS = {"A": 160, "A/10": 80, "B": 140, "C/1": 55, "C/2": 160, "C/6": 160, "C/7": 160, "C/3": 140,
                    "C/4": 140, "C/5": 140, "D": 65, "D/5": 80}


def _points(points: Sequence[Sequence[Any]]) -> list[tuple[float, float]]:
    pts = [(q(p[0], "length", "x"), q(p[1], "length", "y")) for p in points]
    if len(pts) >= 2 and pts[0] == pts[-1]:
        pts = pts[:-1]
    if len(pts) < 3:
        raise ArchitectureError("at least three vertices")
    return pts


def _shoelace(pts: list[tuple[float, float]]) -> float:
    return 0.5 * sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
                     for i in range(len(pts)))


def polygon_area(points: Sequence[Sequence[Any]]) -> dict:
    pts = _points(points)
    signed = _shoelace(pts)
    n = len(pts)
    perimeter = sum(math.dist(pts[i], pts[(i + 1) % n]) for i in range(n))
    cx = sum((pts[i][0] + pts[(i + 1) % n][0]) * (pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1])
             for i in range(n)) / (6 * signed)
    cy = sum((pts[i][1] + pts[(i + 1) % n][1]) * (pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1])
             for i in range(n)) / (6 * signed)
    trapezoids = -0.5 * sum((pts[(i + 1) % n][0] - pts[i][0]) * (pts[(i + 1) % n][1] + pts[i][1]) for i in range(n))
    sides = [{"from": i + 1, "to": (i + 1) % n + 1, "length_m": math.dist(pts[i], pts[(i + 1) % n])}
             for i in range(n)]
    return {"area_m2": abs(signed), "orientation": "counter-clockwise" if signed > 0 else "clockwise",
            "perimeter_m": perimeter, "centroid": [cx, cy], "sides": sides,
            "check": {"method": "trapezoid formula", "area_m2": abs(trapezoids),
                      "agrees": abs(abs(trapezoids) - abs(signed)) <= 1e-9 * max(abs(signed), 1)},
            "norm": "Gauss (shoelace) formula on plane coordinates"}


def _clip(pts: list[tuple[float, float]], nx: float, ny: float, c: float) -> list[tuple[float, float]]:
    """The part of the polygon where nx·x + ny·y >= c (Sutherland-Hodgman on one half-plane)."""
    out = []
    n = len(pts)
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        da, db = nx * a[0] + ny * a[1] - c, nx * b[0] + ny * b[1] - c
        if da >= 0:
            out.append(a)
        if (da >= 0) != (db >= 0):
            t = da / (da - db)
            out.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
    return out


def split_area(points: Sequence[Sequence[Any]], target_area: Any, side: int = 1) -> dict:
    """Dividing line parallel to side `side` (1 = vertices 1-2) cutting off target_area on that side's strip."""
    pts = _points(points)
    total = abs(_shoelace(pts))
    target = q(target_area, "area", "target area")
    if not 0 < target < total:
        raise ArchitectureError(f"the target area must be between 0 and the whole area {total:.2f} m²")
    n = len(pts)
    if not 1 <= int(side) <= n:
        raise ArchitectureError(f"side between 1 and {n}")
    a, b = pts[int(side) - 1], pts[int(side) % n]
    length = math.dist(a, b)
    if length == 0:
        raise ArchitectureError("the side has zero length")
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    nx, ny = -uy, ux                                  # normal of the side, pointing inside for a CCW polygon
    if _shoelace(pts) < 0:
        nx, ny = -nx, -ny
    base = nx * a[0] + ny * a[1]
    depth = max(nx * p[0] + ny * p[1] for p in pts) - base

    def cut(offset: float) -> float:
        part = _clip(pts, -nx, -ny, -(base + offset))  # the strip between the side and the line
        return abs(_shoelace(part)) if len(part) >= 3 else 0.0

    low, high = 0.0, depth
    for _ in range(200):
        mid = (low + high) / 2
        if cut(mid) < target:
            low = mid
        else:
            high = mid
    offset = (low + high) / 2
    strip = _clip(pts, -nx, -ny, -(base + offset))
    rest = _clip(pts, nx, ny, base + offset)
    on_line = [p for p in strip if abs(nx * p[0] + ny * p[1] - base - offset) < 1e-6 * max(depth, 1)]
    a1, a2 = abs(_shoelace(strip)), abs(_shoelace(rest))
    return {"total_area_m2": total, "offset_from_side_m": offset, "dividing_line": on_line,
            "part_on_side": {"area_m2": a1, "vertices": strip}, "remaining_part": {"area_m2": a2, "vertices": rest},
            "check": {"method": "the two parts add up to the whole", "agrees": abs(a1 + a2 - total) <= 1e-6 * total},
            "note": "a FRAZIONAMENTO needs the survey and the PREGEO update approved by the Agenzia delle Entrate"}


def urban_indices(lot_area: Any, floors: Sequence[dict] = (), footprint: Any = None, volume: Any = None,
                  height: Any = None, limits: dict | None = None, distances: Sequence[dict] = ()) -> dict:
    """floors [{name, area (gross), height (floor to floor)}]; limits {IF, RC, H, V, SUL}; distances [{to, distance,
    required?, windows: true}]."""
    lot = q(lot_area, "area", "lot area")
    rows, vol, sul = [], 0.0, 0.0
    for f in floors:
        a = q(f["area"], "area", "floor area")
        h = q(f.get("height", "3 m"), "length", "floor height")
        rows.append({"name": str(f.get("name") or f"floor {len(rows) + 1}"), "area_m2": a, "height_m": h,
                     "volume_m3": a * h})
        vol += a * h
        sul += a
    if volume is not None:
        vol = q(volume, "volume", "volume")
    out: dict[str, Any] = {"lot_area_m2": lot, "floors": rows, "gross_floor_area_m2": sul, "volume_m3": vol,
                           "IF_m3_m2": vol / lot, "UF_m2_m2": sul / lot}
    if footprint is not None:
        out["footprint_m2"] = q(footprint, "area", "footprint")
        out["RC"] = out["footprint_m2"] / lot
    if height is not None:
        out["height_m"] = q(height, "length", "height")
    checks, warnings = [], []
    for key, value in (limits or {}).items():
        actual = {"IF": out["IF_m3_m2"], "UF": out["UF_m2_m2"], "RC": out.get("RC"), "H": out.get("height_m"),
                  "V": vol, "SUL": sul}.get(key)
        if actual is None:
            continue
        ok = actual <= float(value) + 1e-9
        checks.append({"index": key, "value": actual, "limit": float(value), "verified": ok})
        if not ok:
            warnings.append(f"{key} {actual:.3g} above the limit {float(value):g}")
    for d in distances:
        dist = q(d["distance"], "length", "distance")
        required = q(d["required"], "length", "required distance") if d.get("required") is not None else \
            (10.0 if d.get("windows", True) else None)
        if required is None:
            continue
        ok = dist >= required - 1e-9
        checks.append({"distance_to": str(d.get("to") or "building"), "value_m": dist, "required_m": required,
                       "verified": ok})
        if not ok:
            warnings.append(f"distance to {d.get('to') or 'building'} {dist:.2f} m below {required:.2f} m")
    out["checks"] = checks
    if warnings:
        out["warnings"] = warnings
    out["norm"] = ("indices of the municipal plan (definitions of the Regolamento Edilizio Tipo 2016 and of the "
                   "municipal rules prevail); DM 1444/1968 art. 9 (10 m between facing walls with windows)")
    out["note"] = PROFESSIONAL_NOTE
    return out


def commercial_area(main: Any, balconies: Any = 0, balconies_separate: Any = 0, annexes: Any = 0,
                    annexes_separate: Any = 0, garden: Any = 0) -> dict:
    """DPR 138/98 Annex C (group R): main rooms with walls 100 %, communicating annexes 50 % / separate 25 %,
    balconies and terraces communicating 30 % up to 25 m² then 10 % (separate 15 % / 5 %), exclusive garden 10 %
    up to the main area then 2 %."""
    m = q(main, "area", "main")
    bal, bal_s = q(balconies, "area", "balconies"), q(balconies_separate, "area", "separate balconies")
    ann, ann_s = q(annexes, "area", "annexes"), q(annexes_separate, "area", "separate annexes")
    gar = q(garden, "area", "garden")
    parts = {"main_rooms": m,
             "annexes_communicating": 0.5 * ann, "annexes_separate": 0.25 * ann_s,
             "balconies_communicating": 0.30 * min(bal, 25) + 0.10 * max(bal - 25, 0),
             "balconies_separate": 0.15 * min(bal_s, 25) + 0.05 * max(bal_s - 25, 0),
             "garden": 0.10 * min(gar, m) + 0.02 * max(gar - m, 0)}
    total = sum(parts.values())
    return {"weighted_parts_m2": parts, "commercial_area_m2": total, "rounded_m2": round(total),
            "norm": "DPR 138/1998 Annex C (cadastral area, group R); market practice (Codice delle Valutazioni "
                    "Immobiliari, UNI 10750) may use different ratios"}


def _largest_remainder(values: list[float], total: float, decimals: int) -> list[float]:
    scale = 10 ** decimals
    raw = [v * scale for v in values]
    floors = [math.floor(r) for r in raw]
    missing = int(round(total * scale)) - sum(floors)
    order = sorted(range(len(raw)), key=lambda i: raw[i] - floors[i], reverse=True)
    for i in order[:max(missing, 0)]:
        floors[i] += 1
    return [f / scale for f in floors]


def millesimal(units: Sequence[dict], total: float = 1000, decimals: int = 2) -> dict:
    """units [{name, area, coefficients {name: value}} | {name, virtual_area}]: thousandths of property."""
    rows = []
    for u in units:
        if u.get("virtual_area") is not None:
            virtual = q(u["virtual_area"], "area", "virtual area")
            coeffs: dict = {}
        else:
            virtual = q(u["area"], "area", "area")
            coeffs = {str(k): float(v) for k, v in (u.get("coefficients") or {}).items()}
            for v in coeffs.values():
                virtual *= v
        rows.append({"name": str(u.get("name") or f"unit {len(rows) + 1}"), "virtual_area_m2": virtual,
                     "coefficients": coeffs})
    whole = sum(r["virtual_area_m2"] for r in rows)
    if whole <= 0:
        raise ArchitectureError("no area")
    shares = _largest_remainder([r["virtual_area_m2"] / whole * total for r in rows], total, decimals)
    for r, s in zip(rows, shares):
        r["thousandths"] = s
    return {"units": rows, "total": sum(shares),
            "check": {"method": "the rounded thousandths add up to the total", "agrees": abs(sum(shares) - total) < 1e-9},
            "norm": "art. 68 disp. att. c.c. (value of each unit), coefficients of the usual practice (floor, "
                    "exposure, use); a table needs the approval of the assembly or the court"}


def stair_table(units: Sequence[dict], total: float = 1000, decimals: int = 2) -> dict:
    """units [{name, thousandths, floor (0 = ground floor) | height_factor}]: art. 1124 c.c."""
    rows = []
    for u in units:
        factor = float(u["height_factor"]) if u.get("height_factor") is not None else float(u.get("floor", 0)) + 1
        rows.append({"name": str(u["name"]), "thousandths": float(u["thousandths"]), "height_factor": factor})
    value_sum = sum(r["thousandths"] for r in rows)
    height_sum = sum(r["height_factor"] for r in rows)
    raw = [0.5 * total * r["thousandths"] / value_sum + 0.5 * total * r["height_factor"] / height_sum for r in rows]
    shares = _largest_remainder(raw, total, decimals)
    for r, s in zip(rows, shares):
        r["stair_thousandths"] = s
    return {"units": rows, "total": sum(shares),
            "check": {"method": "the rounded thousandths add up to the total", "agrees": abs(sum(shares) - total) < 1e-9},
            "norm": "art. 1124 c.c.: stairs and lifts, half in proportion to the value of the units, half to the "
                    "height of each floor from the ground (height factor: ground floor 1, first floor 2, ...)"}


def expense_split(amount: float, table: dict, decimals: int = 2) -> dict:
    """An expense shared on a table {name: thousandths}, to the cent, adding up exactly."""
    total_amount = float(amount)
    weights = {str(k): float(v) for k, v in table.items()}
    whole = sum(weights.values())
    if whole <= 0:
        raise ArchitectureError("empty table")
    shares = _largest_remainder([total_amount * w / whole for w in weights.values()], total_amount, decimals)
    return {"amount": total_amount, "shares": dict(zip(weights, shares)),
            "check": {"method": "the shares add up to the amount", "agrees": abs(sum(shares) - total_amount) < 1e-6}}


def valuation(subject_area: Any, comparables: Sequence[dict], omi_min: float | None = None,
              omi_max: float | None = None) -> dict:
    """Market comparison: comparables [{name, price, area, adjustments {reason: %}}] -> adjusted €/m², value."""
    area = q(subject_area, "area", "subject area")
    rows = []
    for c in comparables:
        price, a = float(c["price"]), q(c["area"], "area", "area")
        adjustments = {str(k): float(v) for k, v in (c.get("adjustments") or {}).items()}
        factor = 1 + sum(adjustments.values()) / 100
        rows.append({"name": str(c.get("name") or f"comparable {len(rows) + 1}"), "price": price, "area_m2": a,
                     "unit_price": price / a, "adjustments_pct": adjustments, "adjusted_unit_price": price / a * factor})
    if len(rows) < 2:
        raise ArchitectureError("give at least two comparables (three or more for a sound estimate)")
    adjusted = [r["adjusted_unit_price"] for r in rows]
    mean = statistics.fmean(adjusted)
    sd = statistics.stdev(adjusted)
    out: dict[str, Any] = {"comparables": rows, "mean_unit_price": mean, "median_unit_price": statistics.median(adjusted),
                           "cv_pct": 100 * sd / mean, "value": mean * area, "value_range": [min(adjusted) * area,
                                                                                           max(adjusted) * area]}
    if omi_min is not None and omi_max is not None:
        out["OMI"] = {"range_unit_price": [float(omi_min), float(omi_max)],
                      "range_value": [float(omi_min) * area, float(omi_max) * area],
                      "inside": float(omi_min) <= mean <= float(omi_max)}
    if out["cv_pct"] > 15:
        out["warning"] = "the adjusted prices differ by more than 15 %: check the comparables and the adjustments"
    out["norm"] = "market comparison (IVS / Codice delle Valutazioni Immobiliari, UNI 11612:2016), simplified"
    out["note"] = ("an estimate to support the appraiser; a PERIZIA (sworn or not) is signed by the professional. "
                   + PROFESSIONAL_NOTE)
    return out


def cadastral_value(rendita: float, category: str, purpose: str = "imu", first_home: bool = False) -> dict:
    """Tax base from the cadastral income: IMU (rendita x 1.05 x coefficient) or registration tax (residential)."""
    cat = str(category).strip().upper().replace(" ", "")
    if purpose == "imu":
        key = cat if cat in IMU_COEFFICIENTS else cat.split("/")[0]
        if key not in IMU_COEFFICIENTS:
            raise ArchitectureError(f"category {category!r}: A/1..A/11, B, C/1..C/7, D")
        coefficient = IMU_COEFFICIENTS[key]
    elif purpose == "registro":
        if not (cat.startswith("A") and cat != "A/10") and cat not in ("C/2", "C/6", "C/7"):
            raise ArchitectureError("registration value from the income: dwellings (A, not A/10) and their "
                                    "pertinences C/2, C/6, C/7")
        coefficient = 110 if first_home else 120
    else:
        raise ArchitectureError("purpose: imu or registro")
    value = float(rendita) * 1.05 * coefficient
    return {"rendita": float(rendita), "category": cat, "purpose": purpose, "coefficient": coefficient,
            "value": value,
            "norm": "IMU: L. 214/2011 art. 13 c. 4 / L. 160/2019 art. 1 c. 745 (rendita revalued by 5 %); "
                    "registration: DPR 131/1986 art. 52 and L. 266/2005 art. 1 c. 497 (prezzo-valore)",
            "note": "tax rules change: check the law and the municipal rates in force"}
