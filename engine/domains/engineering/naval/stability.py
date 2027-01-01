"""
Stability of a hull given by offsets: GZ curves by direct integration of the heeled hull, intact stability criteria
of the IMO 2008 Intact Stability Code (Part A, 2.2), loading conditions with free-surface corrections, and damage
stability by the lost-buoyancy method.

GZ: for each heel angle the water plane is found (bisection on its height) so that the immersed volume equals the
displacement, at the trim of the upright equilibrium kept fixed (no free trim: said in the result); the centre of
buoyancy of the clipped sections gives GZ = Y_B - (TCG cos(phi) + KG sin(phi)) in the earth frame, heel to
starboard positive. The hull is watertight up to its top waterline; give the downflooding angle when openings flood
earlier. The independent check is the initial slope of the curve, which must equal GM.

Damage: a flooded compartment (between two transverse bulkheads, permeability mu) keeps only (1 - mu) of its
buoyancy and waterplane; the new equilibrium (same weight and LCG) and the damaged GM follow; the margin line is
76 mm below the deck. Loading conditions: a list of weights (and tanks with free surface) gives the displacement,
the centre of gravity, the equilibrium draft and trim, GM corrected for free surface and the heel from TCG.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.mechanics import units
from engine.domains.engineering.naval import NavalError
from engine.domains.engineering.naval.hull import Hull
from engine.domains.engineering.naval.hydrostatics import (EPS, equilibrium, hydrostatics, local_drafts, rotated_bounds, sections,
                                       weights)

IMO_CRITERIA = (
    ("area 0-30 deg >= 0.055 m·rad", "area_0_30", 0.055),
    ("area 0-40 deg (or downflooding) >= 0.090 m·rad", "area_0_40", 0.090),
    ("area 30-40 deg (or downflooding) >= 0.030 m·rad", "area_30_40", 0.030),
    ("GZ >= 0.20 m at an angle >= 30 deg", "gz_30", 0.20),
    ("maximum GZ at an angle >= 25 deg", "angle_max", 25.0),
    ("initial GM >= 0.15 m", "gm0", 0.15),
)
MARGIN_LINE = 0.076


def _heeled(hull: Hull, angle: float, height: float, trim: float,
            segment_factor: np.ndarray | None = None) -> tuple[float, float, float]:
    """(volume, y_B, z_B) in the BODY frame of the hull heeled by angle with the water plane at `height`."""
    s, c = math.sin(angle), math.cos(angle)
    cuts = height - trim * (hull.x - hull.midship) / hull.length * c
    parts = sections(hull, -s, c, cuts)
    w = weights(hull.x, segment_factor)
    volume = float(w @ parts["area"])
    if volume <= EPS:
        return 0.0, 0.0, 0.0
    return volume, float(w @ parts["my"]) / volume, float(w @ parts["mz"]) / volume


def heeled_waterline(hull: Hull, angle: float, volume: float, trim: float,
                     segment_factor: np.ndarray | None = None) -> tuple[float, float, float]:
    """Height of the heeled water plane displacing `volume` (bisection) and the centre of buoyancy (body frame)."""
    low, high = rotated_bounds(hull, angle)
    margin = abs(trim) + 1e-6
    low, high = low - margin, high + margin
    if _heeled(hull, angle, high, trim, segment_factor)[0] < volume:
        raise NavalError(f"at {math.degrees(angle):.0f} deg the hull cannot float: not enough volume")
    for _ in range(70):
        middle = (low + high) / 2
        if _heeled(hull, angle, middle, trim, segment_factor)[0] < volume:
            low = middle
        else:
            high = middle
        if high - low < 1e-8:
            break
    height = (low + high) / 2
    _, yb, zb = _heeled(hull, angle, height, trim, segment_factor)
    return height, yb, zb


def gz_curve(hull: Hull, displacement_kg: float, lcg: float, kg: float, tcg: float = 0.0, rho: float = 1025.0,
             angles_deg: Sequence[float] | None = None, segment_factor: np.ndarray | None = None) -> dict:
    volume = displacement_kg / rho
    upright = equilibrium(hull, displacement_kg, lcg, rho, segment_factor)
    trim = upright["trim_m"]
    data = hydrostatics(hull, upright["draft_mid_m"], trim, rho, segment_factor)
    gm = data["KMt_m"] - kg
    angles = list(angles_deg) if angles_deg is not None else list(range(0, 91, 5))
    if any(not 0 <= a <= 180 for a in angles):
        raise NavalError("heel angles between 0 and 180 degrees")
    angles = sorted(set(float(a) for a in angles) | {0.0})
    rows = []
    for angle in angles:
        phi = math.radians(angle)
        _, yb, zb = heeled_waterline(hull, phi, volume, trim, segment_factor)
        y_b = yb * math.cos(phi) + zb * math.sin(phi)
        y_g = tcg * math.cos(phi) + kg * math.sin(phi)
        rows.append({"heel_deg": angle, "GZ_m": y_b - y_g})
    small = math.radians(1.0)
    _, yb, zb = heeled_waterline(hull, small, volume, trim, segment_factor)
    slope = ((yb * math.cos(small) + zb * math.sin(small)) - (tcg * math.cos(small) + kg * math.sin(small))
             - rows[0]["GZ_m"]) / small
    result = {"displacement_t": displacement_kg / 1000, "KG_m": kg, "LCG_m": lcg, "TCG_m": tcg,
              "draft_mid_m": upright["draft_mid_m"], "trim_m": trim, "KMt_m": data["KMt_m"], "GM0_m": gm,
              "curve": rows,
              "check": {"method": "initial slope of the GZ curve (1 deg) equals GM", "slope_m_per_rad": slope,
                        "agrees": bool(abs(slope - gm) <= max(0.03 * abs(gm), 0.005))},
              "note": "fixed trim (the upright equilibrium trim); the hull is watertight up to its top waterline"}
    result.update(curve_properties(rows, gm))
    if gm <= 0:
        result["warnings"] = [f"GM = {gm:.3g} m: the vessel is UNSTABLE upright (it will loll or capsize)"]
    return result


def _interp_curve(rows: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    angles = np.array([r["heel_deg"] for r in rows])
    values = np.array([r["GZ_m"] for r in rows])
    fine = np.arange(0, angles.max() + 1e-9, 0.25)
    return fine, np.interp(fine, angles, values)


def _area(fine: np.ndarray, values: np.ndarray, start: float, end: float) -> float:
    mask = (fine >= start - 1e-9) & (fine <= end + 1e-9)
    if mask.sum() < 2:
        return 0.0
    return float(np.trapezoid(values[mask], np.radians(fine[mask])))


def curve_properties(rows: list[dict], gm: float) -> dict:
    fine, values = _interp_curve(rows)
    peak = int(np.argmax(values))
    out: dict[str, Any] = {"GZ_max_m": float(values[peak]), "angle_GZ_max_deg": float(fine[peak])}
    after = np.nonzero(values[peak:] <= 0)[0]
    if after.size and peak + after[0] > 0:
        k = peak + after[0]
        x0, x1, y0, y1 = fine[k - 1], fine[k], values[k - 1], values[k]
        out["angle_vanishing_stability_deg"] = float(x0 + (x1 - x0) * y0 / (y0 - y1)) if y0 != y1 else float(x1)
    else:
        out["angle_vanishing_stability_deg"] = f"beyond {fine.max():g} deg (not reached in the computed range)"
    out["area_0_30_m_rad"] = _area(fine, values, 0, 30)
    out["area_0_40_m_rad"] = _area(fine, values, 0, 40)
    return out


def imo_check(curve: dict, downflooding_deg: float | None = None) -> dict:
    """IMO 2008 IS Code, Part A, 2.2 (general intact stability criteria for cargo and passenger ships)."""
    fine, values = _interp_curve(curve["curve"])
    if fine.max() < 40:
        raise NavalError("the IMO criteria need the GZ curve up to at least 40 degrees")
    limit = min(40.0, downflooding_deg) if downflooding_deg else 40.0
    measured = {
        "area_0_30": _area(fine, values, 0, 30),
        "area_0_40": _area(fine, values, 0, limit),
        "area_30_40": _area(fine, values, 30, limit) if limit > 30 else 0.0,
        "gz_30": float(values[fine >= 30].max()),
        "angle_max": float(fine[int(np.argmax(values))]),
        "gm0": float(curve["GM0_m"]),
    }
    results = []
    for label, key, required in IMO_CRITERIA:
        results.append({"criterion": label, "value": measured[key], "required": required,
                        "passes": bool(measured[key] >= required - 1e-12)})
    return {"standard": "IMO 2008 Intact Stability Code, Part A 2.2 (MSC.267(85)); the weather criterion (2.3) "
                        "is not computed here",
            "downflooding_angle_deg": downflooding_deg, "criteria": results,
            "all_pass": all(r["passes"] for r in results)}


# --------------------------------------------------------------------------- #
# Loading conditions and free surface
# --------------------------------------------------------------------------- #

def free_surface_moment(tank: dict) -> dict:
    """Free-surface moment of a slack rectangular tank: rho * l * b^3 / 12 (t·m), or rho * i_t when given."""
    rho = units.q(tank.get("density", "1025 kg/m3"), "density", "tank density")
    if tank.get("inertia") is not None:
        inertia = units.q(tank["inertia"], "second_moment", "tank i_t")
    else:
        length = units.q(tank.get("length"), "length", "tank length")
        breadth = units.q(tank.get("breadth"), "length", "tank breadth")
        inertia = length * breadth ** 3 / 12
    return {"name": str(tank.get("name") or "tank"), "i_t_m4": inertia, "FSM_t_m": rho * inertia / 1000}


def loading(items: Sequence[dict]) -> dict:
    """Weights table -> total mass, LCG, VCG (KG), TCG and the sum of the free-surface moments."""
    if not items:
        raise NavalError("give the weights: [{name, mass, lcg, vcg, tcg?, tank?}]")
    rows, total, mx, mz, my, fsm = [], 0.0, 0.0, 0.0, 0.0, 0.0
    for item in items:
        mass = units.q(item.get("mass"), "mass", f"{item.get('name') or 'item'} mass")
        x = units.q(item.get("lcg", 0), "length", "lcg")
        z = units.q(item.get("vcg", 0), "length", "vcg")
        y = units.q(item.get("tcg", 0), "length", "tcg")
        total += mass
        mx, mz, my = mx + mass * x, mz + mass * z, my + mass * y
        row = {"name": str(item.get("name") or ""), "mass_t": mass / 1000, "lcg_m": x, "vcg_m": z, "tcg_m": y}
        if isinstance(item.get("tank"), dict) and item["tank"].get("slack", True):
            surface = free_surface_moment(item["tank"])
            fsm += surface["FSM_t_m"]
            row["FSM_t_m"] = surface["FSM_t_m"]
        rows.append(row)
    if total <= 0:
        raise NavalError("the total mass must be positive")
    return {"items": rows, "mass_kg": total, "displacement_t": total / 1000, "LCG_m": mx / total,
            "KG_m": mz / total, "TCG_m": my / total, "FSM_t_m": fsm, "free_surface_GG_m": fsm / (total / 1000)}


def loading_condition(hull: Hull, items: Sequence[dict], rho: float = 1025.0, gz: bool = True,
                      downflooding_deg: float | None = None) -> dict:
    weights_ = loading(items)
    kg_fluid = weights_["KG_m"] + weights_["free_surface_GG_m"]
    upright = equilibrium(hull, weights_["mass_kg"], weights_["LCG_m"], rho)
    data = hydrostatics(hull, upright["draft_mid_m"], upright["trim_m"], rho)
    gm_fluid = data["KMt_m"] - kg_fluid
    out = {"weights": weights_, "KG_fluid_m": kg_fluid, "equilibrium": upright, "KMt_m": data["KMt_m"],
           "GM_solid_m": data["KMt_m"] - weights_["KG_m"], "GM_fluid_m": gm_fluid}
    if gm_fluid > 0 and weights_["TCG_m"]:
        out["heel_from_TCG_deg"] = math.degrees(math.atan(weights_["TCG_m"] / gm_fluid))
        out["note_heel"] = "small-angle heel tan(phi) = TCG / GM; see the GZ curve for larger angles"
    freeboard = hull.depth - local_drafts(hull, upright["draft_mid_m"], upright["trim_m"])
    out["minimum_freeboard_m"] = float(freeboard.min())
    warnings = []
    if gm_fluid <= 0:
        warnings.append(f"GM (fluid) = {gm_fluid:.3g} m: UNSTABLE")
    if out["minimum_freeboard_m"] <= 0:
        warnings.append("the deck edge is under water at some station")
    if gz:
        curve = gz_curve(hull, weights_["mass_kg"], weights_["LCG_m"], kg_fluid, weights_["TCG_m"], rho)
        out["gz"] = curve
        try:
            out["imo"] = imo_check(curve, downflooding_deg)
        except NavalError as exc:
            out["imo"] = str(exc)
    if warnings:
        out["warnings"] = warnings
    return out


# --------------------------------------------------------------------------- #
# Damage (lost buoyancy)
# --------------------------------------------------------------------------- #

def damage(hull: Hull, displacement_kg: float, lcg: float, kg: float, compartments: Sequence[dict],
           rho: float = 1025.0, gz: bool = False) -> dict:
    if not compartments:
        raise NavalError("give the flooded compartments: [{from, to, permeability}]")
    spans = []
    for item in compartments:
        start = units.q(item.get("from"), "length", "compartment from")
        end = units.q(item.get("to"), "length", "compartment to")
        mu = float(item.get("permeability", 0.95))
        if not 0 < mu <= 1:
            raise NavalError("permeability between 0 and 1 (0.95 for accommodation and void spaces, 0.85 "
                             "machinery, 0.60-0.70 stores: SOLAS values)")
        if not hull.x[0] <= start < end <= hull.x[-1]:
            raise NavalError(f"compartment {start:g}-{end:g} m outside the hull ({hull.x[0]:g}-{hull.x[-1]:g} m)")
        spans.append((start, end, mu))
    refined = hull.with_stations([v for s in spans for v in s[:2]])
    middles = (refined.x[:-1] + refined.x[1:]) / 2
    factor = np.ones(middles.size)
    for start, end, mu in spans:
        factor[(middles > start) & (middles < end)] *= 1 - mu
    intact = equilibrium(refined, displacement_kg, lcg, rho)
    intact_data = hydrostatics(refined, intact["draft_mid_m"], intact["trim_m"], rho)
    try:
        flooded = equilibrium(refined, displacement_kg, lcg, rho, factor)
    except NavalError as exc:
        return {"method": "lost buoyancy", "compartments": [{"from_m": s, "to_m": e, "permeability": m}
                                                            for s, e, m in spans],
                "intact": {"draft_mid_m": intact["draft_mid_m"], "trim_m": intact["trim_m"],
                           "GM_m": intact_data["KMt_m"] - kg},
                "damaged": {"survives": False, "reason": str(exc)},
                "warnings": ["the vessel does NOT survive this damage: no floating equilibrium with the deck above "
                             "water (it sinks or trims under)"]}
    flooded_data = hydrostatics(refined, flooded["draft_mid_m"], flooded["trim_m"], rho, factor)
    drafts = local_drafts(refined, flooded["draft_mid_m"], flooded["trim_m"])
    freeboard = refined.depth - drafts
    out = {"method": "lost buoyancy (the flooded compartments keep (1 - permeability) of their buoyancy and "
                     "waterplane); weight and LCG unchanged",
           "compartments": [{"from_m": s, "to_m": e, "permeability": m} for s, e, m in spans],
           "intact": {"draft_mid_m": intact["draft_mid_m"], "trim_m": intact["trim_m"],
                      "GM_m": intact_data["KMt_m"] - kg},
           "damaged": {"draft_mid_m": flooded["draft_mid_m"], "trim_m": flooded["trim_m"],
                       "draft_aft_m": flooded["draft_aft_m"], "draft_fwd_m": flooded["draft_fwd_m"],
                       "KB_m": flooded_data["KB_m"], "BMt_m": flooded_data["BMt_m"],
                       "GM_m": flooded_data["KMt_m"] - kg, "minimum_freeboard_m": float(freeboard.min())},
           "margin_line_m_below_deck": MARGIN_LINE}
    warnings = []
    if freeboard.min() < MARGIN_LINE:
        warnings.append("the margin line (76 mm below the deck) is immersed: the vessel does not survive this "
                        "damage by the floodable-length criterion")
    if out["damaged"]["GM_m"] <= 0:
        warnings.append("negative GM after damage: the vessel capsizes")
    if gz and out["damaged"]["GM_m"] > 0:
        out["damaged"]["gz"] = gz_curve(refined, displacement_kg, lcg, kg, 0.0, rho, list(range(0, 61, 5)), factor)
    if warnings:
        out["warnings"] = warnings
    return out


def check_wall_sided(gm: float, bm: float, angle_deg: float) -> float:
    """GZ of a wall-sided hull: sin(phi) (GM + BM tan^2(phi) / 2) (exact for a box until the deck edge immerses or
    the bilge emerges)."""
    phi = math.radians(angle_deg)
    return math.sin(phi) * (gm + bm * math.tan(phi) ** 2 / 2)
