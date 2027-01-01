"""Slope stability on circular slip surfaces (Bishop, Fellenius) and the capacity of a single pile."""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.core.checks import unverified_check
from engine.domains.engineering.architecture import PROFESSIONAL_NOTE, ArchitectureError
from engine.domains.engineering.architecture.inputs import deg, fraction, unit_weight
from engine.domains.engineering.mechanics.units import q

from engine.domains.engineering.architecture.geotech.foundations import GAMMA_W, _n_factors


XI = {1: (1.70, 1.70), 2: (1.65, 1.55), 3: (1.60, 1.48), 4: (1.55, 1.42), 5: (1.50, 1.34), 7: (1.45, 1.28),
      10: (1.40, 1.21)}                           # NTC Tab. 6.4.IV: verticals -> (ξ3, ξ4)
PILE_R3 = {"driven": (1.15, 1.15), "bored": (1.35, 1.15), "cfa": (1.30, 1.15)}   # (base, shaft), Tab. 6.4.II
def _ground(profile: np.ndarray, x: np.ndarray) -> np.ndarray:
    return np.interp(x, profile[:, 0], profile[:, 1])


def _circle_fs(profile: np.ndarray, xc: float, yc: float, r: float, c: float, tphi: float, g: float, ru: float,
               kh: float, kv: float, slices: int = 30) -> tuple[float, float] | None:
    """(Bishop FS, Fellenius FS) of one circle, None when the circle does not cut a sliding mass."""
    xs = np.linspace(max(xc - r, profile[0, 0]), min(xc + r, profile[-1, 0]), 300)
    under = yc - np.sqrt(np.maximum(r * r - (xs - xc) ** 2, 0))
    inside = under < _ground(profile, xs) - 1e-6
    if inside.sum() < 3:
        return None
    index = np.flatnonzero(inside)
    runs = np.split(index, np.flatnonzero(np.diff(index) > 1) + 1)
    run = max(runs, key=len)
    if run[0] == 0 or run[-1] == len(xs) - 1:
        return None                                   # exits through the ends of the profile
    x0, x1 = xs[run[0]], xs[run[-1]]
    edges = np.linspace(x0, x1, slices + 1)
    xm = (edges[:-1] + edges[1:]) / 2
    b = np.diff(edges)
    yb = yc - np.sqrt(np.maximum(r * r - (xm - xc) ** 2, 0))
    h = np.maximum(_ground(profile, xm) - yb, 0)
    w = g * h * b
    sin_a = np.clip((xm - xc) / r, -0.999, 0.999)
    driving_raw = (w * (1 - kv) * sin_a).sum()
    if abs(driving_raw) < 1e-9:
        return None
    if driving_raw < 0:                              # the slope faces the other way: mirror the angles
        sin_a = -sin_a
    cos_a = np.sqrt(1 - sin_a ** 2)
    u = ru * g * h
    driving = (w * (1 - kv) * sin_a).sum() + (kh * w * (yc - (yb + h / 2)) / r).sum()
    if driving <= 0:
        return None
    fell = (c * b / cos_a + np.maximum(w * (1 - kv) * cos_a - u * b / cos_a, 0) * tphi).sum() / driving
    fs = max(fell, 0.1)
    for _ in range(60):
        m_a = cos_a * (1 + sin_a / cos_a * tphi / fs)
        if (m_a <= 0.2).any():
            return None
        new = ((c * b + np.maximum(w * (1 - kv) - u * b, 0) * tphi) / m_a).sum() / driving
        if abs(new - fs) < 1e-6:
            fs = new
            break
        fs = new
    return fs, fell


