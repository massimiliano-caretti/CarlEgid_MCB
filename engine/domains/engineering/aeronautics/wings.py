"""
Finite wings: planform geometry, Prandtl's lifting line, a vortex-lattice method and the AVL program's files.

  planform        area, aspect ratio, taper, mean aerodynamic chord and its position, sweep of any chord line
                  (check: the MAC integrated numerically)
  lifting_line    Prandtl's monoplane equation solved by collocation (odd Fourier terms, symmetric loading): CL,
                  induced drag, span efficiency, spanwise lift and local cl (where the stall starts), with twist and
                  any airfoil zero-lift angle / lift slope (check: Helmbold / DATCOM lift slope)
  vlm             horseshoe vortex lattice on the planar wing (bound vortex at the panel quarter chord, control
                  point at three quarters, Biot-Savart): CL, lift slope, aerodynamic centre (neutral point of the
                  wing alone), induced drag in the Trefftz plane; swept and tapered wings
  avl_input       an AVL geometry file (.avl) from surfaces and sections; avl_script / parse_avl for a run of the
                  user's AVL program (forces, stability derivatives, neutral point)
"""

from __future__ import annotations

import math
import re
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.aeronautics import AeroError, check
from engine.domains.engineering.mechanics.units import q, q_opt


def _plan(span: Any, root_chord: Any = None, tip_chord: Any = None, area: Any = None, aspect_ratio: float | None = None,
          taper: float | None = None) -> tuple[float, float, float]:
    """(span, root chord, tip chord) in m from the usual combinations."""
    b = q(span, "length", "span") if span is not None else None
    cr = q_opt(root_chord, "length", "root_chord")
    ct = q_opt(tip_chord, "length", "tip_chord")
    s = q_opt(area, "area", "area")
    if b is None and s is not None and aspect_ratio:
        b = math.sqrt(float(aspect_ratio) * s)
    if b is None or b <= 0:
        raise AeroError("give span (or area and aspect_ratio)")
    lam = float(taper) if taper is not None else (ct / cr if cr and ct is not None else 1.0)
    if cr is None:
        if s is None and aspect_ratio:
            s = b * b / float(aspect_ratio)
        if s is None:
            raise AeroError("give root_chord (and tip_chord or taper) or the area")
        cr = 2 * s / (b * (1 + lam))
    if ct is None:
        ct = lam * cr
    if cr <= 0 or ct < 0:
        raise AeroError("chords must be positive")
    return b, cr, ct


def planform(span: Any = None, root_chord: Any = None, tip_chord: Any = None, sweep_le_deg: float = 0.0,
             area: Any = None, aspect_ratio: float | None = None, taper: float | None = None) -> dict:
    b, cr, ct = _plan(span, root_chord, tip_chord, area, aspect_ratio, taper)
    lam = ct / cr
    s = b * (cr + ct) / 2
    ar = b * b / s
    mac = 2 / 3 * cr * (1 + lam + lam * lam) / (1 + lam)
    y_mac = b / 6 * (1 + 2 * lam) / (1 + lam)
    tan_le = math.tan(math.radians(float(sweep_le_deg)))

    def sweep(fraction: float) -> float:
        return math.degrees(math.atan(tan_le - 4 * fraction * (1 - lam) / (ar * (1 + lam))))

    y = np.linspace(0, b / 2, 4001)
    c = cr + (ct - cr) * y / (b / 2)
    numeric = 2 / s * np.trapezoid(c * c, y)
    return {"span_m": b, "root_chord_m": cr, "tip_chord_m": ct, "area_m2": s, "aspect_ratio": ar, "taper_ratio": lam,
            "mac_m": mac, "mac_y_m": y_mac, "mac_x_le_m": y_mac * tan_le, "sweep_le_deg": float(sweep_le_deg),
            "sweep_quarter_chord_deg": sweep(0.25), "sweep_half_chord_deg": sweep(0.5),
            "sweep_te_deg": sweep(1.0),
            "check": check("MAC = (2/S)∫c² dy integrated numerically", mac, numeric, rel_tol=1e-4)}


