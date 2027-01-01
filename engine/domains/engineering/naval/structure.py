"""
Hull structure: plating and stiffeners by plate and beam theory, composite laminates by classical laminate theory.

  plate       thickness of a rectangular panel under uniform pressure: t = b sqrt(beta p / sigma_d), beta from
              Roark's tables (clamped edges: the maximum stress at the middle of the long edge; simply supported:
              at the centre), interpolated on the aspect ratio. ISO 12215-5 uses the same plate equation with its
              own design pressures, allowable stresses and curvature / aspect factors: the DESIGN PRESSURE and the
              DESIGN STRESS come from the standard or the class rules (and the user), never from this module.
  stiffener   required section modulus and web shear area of a stiffener under a pressure strip (span, spacing,
              clamped or simply supported ends); the section modulus of a real profile with its attached plating
              comes from mech_compute section.
  ply         unidirectional ply properties from fibre and resin by the rule of mixtures (E1, nu12) and the inverse
              rule (E2, G12; a lower bound), thickness from the fibre areal weight and fibre volume fraction,
              laminate mass per square metre
  laminate    ABD matrix of a stack of plies [angle, thickness, ply properties], effective in-plane moduli of the
              laminate, and under loads (N, M) the mid-plane strains / curvatures and the ply stresses in the
              material axes with the maximum-stress and Tsai-Wu failure indices when strengths are given

Typical fibre / resin values (FIBRES, RESINS) are textbook figures for first estimates: the supplier's data sheets
and coupon tests prevail.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.mechanics import units
from engine.domains.engineering.naval import NavalError

# Roark (Formulas for Stress and Strain), rectangular plates under uniform pressure: sigma_max = beta p b^2 / t^2
ROARK_CLAMPED = ((1.0, 0.3078), (1.2, 0.3834), (1.4, 0.4356), (1.6, 0.4680), (1.8, 0.4872), (2.0, 0.4974),
                 (1e9, 0.5000))
ROARK_SIMPLE = ((1.0, 0.2874), (1.2, 0.3762), (1.4, 0.4530), (1.6, 0.5172), (1.8, 0.5688), (2.0, 0.6102),
                (3.0, 0.7134), (4.0, 0.7410), (5.0, 0.7476), (1e9, 0.7500))

# typical properties: E (GPa), E2 (GPa, transverse of the fibre), G (GPa), nu, density (kg/m³)
FIBRES = {
    "e-glass": {"E": 72.0, "E2": 72.0, "G": 30.0, "nu": 0.22, "density": 2560},
    "s-glass": {"E": 86.0, "E2": 86.0, "G": 35.0, "nu": 0.22, "density": 2490},
    "carbon": {"E": 230.0, "E2": 15.0, "G": 27.0, "nu": 0.20, "density": 1780},
    "aramid": {"E": 124.0, "E2": 5.4, "G": 2.9, "nu": 0.36, "density": 1440},
    "basalt": {"E": 89.0, "E2": 89.0, "G": 36.0, "nu": 0.24, "density": 2650},
    "flax": {"E": 50.0, "E2": 8.0, "G": 2.5, "nu": 0.30, "density": 1450},
}
RESINS = {
    "polyester": {"E": 3.2, "G": 1.2, "nu": 0.36, "density": 1200},
    "vinylester": {"E": 3.4, "G": 1.25, "nu": 0.35, "density": 1120},
    "epoxy": {"E": 3.2, "G": 1.2, "nu": 0.35, "density": 1160},
}


def roark_beta(aspect: float, edges: str = "clamped") -> float:
    table = ROARK_CLAMPED if edges.startswith("clamp") or edges == "fixed" else ROARK_SIMPLE
    ratios = [r for r, _ in table]
    betas = [b for _, b in table]
    if aspect < 1:
        aspect = 1 / aspect
    if aspect >= ratios[-2]:
        # beyond the last tabulated ratio: towards the long-plate limit
        last_r, last_b = ratios[-2], betas[-2]
        return last_b + (betas[-1] - last_b) * (1 - last_r / aspect)
    return float(np.interp(aspect, ratios[:-1], betas[:-1]))


def plate(pressure: Any, short_side: Any, long_side: Any, design_stress: Any, edges: str = "clamped",
          thickness: Any = None) -> dict:
    p = units.q(pressure, "stress", "design pressure")
    b = units.q(short_side, "length", "panel short side")
    a = units.q(long_side, "length", "panel long side")
    sigma = units.q(design_stress, "stress", "design stress")
    if b > a:
        a, b = b, a
    if p <= 0 or sigma <= 0:
        raise NavalError("pressure and design stress must be positive")
    beta = roark_beta(a / b, edges)
    t = b * math.sqrt(beta * p / sigma)
    out: dict[str, Any] = {"aspect_ratio": a / b, "edges": edges, "beta_roark": beta,
                           "required_thickness_mm": t * 1e3,
                           "check": {"method": "stress back-computed from the thickness", "agrees":
                                     bool(abs(beta * p * b ** 2 / t ** 2 - sigma) < 1e-6 * sigma)},
                           "note": "small-deflection plate theory; the design pressure and allowable stress must "
                                   "come from ISO 12215-5 or the class rules"}
    if thickness is not None:
        given = units.q(thickness, "length", "thickness")
        stress = beta * p * b ** 2 / given ** 2
        out["stress_at_given_thickness_MPa"] = stress / 1e6
        out["utilisation"] = stress / sigma
        if stress > sigma:
            out["warnings"] = [f"the {given * 1e3:g} mm plate is OVERSTRESSED ({stress / sigma:.2f} x the design "
                               "stress)"]
    return out


def stiffener(pressure: Any, spacing: Any, span: Any, design_stress: Any, design_shear: Any = None,
              ends: str = "clamped") -> dict:
    p = units.q(pressure, "stress", "design pressure")
    s = units.q(spacing, "length", "stiffener spacing")
    span_m = units.q(span, "length", "span")
    sigma = units.q(design_stress, "stress", "design stress")
    q = p * s
    clamped = ends.startswith("clamp") or ends == "fixed"
    moment = q * span_m ** 2 / (12 if clamped else 8)
    shear = q * span_m / 2
    out: dict[str, Any] = {"line_load_kN_m": q / 1e3, "max_moment_kNm": moment / 1e3, "max_shear_kN": shear / 1e3,
                           "required_section_modulus_cm3": moment / sigma * 1e6, "ends": ends,
                           "note": "beam theory, uniform pressure on the strip of plating the stiffener carries; "
                                   "the section modulus includes the effective plating (mech_compute section)"}
    if design_shear is not None:
        tau = units.q(design_shear, "stress", "design shear stress")
        out["required_web_area_cm2"] = shear / tau * 1e4
    return out


def ply(fibre: str = "e-glass", resin: str = "polyester", fibre_volume: float | None = None,
        fibre_weight: Any = None, fibre_mass_fraction: float | None = None, layers: int = 1) -> dict:
    f = FIBRES.get(str(fibre).lower())
    m = RESINS.get(str(resin).lower())
    if f is None or m is None:
        raise NavalError(f"fibre one of {', '.join(FIBRES)}; resin one of {', '.join(RESINS)}")
    if fibre_volume is None and fibre_mass_fraction is not None:
        wf = float(fibre_mass_fraction)
        fibre_volume = (wf / f["density"]) / (wf / f["density"] + (1 - wf) / m["density"])
    if fibre_volume is None:
        raise NavalError("give fibre_volume (Vf, e.g. 0.30 hand lay-up, 0.50 infusion) or fibre_mass_fraction")
    vf = float(fibre_volume)
    if not 0.05 <= vf <= 0.75:
        raise NavalError("fibre volume fraction between 0.05 and 0.75")
    vm = 1 - vf
    e1 = f["E"] * vf + m["E"] * vm
    e2 = 1 / (vf / f["E2"] + vm / m["E"])
    g12 = 1 / (vf / f["G"] + vm / m["G"])
    nu12 = f["nu"] * vf + m["nu"] * vm
    density = f["density"] * vf + m["density"] * vm
    out: dict[str, Any] = {"fibre": fibre, "resin": resin, "Vf": vf,
                           "fibre_mass_fraction": vf * f["density"] / density,
                           "E1_GPa": e1, "E2_GPa": e2, "G12_GPa": g12, "nu12": nu12, "density_kg_m3": density,
                           "note": "rule of mixtures (E1, nu12) and inverse rule (E2, G12: lower bound); typical "
                                   "constituent values, supplier data and tests prevail"}
    if fibre_weight is not None:
        weight = units.parse(fibre_weight)
        grams = weight[0] / 1000 if weight[1].replace(" ", "").lower() in ("g/m2", "g/m²", "gsm", "") else None
        if grams is None:
            raise NavalError("fibre_weight in g/m2 (e.g. '600 g/m2')")
        thickness = grams / (f["density"] * vf)
        out.update({"ply_thickness_mm": thickness * 1e3, "layers": int(layers),
                    "laminate_thickness_mm": thickness * 1e3 * layers,
                    "laminate_mass_kg_m2": grams * layers / (vf * f["density"] / density),
                    "resin_mass_kg_m2": grams * layers * (1 / (vf * f["density"] / density) - 1)})
    return out


def _q_matrix(e1: float, e2: float, g12: float, nu12: float) -> np.ndarray:
    nu21 = nu12 * e2 / e1
    d = 1 - nu12 * nu21
    return np.array([[e1 / d, nu12 * e2 / d, 0], [nu12 * e2 / d, e2 / d, 0], [0, 0, g12]])


def _transform(angle_deg: float) -> np.ndarray:
    """Stress transformation from laminate (x, y) to material (1, 2) axes, engineering shear."""
    c, s = math.cos(math.radians(angle_deg)), math.sin(math.radians(angle_deg))
    return np.array([[c * c, s * s, 2 * c * s], [s * s, c * c, -2 * c * s], [-c * s, c * s, c * c - s * s]])


def _qbar(q: np.ndarray, angle_deg: float) -> np.ndarray:
    t = _transform(angle_deg)
    r = np.diag([1, 1, 2])
    return np.linalg.inv(t) @ q @ r @ t @ np.linalg.inv(r)


def laminate(plies: Sequence[dict], loads: dict | None = None) -> dict:
    """plies: [{angle (deg), thickness, E1, E2, G12, nu12 (moduli with units or GPa numbers), strengths?
    {Xt, Xc, Yt, Yc, S}}] from the bottom face up. loads: {Nx, Ny, Nxy (N/m), Mx, My, Mxy (N·m/m)}."""
    if not plies:
        raise NavalError("give the plies [{angle, thickness, E1, E2, G12, nu12}]")

    def modulus(value: Any, name: str) -> float:
        return float(value) * 1e9 if isinstance(value, (int, float)) else units.q(value, "stress", name)

    layers = []
    for item in plies:
        t = units.q(item.get("thickness"), "length", "ply thickness")
        q = _q_matrix(modulus(item["E1"], "E1"), modulus(item["E2"], "E2"), modulus(item["G12"], "G12"),
                      float(item["nu12"]))
        layers.append((float(item.get("angle", 0)), t, q, item.get("strengths")))
    total = sum(t for _, t, _, _ in layers)
    z = -total / 2
    A, B, D = np.zeros((3, 3)), np.zeros((3, 3)), np.zeros((3, 3))
    bounds = []
    for angle, t, q, _ in layers:
        qb = _qbar(q, angle)
        z0, z1 = z, z + t
        A += qb * (z1 - z0)
        B += qb * (z1 ** 2 - z0 ** 2) / 2
        D += qb * (z1 ** 3 - z0 ** 3) / 3
        bounds.append((z0, z1, qb))
        z = z1
    abd = np.block([[A, B], [B, D]])
    a_inv = np.linalg.inv(A)
    out: dict[str, Any] = {
        "thickness_mm": total * 1e3, "plies": len(layers),
        "A_N_per_m": A.tolist(), "B_N": B.tolist(), "D_N_m": D.tolist(),
        "Ex_GPa": 1 / (a_inv[0, 0] * total) / 1e9, "Ey_GPa": 1 / (a_inv[1, 1] * total) / 1e9,
        "Gxy_GPa": 1 / (a_inv[2, 2] * total) / 1e9, "nuxy": -a_inv[0, 1] / a_inv[0, 0],
        "symmetric": bool(np.allclose(B, 0, atol=1e-6 * max(1.0, np.abs(A).max()) * total)),
        "note": "classical laminate theory (Kirchhoff plates, perfect bonding); effective moduli from A^-1",
    }
    if not out["symmetric"]:
        out["warnings"] = ["unsymmetric laminate: bending-extension coupling (B != 0), it warps when cured or "
                           "loaded in plane"]
    if loads:
        vector = np.array([units.q(loads.get(k, 0), "linear_load", k) for k in ("Nx", "Ny", "Nxy")]
                          + [units.q(loads.get(k, 0), "force", k) for k in ("Mx", "My", "Mxy")])
        strains = np.linalg.solve(abd, vector)
        eps0, kappa = strains[:3], strains[3:]
        rows, worst = [], 0.0
        for index, ((angle, _, q, strengths), (z0, z1, qb)) in enumerate(zip(layers, bounds)):
            for position, zz in (("bottom", z0), ("top", z1)):
                eps = eps0 + zz * kappa
                stress_xy = qb @ eps
                stress_12 = _transform(angle) @ stress_xy
                row = {"ply": index + 1, "angle": angle, "face": position,
                       "sigma1_MPa": stress_12[0] / 1e6, "sigma2_MPa": stress_12[1] / 1e6,
                       "tau12_MPa": stress_12[2] / 1e6}
                if isinstance(strengths, dict):
                    xt, xc, yt, yc, s = (units.q(strengths[k], "stress", k) for k in ("Xt", "Xc", "Yt", "Yc", "S"))
                    s1, s2, t12 = stress_12
                    max_stress = max(s1 / xt if s1 >= 0 else -s1 / xc, s2 / yt if s2 >= 0 else -s2 / yc,
                                     abs(t12) / s)
                    f1, f2 = 1 / xt - 1 / xc, 1 / yt - 1 / yc
                    f11, f22, f66 = 1 / (xt * xc), 1 / (yt * yc), 1 / s ** 2
                    f12 = -0.5 * math.sqrt(f11 * f22)
                    tsai_wu = f1 * s1 + f2 * s2 + f11 * s1 ** 2 + f22 * s2 ** 2 + f66 * t12 ** 2 + 2 * f12 * s1 * s2
                    row.update({"max_stress_index": max_stress, "tsai_wu_index": tsai_wu})
                    worst = max(worst, max_stress, tsai_wu)
                rows.append(row)
        out.update({"midplane_strain": eps0.tolist(), "curvature_1_per_m": kappa.tolist(), "ply_stresses": rows})
        if worst:
            out["worst_failure_index"] = worst
            if worst >= 1:
                out.setdefault("warnings", []).append(f"first-ply FAILURE predicted (index {worst:.2f} >= 1)")
    return out