def slope_stability(profile: Sequence[Sequence[Any]], phi: Any, c: Any = "0 kPa", gamma: Any = 19, ru: Any = 0,
                    kh: float = 0.0, kv: float = 0.0, depth_below_toe: Any = None, grid: int = 18) -> dict:
    """
    Homogeneous slope with the ground profile [[x, y], ...] in metres (left to right); circular slip surfaces by
    grid search (centres above the slope, circles through the toe region and tangent to deeper levels).
    """
    pts = np.asarray([[q(x, "length", "x"), q(y, "length", "y")] for x, y in profile], dtype=float)
    if len(pts) < 2 or (np.diff(pts[:, 0]) <= 0).any():
        raise ArchitectureError("profile: at least two points with increasing x")
    f = deg(phi, "phi")
    coh = q(c, "stress", "c'")
    g = unit_weight(gamma, "gamma")
    r_u = fraction(ru, "ru") if ru else 0.0
    y_lo, y_hi = pts[:, 1].min(), pts[:, 1].max()
    height = y_hi - y_lo
    if height <= 0:
        raise ArchitectureError("the profile is flat")
    depth = q(depth_below_toe, "length", "depth below toe") if depth_below_toe is not None else 0.5 * height
    x_lo, x_hi = pts[0, 0], pts[-1, 0]
    span = x_hi - x_lo

    def search(cc: float, tphi: float) -> dict | None:
        best = None
        for xc in np.linspace(x_lo + 0.05 * span, x_hi - 0.05 * span, grid):
            for yc in np.linspace(y_hi + 0.1 * height, y_hi + 2.5 * height, grid):
                for level in np.linspace(y_lo - depth, y_hi - 0.2 * height, 8):
                    r = yc - level
                    if r <= 0:
                        continue
                    res = _circle_fs(pts, xc, yc, r, cc, tphi, g, r_u, kh, kv)
                    if res and (best is None or res[0] < best["FS_Bishop"]):
                        best = {"FS_Bishop": res[0], "FS_Fellenius": res[1], "centre_m": [xc, yc], "radius_m": r}
        return best

    tan_phi = math.tan(math.radians(f))
    critical = search(coh, tan_phi)
    if critical is None:
        raise ArchitectureError("no slip circle found: check the profile (x increasing, the slope inside it)")
    design = search(coh / 1.25, tan_phi / 1.25)
    out: dict[str, Any] = {"critical_circle": critical, "FS_min": critical["FS_Bishop"],
                           "design_M2": {"FS": design["FS_Bishop"] if design else None, "gamma_R": 1.1,
                                         "verified": bool(design and design["FS_Bishop"] >= 1.1),
                                         "factors": "c'/1.25, tanφ'/1.25 (M2), A2 = 1 on the weights"},
                           "check": {"method": "Fellenius (ordinary slices) <= Bishop on the critical circle",
                                     "agrees": bool(critical["FS_Fellenius"] <= critical["FS_Bishop"] * 1.02)}}
    slope = np.max(np.abs(np.diff(pts[:, 1]) / np.diff(pts[:, 0])))
    if coh == 0 and r_u == 0 and not kh:
        out["infinite_slope_FS"] = tan_phi / slope
    warnings = []
    if critical["FS_Bishop"] < 1:
        warnings.append("FS < 1: the slope is unstable in these conditions")
    if design and design["FS_Bishop"] < 1.1:
        warnings.append("NTC check NOT verified: FS with M2 parameters < γR = 1.1 (§6.8.2)")
    if warnings:
        out["warnings"] = warnings
    out["norm"] = ("Bishop simplified method, grid search; NTC 2018 §6.8.2 (Approach 1 Comb. 2 A2+M2+R2, γR = 1.1), "
                   "§7.11.3.5 pseudo-static kh / kv")
    out["notes"] = ["homogeneous soil, circular surfaces only: layered soils, non-circular surfaces and water "
                    "tables need a slope program", PROFESSIONAL_NOTE]
    return out