def helmbold_slope(aspect_ratio: float, sweep_half_chord_deg: float = 0.0, mach: float = 0.0,
                   airfoil_slope: float = 2 * math.pi) -> float:
    """Wing lift slope per rad (Helmbold / DATCOM)."""
    beta2 = 1 - mach * mach
    kappa = airfoil_slope / (2 * math.pi)
    tan2 = math.tan(math.radians(sweep_half_chord_deg)) ** 2
    ar = aspect_ratio
    return 2 * math.pi * ar / (2 + math.sqrt(ar * ar * beta2 / kappa ** 2 * (1 + tan2 / beta2) + 4))


# --------------------------------------------------------------------------- #
# Lifting line
# --------------------------------------------------------------------------- #

def _lifting_line(b: float, chord, alpha_geo, alpha_l0: float, a0: float, n: int) -> dict:
    theta = np.arange(1, n + 1) * math.pi / (2 * n)              # half span, root at θ = π/2
    odd = 2 * np.arange(n) + 1
    c = chord(theta)
    rhs = alpha_geo(theta) - alpha_l0
    sin_nt = np.sin(np.outer(theta, odd))
    matrix = sin_nt * (4 * b / (a0 * c))[:, None] + sin_nt * odd[None, :] / np.sin(theta)[:, None]
    coeffs = np.linalg.solve(matrix, rhs)
    return {"theta": theta, "A": coeffs, "odd": odd, "chord": c}


