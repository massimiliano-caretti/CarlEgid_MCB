"""
Sailing yachts: the classic design ratios and the balance of the sail plan.

  ratios      sail area / displacement (SA / vol^(2/3), the same number as the imperial SA / (lb / 64)^(2/3)),
              displacement / length (long tons / (0.01 LWL ft)^3), ballast ratio, Brewer's comfort ratio, the
              capsize screening formula (B / (lb / 64)^(1/3), below 2 preferred for offshore work), hull speed
  rig         sail areas from the rig dimensions I, J, P, E (foretriangle I*J/2, mainsail P*E/2, 100 % fore-
              triangle) with optional roach / overlap factors
  balance     centre of effort of the sails (area-weighted centroids of the sail polygons) and centre of lateral
              resistance (centroid of the underwater profile: canoe body, keel, rudder polygons), lead of the CE
              ahead of the CLR as a percentage of LWL; a typical design lead is said in the result as a range
              designers use, not as a rule

Polygons are lists of [x, z] points in metres in the same profile frame (x forward or aft, the result keeps it).
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.mechanics import units
from engine.domains.engineering.naval import NavalError

POUND, FOOT = 0.45359237, 0.3048
LONG_TON = 1016.0469088


def ratios(displacement: Any, lwl: Any, sail_area: Any = None, loa: Any = None, beam: Any = None,
           ballast: Any = None) -> dict:
    mass = units.q(displacement, "mass", "displacement")
    L = units.q(lwl, "length", "LWL")
    volume_sea = mass / 1025.0
    lb = mass / POUND
    out: dict[str, Any] = {"displacement_kg": mass, "LWL_m": L,
                           "displacement_length_ratio": (mass / LONG_TON) / (0.01 * L / FOOT) ** 3,
                           "hull_speed_kn": 1.34 * math.sqrt(L / FOOT)}
    if sail_area is not None:
        sa = units.q(sail_area, "area", "sail area")
        out["sail_area_displacement_ratio"] = sa / volume_sea ** (2 / 3)
        out["check"] = {"method": "imperial form SA(ft²) / (lb / 64)^(2/3)",
                        "value": (sa / FOOT ** 2) / (lb / 64) ** (2 / 3),
                        "agrees": bool(abs((sa / FOOT ** 2) / (lb / 64) ** (2 / 3)
                                           - out["sail_area_displacement_ratio"])
                                       < 0.02 * out["sail_area_displacement_ratio"])}
    if beam is not None:
        B = units.q(beam, "length", "beam")
        out["capsize_screening"] = (B / FOOT) / (lb / 64) ** (1 / 3)
        if loa is not None:
            loa_m = units.q(loa, "length", "LOA")
            out["comfort_ratio_brewer"] = lb / (0.65 * (0.7 * L / FOOT + 0.3 * loa_m / FOOT) * (B / FOOT) ** 1.333)
    if ballast is not None:
        out["ballast_ratio"] = units.q(ballast, "mass", "ballast") / mass
    out["reading"] = ("SA/D about 16-20 cruisers, above 20 performance boats; D/L below 100 ultralight, 100-200 "
                      "light / moderate, above 300 heavy; capsize screening below 2 preferred offshore; comfort "
                      "ratio higher = gentler motion. Designers' rules of thumb, not standards.")
    return out


def rig(I: Any, J: Any, P: Any, E: Any, roach: float = 1.0, overlap: float = 1.0) -> dict:
    i, j, p, e = (units.q(v, "length", n) for v, n in ((I, "I"), (J, "J"), (P, "P"), (E, "E")))
    fore = i * j / 2
    main = p * e / 2
    return {"foretriangle_m2": fore, "mainsail_triangle_m2": main, "mainsail_m2": main * roach,
            "headsail_m2": fore * overlap, "total_sail_area_m2": main * roach + fore * overlap,
            "sail_area_100pct_foretriangle_m2": main + fore,
            "note": "roach and overlap factors multiply the triangles (1.0 = plain triangles)"}


def polygon_centroid(points: Sequence[Sequence[float]]) -> tuple[float, float, float]:
    """(area, x_c, z_c) of a simple polygon given by its vertices."""
    array = np.asarray(points, dtype=float)
    if array.ndim != 2 or array.shape[0] < 3 or array.shape[1] != 2:
        raise NavalError("a polygon needs at least 3 points [x, z]")
    x, z = array[:, 0], array[:, 1]
    x1, z1 = np.roll(x, -1), np.roll(z, -1)
    cross = x * z1 - x1 * z
    area = cross.sum() / 2
    if abs(area) < 1e-12:
        raise NavalError("degenerate polygon (zero area)")
    cx = ((x + x1) * cross).sum() / (6 * area)
    cz = ((z + z1) * cross).sum() / (6 * area)
    return abs(float(area)), float(cx), float(cz)


def _parts(items: Sequence[dict], label: str) -> tuple[list[dict], float, float, float]:
    rows, total, mx, mz = [], 0.0, 0.0, 0.0
    for item in items:
        if "points" not in item:
            raise NavalError(f"{label}: each item needs points [[x, z], ...]")
        area, cx, cz = polygon_centroid(item["points"])
        rows.append({"name": str(item.get("name") or ""), "area_m2": area, "x_m": cx, "z_m": cz})
        total, mx, mz = total + area, mx + area * cx, mz + area * cz
    if total <= 0:
        raise NavalError(f"{label}: no area")
    return rows, total, mx / total, mz / total


def balance(sails: Sequence[dict], lateral: Sequence[dict], lwl: Any, forward: str = "-x") -> dict:
    """CE and CLR; `forward` = "-x" when x grows aft (from the bow), "+x" when x grows forward."""
    if not sails or not lateral:
        raise NavalError("give sails [{name, points}] and lateral [{name, points}] (keel, rudder, canoe body)")
    L = units.q(lwl, "length", "LWL")
    sail_rows, sail_area, ce_x, ce_z = _parts(sails, "sails")
    lat_rows, lat_area, clr_x, clr_z = _parts(lateral, "lateral plane")
    sign = 1.0 if forward == "-x" else -1.0
    lead = sign * (clr_x - ce_x)
    return {"sails": sail_rows, "sail_area_m2": sail_area, "CE": {"x_m": ce_x, "z_m": ce_z},
            "lateral": lat_rows, "lateral_area_m2": lat_area, "CLR": {"x_m": clr_x, "z_m": clr_z},
            "lead_m": lead, "lead_percent_LWL": 100 * lead / L, "heeling_arm_m": ce_z - clr_z,
            "reading": "positive lead = CE ahead of the geometric CLR; designers commonly use a few percent to "
                       "about 15 % of LWL depending on the rig and hull (masthead sloops more, fractional less): "
                       "compare with similar successful boats"}