def pile_capacity(diameter: Any, length: Any, layers: Sequence[dict], pile_type: str = "bored",
                  water_depth: Any = None, verticals: int = 1, K: float | None = None,
                  delta_ratio: float | None = None, base_limit_kPa: float | None = None) -> dict:
    """
    Axial compression capacity of a single pile: layers from ground level [{thickness, soil: clay | sand, cu | phi,
    gamma}]; NTC Rc,k = Rc,cal / ξ (one value from calculation: min of the mean / ξ3 and the min / ξ4), Rc,d with R3.
    """
    if pile_type not in PILE_R3:
        raise ArchitectureError(f"pile_type: one of {', '.join(PILE_R3)}")
    dia, lp = q(diameter, "length", "diameter"), q(length, "length", "length")
    dw = q(water_depth, "length", "water depth") if water_depth is not None else math.inf
    k_default, dr_default = (1.0, 0.75) if pile_type == "driven" else (0.7, 1.0)
    kk = K if K is not None else k_default
    ratio = delta_ratio if delta_ratio is not None else dr_default
    perimeter, area_b = math.pi * dia, math.pi * dia ** 2 / 4
    z, sigma, shaft, rows, base = 0.0, 0.0, 0.0, [], None
    for layer in layers:
        thick = q(layer.get("thickness"), "length", "thickness")
        g = unit_weight(layer.get("gamma", 19), "gamma")
        soil = str(layer.get("soil") or "").lower()
        if soil not in ("clay", "sand"):
            raise ArchitectureError("soil: clay or sand")
        top, bottom = z, min(z + thick, lp)
        if top >= lp:
            break
        parts = max(1, int(math.ceil((bottom - top) / 0.5)))
        dz = (bottom - top) / parts
        friction = 0.0
        for i in range(parts):
            mid = top + (i + 0.5) * dz
            above = max(0.0, min(mid, dw) - (top + i * dz))
            sv = sigma + g * above + (g - GAMMA_W) * (dz / 2 - above)
            if soil == "clay":
                cu = q(layer.get("cu"), "stress", "cu")
                if pile_type == "driven":
                    psi = cu / max(sv, 1.0)
                    alpha = min(0.5 * psi ** -0.5 if psi <= 1 else 0.5 * psi ** -0.25, 1.0)
                else:
                    alpha = 0.45
                fs = alpha * cu
            else:
                f = deg(layer.get("phi"), "phi")
                fs = kk * math.tan(math.radians(ratio * f)) * sv
            friction += fs * perimeter * dz
            seg_top = top + i * dz
            above_full = max(0.0, min(seg_top + dz, dw) - seg_top)
            sigma += g * above_full + (g - GAMMA_W) * (dz - above_full)
        shaft += friction
        rows.append({"from_m": top, "to_m": bottom, "soil": soil, "shaft_kN": friction / 1e3})
        z = top + thick
        if bottom >= lp - 1e-9:
            if soil == "clay":
                qb = 9 * q(layer.get("cu"), "stress", "cu")
                base = {"method": "qb = 9·cu", "qb_kPa": qb / 1e3}
            else:
                f = deg(layer.get("phi"), "phi")
                nq = _n_factors(f)["Nq"]
                qb = nq * sigma
                limit = (base_limit_kPa * 1e3) if base_limit_kPa else 50e3 * nq * math.tan(math.radians(f))
                base = {"method": "qb = Nq·σ'v (Nq of Reissner), limited to 50·Nq·tanφ kPa (Meyerhof) unless "
                                  "base_limit_kPa is given", "Nq": nq, "sigma_v_kPa": sigma / 1e3,
                        "qb_kPa": min(qb, limit) / 1e3}
                qb = min(qb, limit)
            base["Rb_kN"] = qb * area_b / 1e3
            break
    if base is None:
        raise ArchitectureError("the layers end above the pile tip: give layers down to the tip")
    rb, rs = base["Rb_kN"] * 1e3, shaft
    key = max(k for k in XI if k <= max(1, int(verticals)))
    xi3, xi4 = XI[key]
    xi = max(xi3, xi4)                               # one calculated profile: mean = min
    gb, gs = PILE_R3[pile_type]
    rd = rb / xi / gb + rs / xi / gs
    out = {"pile_type": pile_type, "diameter_m": dia, "length_m": lp, "shaft_by_layer": rows,
           "R_shaft_cal_kN": rs / 1e3, "base": base, "R_cal_kN": (rb + rs) / 1e3, "xi3": xi3, "xi4": xi4,
           "xi_used": xi, "gamma_base": gb, "gamma_shaft": gs, "R_c_d_kN": rd / 1e3,
           # the same formula evaluated twice: not a verification (load tests prevail, see the notes)
           "check": unverified_check("static pile formulas with NTC factors; no second method"),
           "parameters": {"K": kk, "delta_over_phi": ratio, "clay_alpha": "API (driven) / 0.45 (bored, Skempton)"},
           "norm": "NTC 2018 §6.4.3.1.1 (Tab. 6.4.II R3 factors, Tab. 6.4.IV ξ3 / ξ4 for "
                   f"{key} vertical{'s' if key > 1 else ''})",
           "notes": ["static formulas with textbook coefficients: load tests (NTC §6.4.3.7.2) prevail; group effects, "
                     "negative skin friction and settlements not included", PROFESSIONAL_NOTE]}
    return out