def lifting_line(span: Any = None, root_chord: Any = None, tip_chord: Any = None, alpha_deg: float = 4.0,
                 twist_deg: float = 0.0, alpha_zero_lift_deg: float = 0.0, airfoil_slope_per_rad: float = 2 * math.pi,
                 shape: str = "tapered", stations: int = 40, area: Any = None, aspect_ratio: float | None = None,
                 taper: float | None = None, sweep_le_deg: float = 0.0, target_CL: float | None = None) -> dict:
    """twist_deg: tip incidence relative to the root (negative = washout), linear along the span."""
    b, cr, ct = _plan(span, root_chord, tip_chord, area, aspect_ratio, taper)
    n = max(8, min(int(stations), 120))
    a0 = float(airfoil_slope_per_rad)
    alpha_l0 = math.radians(float(alpha_zero_lift_deg))
    if shape == "elliptic":
        def chord(theta):
            return cr * np.sin(theta)
        s = math.pi * b * cr / 4
    elif shape == "tapered":
        def chord(theta):
            return cr + (ct - cr) * np.abs(np.cos(theta))
        s = b * (cr + ct) / 2
    else:
        raise AeroError("shape: tapered or elliptic")
    ar = b * b / s

    def run(alpha: float) -> dict:
        def geo(theta):
            return alpha + math.radians(float(twist_deg)) * np.abs(np.cos(theta))
        return _lifting_line(b, chord, geo, alpha_l0, a0, n)

    alpha = math.radians(float(alpha_deg))
    solved = run(alpha)
    coeffs, odd, theta = solved["A"], solved["odd"], solved["theta"]
    cl_wing = math.pi * ar * coeffs[0]
    cdi = math.pi * ar * float(np.sum(odd * coeffs ** 2))
    e = coeffs[0] ** 2 / float(np.sum(odd * coeffs ** 2)) if cdi > 0 else 1.0
    gamma_shape = np.sin(np.outer(theta, odd)) @ coeffs           # Γ / (2 b V)
    local_cl = 4 * b * gamma_shape / solved["chord"]
    y = b / 2 * np.cos(theta)
    plus = run(alpha + math.radians(1.0))
    slope = (math.pi * ar * plus["A"][0] - cl_wing) / math.radians(1.0)
    sweep_half = planform(b, cr, ct, sweep_le_deg)["sweep_half_chord_deg"] if shape == "tapered" else 0.0
    out = {"span_m": b, "area_m2": s, "aspect_ratio": ar, "taper_ratio": ct / cr if shape == "tapered" else None,
           "alpha_deg": float(alpha_deg), "CL": cl_wing, "CDi": cdi, "span_efficiency_e": e,
           "induced_drag_factor_k": 1 / (math.pi * ar * e), "lift_slope_per_rad": slope,
           "lift_slope_per_deg": slope * math.pi / 180,
           "zero_lift_alpha_deg": float(alpha_deg) - cl_wing / slope * 180 / math.pi,
           "max_local_cl": float(local_cl.max()), "max_local_cl_at_2y_over_b": float(y[np.argmax(local_cl)] / (b / 2)),
           "local_cl_over_CL": [{"2y_b": round(float(yy / (b / 2)), 3), "cl_over_CL": float(cc / cl_wing)
                                 if cl_wing else None} for yy, cc in list(zip(y, local_cl))[::max(1, n // 10)]],
           "assumptions": "Prandtl lifting line: unswept, high aspect ratio (> ~4), attached flow, no compressibility",
           "_y": np.concatenate([-y[::-1], y]), "_cl": np.concatenate([local_cl[::-1], local_cl]),
           "_lift": np.concatenate([gamma_shape[::-1], gamma_shape]) * 2 * b}
    if not twist_deg:
        reference = helmbold_slope(ar, sweep_half, 0.0, a0)
        out["check"] = check("Helmbold / DATCOM lift slope (per rad)", slope, reference, rel_tol=0.03)
    if abs(float(sweep_le_deg)) > 15:
        out["warning"] = "swept wing: the lifting line ignores sweep, use the vortex lattice (vlm) or AVL"
    if ar < 4:
        out["warning"] = "aspect ratio below 4: the lifting line is inaccurate, use the vortex lattice (vlm)"
    if target_CL is not None:
        out["alpha_for_target_CL_deg"] = out["zero_lift_alpha_deg"] + float(target_CL) / slope * 180 / math.pi
    if out["max_local_cl_at_2y_over_b"] > 0.6 and cl_wing > 0:
        out["note"] = "the highest local cl is outboard: the stall would start near the tips (consider washout)"
    return out


# --------------------------------------------------------------------------- #
# Vortex lattice
# --------------------------------------------------------------------------- #

def _segment(points: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Velocity induced at points by unit-strength straight vortex segments a -> b (Biot-Savart)."""
    r1 = points[:, None, :] - a[None, :, :]
    r2 = points[:, None, :] - b[None, :, :]
    cross = np.cross(r1, r2)
    cross2 = np.sum(cross * cross, axis=-1)
    n1, n2 = np.linalg.norm(r1, axis=-1), np.linalg.norm(r2, axis=-1)
    r0 = (b - a)[None, :, :]
    with np.errstate(divide="ignore", invalid="ignore"):
        k = np.sum(r0 * (r1 / n1[..., None] - r2 / n2[..., None]), axis=-1) / (4 * math.pi * cross2)
    k = np.where((cross2 < 1e-12) | (n1 < 1e-9) | (n2 < 1e-9), 0.0, k)
    return cross * k[..., None]


def vlm(span: Any = None, root_chord: Any = None, tip_chord: Any = None, sweep_le_deg: float = 0.0,
        alpha_deg: float = 4.0, spanwise: int = 24, chordwise: int = 4, area: Any = None,
        aspect_ratio: float | None = None, taper: float | None = None, mach: float = 0.0) -> dict:
    b, cr, ct = _plan(span, root_chord, tip_chord, area, aspect_ratio, taper)
    ns = max(4, min(int(spanwise), 80)) // 2 * 2
    nc = max(1, min(int(chordwise), 12))
    if not 0 <= mach < 0.8:
        raise AeroError("mach 0 .. 0.8 (Prandtl-Glauert stretch)")
    beta = math.sqrt(1 - mach * mach)
    tan_le = math.tan(math.radians(float(sweep_le_deg)))
    eta = 0.5 * (1 - np.cos(np.linspace(0, math.pi, ns + 1)))     # cosine spanwise spacing
    y_edges = -b / 2 + b * eta

    def le(y):
        return np.abs(y) * tan_le

    def chord(y):
        return cr + (ct - cr) * np.abs(y) / (b / 2)

    a_pts, b_pts, cps, dy, xb_mid, strip = [], [], [], [], [], []
    for k in range(ns):
        y0, y1 = y_edges[k], y_edges[k + 1]
        for j in range(nc):
            f0, f1 = j / nc, (j + 1) / nc
            xa = le(y0) + (f0 + (f1 - f0) / 4) * chord(y0)
            xb = le(y1) + (f0 + (f1 - f0) / 4) * chord(y1)
            ym = (y0 + y1) / 2
            xc = le(ym) + (f0 + 3 * (f1 - f0) / 4) * chord(ym)
            a_pts.append((xa / beta, y0, 0.0))
            b_pts.append((xb / beta, y1, 0.0))
            cps.append((xc / beta, ym, 0.0))
            dy.append(y1 - y0)
            xb_mid.append((xa + xb) / 2)
            strip.append(k)
    a_pts, b_pts, cps = np.asarray(a_pts), np.asarray(b_pts), np.asarray(cps)
    far = 1000.0 * b
    a_far = a_pts + np.array([far, 0, 0])
    b_far = b_pts + np.array([far, 0, 0])
    induced = _segment(cps, a_far, a_pts) + _segment(cps, a_pts, b_pts) + _segment(cps, b_pts, b_far)
    aic = induced[..., 2]
    alpha = math.radians(float(alpha_deg))
    gamma = np.linalg.solve(aic, -np.full(len(cps), math.sin(alpha)))   # V = 1
    dy = np.asarray(dy)
    s = b * (cr + ct) / 2
    lift = gamma * dy                                             # per unit ρV²... (ρ = V = 1)
    cl_wing = 2 * float(lift.sum()) / s           # Göthert: the stretched wing with the true area gives the compressible CL
    x_ac = float(np.sum(lift * np.asarray(xb_mid)) / lift.sum()) if lift.sum() else 0.0
    # induced drag: the spanwise circulation fitted with the lifting-line sine series Γ = 2bV Σ A_n sin(nθ),
    # then CDi = π AR Σ n A_n² (the Trefftz-plane drag of that distribution)
    strip = np.asarray(strip)
    g_strip = np.array([gamma[strip == k].sum() for k in range(ns)])
    y_mid = (y_edges[:-1] + y_edges[1:]) / 2
    theta = np.arccos(np.clip(-2 * y_mid / b, -1, 1))
    terms = 2 * np.arange(min(ns // 2, 12)) + 1
    series, *_ = np.linalg.lstsq(np.sin(np.outer(theta, terms)), g_strip / (2 * b), rcond=None)
    ar_true = b * b / s
    cdi = math.pi * ar_true * float(np.sum(terms * series ** 2))
    plan = planform(b, cr, ct, sweep_le_deg)
    ar = plan["aspect_ratio"]
    e = cl_wing ** 2 / (math.pi * ar * cdi) if cdi > 0 else None
    slope = cl_wing / alpha if alpha else None
    out = {"span_m": b, "area_m2": s, "aspect_ratio": ar, "taper_ratio": ct / cr, "sweep_le_deg": float(sweep_le_deg),
           "alpha_deg": float(alpha_deg), "mach": mach, "panels": int(ns * nc), "CL": cl_wing, "CDi": cdi,
           "span_efficiency_e": e, "lift_slope_per_rad": slope,
           "lift_slope_per_deg": slope * math.pi / 180 if slope else None,
           "aerodynamic_centre_x_m": x_ac, "mac_m": plan["mac_m"], "mac_x_le_m": plan["mac_x_le_m"],
           "aerodynamic_centre_fraction_of_mac": (x_ac - plan["mac_x_le_m"]) / plan["mac_m"],
           "assumptions": "flat (no camber, twist or dihedral) thin wing, attached flow, small angles; x from the "
                          "root leading edge; CL is per the angle of attack from zero lift",
           "_y": y_mid, "_cl": g_strip * 2 / np.array([chord(v) for v in y_mid])}
    if slope:
        reference = helmbold_slope(ar, plan["sweep_half_chord_deg"], mach)
        out["check"] = check("Helmbold / DATCOM lift slope (per rad)", slope, reference, rel_tol=0.05)
    return out


# --------------------------------------------------------------------------- #
# AVL
# --------------------------------------------------------------------------- #

def _number(value: Any, name: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        raise AeroError(f"{name}: a number in the AVL length unit (metres unless you choose otherwise)") from None


def avl_input(name: str, sref: float, cref: float, bref: float, surfaces: Sequence[dict], mach: float = 0.0,
              xref: Sequence[float] = (0.0, 0.0, 0.0), cdp: float = 0.0) -> str:
    """
    surfaces [{name, n_chord=8, n_span=12, yduplicate=true, angle=0, translate [x, y, z], component,
    sections [{xle, yle, zle, chord, ainc=0, naca '2412' | afile 'name.dat', controls [{name, gain, xhinge, sign}]}]}]
    """
    if not surfaces:
        raise AeroError("AVL: at least one surface")
    out = [str(name or "aircraft"), f"#Mach\n{float(mach):g}", "#IYsym IZsym Zsym\n0 0 0.0",
           f"#Sref Cref Bref\n{_number(sref, 'Sref'):g} {_number(cref, 'Cref'):g} {_number(bref, 'Bref'):g}",
           "#Xref Yref Zref\n" + " ".join(f"{_number(v, 'Xref'):g}" for v in list(xref)[:3]), f"#CDp\n{float(cdp):g}"]
    for surface in surfaces:
        sections = surface.get("sections") or []
        if len(sections) < 2:
            raise AeroError(f"AVL surface {surface.get('name')!r}: at least two sections (root and tip)")
        out += ["#" + "=" * 60, "SURFACE", str(surface.get("name") or "Wing"),
                "#Nchord Cspace Nspan Sspace",
                f"{int(surface.get('n_chord', 8))} 1.0 {int(surface.get('n_span', 12))} -2.0"]
        if surface.get("component") is not None:
            out += ["COMPONENT", str(int(surface["component"]))]
        if surface.get("yduplicate", True):
            out += ["YDUPLICATE", "0.0"]
        if surface.get("angle"):
            out += ["ANGLE", f"{float(surface['angle']):g}"]
        if surface.get("translate"):
            out += ["TRANSLATE", " ".join(f"{_number(v, 'translate'):g}" for v in surface["translate"][:3])]
        for section in sections:
            values = [_number(section.get(k, 0), k) for k in ("xle", "yle", "zle")]
            chord = _number(section.get("chord"), "chord")
            if chord <= 0:
                raise AeroError("AVL: every section needs a positive chord")
            out += ["#Xle Yle Zle Chord Ainc", " ".join(f"{v:g}" for v in values) +
                    f" {chord:g} {float(section.get('ainc', 0)):g}"]
            if section.get("naca"):
                out += ["NACA", re.sub(r"\D", "", str(section["naca"]))]
            elif section.get("afile"):
                out += ["AFILE", str(section["afile"])]
            for control in section.get("controls") or []:
                out += ["CONTROL", f"{control.get('name', 'flap')} {float(control.get('gain', 1)):g} "
                                   f"{float(control.get('xhinge', 0.75)):g} 0 0 0 {float(control.get('sign', 1)):g}"]
    return "\n".join(out) + "\n"


def avl_script(avl_file: str, alpha_deg: float = 4.0, forces_file: str = "forces.txt",
               stability_file: str = "stability.txt") -> str:
    return "\n".join(["LOAD " + avl_file, "OPER", f"A A {float(alpha_deg):g}", "X", "FT", forces_file, "ST",
                      stability_file, "", "QUIT"]) + "\n"


_PAIR = re.compile(r"([A-Za-z][\w']*)\s*=\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[EeDd][-+]?\d+)?)")


def parse_avl(text: str) -> dict:
    """Every 'name = value' of an AVL output file (total forces, stability derivatives)."""
    values: dict[str, float] = {}
    for key, number in _PAIR.findall(str(text)):
        values.setdefault(key, float(number.replace("D", "E").replace("d", "e")))
    if not values:
        raise AeroError("no 'name = value' pairs in the AVL output")
    keys = ("Alpha", "Mach", "CLtot", "CDtot", "CDind", "Cmtot", "e", "CLa", "Cma", "Cnb", "Clb", "Xnp")
    out = {"main": {k: values[k] for k in keys if k in values}, "all": values}
    if "Xnp" in values:
        out["note"] = "Xnp is the neutral point in the AVL length unit, from the reference origin"
    return out
