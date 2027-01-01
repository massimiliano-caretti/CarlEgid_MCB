"""
Seismic action for Italian sites (NTC 2018 §3.2 and §7.3, Circolare 2019 C7.3):

  return_period    VR = VN·CU (at least 35 years), TR = -VR / ln(1 - PVR) for SLO / SLD / SLV / SLC
  site_parameters  ag, F0, Tc* at a point from the Allegato B grid (a file the user installs: ID LON LAT and the 27
                   values ag F0 Tc* for TR = 30 ... 2475 years, ag in g/10 as published): inverse-distance weighting of
                   the 4 nearest nodes, then the logarithmic interpolation between the two bracketing return periods
                   (Allegato A)
  interpolate_tr   the logarithmic interpolation alone, from values the user read for two return periods
  spectrum         elastic spectrum (horizontal: SS, CC, ST, TB, TC, TD, η; vertical: Fv), design spectrum with q
                   (η -> 1/q, Sd >= 0.2 ag for the horizontal component)
  linear_static    T1 = C1·H^(3/4), Fh = Sd(T1)·W·λ/g, storey forces Fi = Fh·zi·Wi / Σ zj·Wj, shears and
                   overturning moments, the conditions of applicability (T1 <= 2.5 TC, T1 <= TD)
  modal            shear-type building (storey masses and lateral stiffnesses): periods, modes, participating masses,
                   modal forces from the design spectrum, CQC (and SRSS) storey shears and displacements

The accelerations are fractions of g unless a unit is written ("0.25 g", "2.45 m/s2"); a bare ag is read as ag/g.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.architecture import PROFESSIONAL_NOTE, ArchitectureError
from engine.domains.engineering.mechanics.units import G0, q

GRID_RETURN_PERIODS = (30, 50, 72, 101, 140, 201, 475, 975, 2475)
PVR = {"SLO": 0.81, "SLD": 0.63, "SLV": 0.10, "SLC": 0.05}
CU = {"I": 0.7, "II": 1.0, "III": 1.5, "IV": 2.0}
# soil category -> (SS lower, SS upper, a, b, CC factor, CC exponent): SS = a - b·F0·ag/g within the bounds
SOILS = {"A": (1.0, 1.0, 1.0, 0.0, 1.0, 0.0), "B": (1.0, 1.2, 1.40, 0.40, 1.10, -0.20),
         "C": (1.0, 1.5, 1.70, 0.60, 1.05, -0.33), "D": (0.9, 1.8, 2.40, 1.50, 1.25, -0.50),
         "E": (1.0, 1.6, 2.00, 1.10, 1.15, -0.40)}
TOPOGRAPHY = {"T1": 1.0, "T2": 1.2, "T3": 1.2, "T4": 1.4}
C1 = {"steel_frame": 0.085, "rc_frame": 0.075, "other": 0.050}
DEFAULT_PERIODS = (0.0, 0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0)


def _ag_g(value: Any, name: str = "ag") -> float:
    """A peak ground acceleration as a fraction of g ("0.25 g", "2.45 m/s2", or a bare 0.25)."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = f"{value} g"
    elif isinstance(value, str) and value.strip() and value.strip()[-1].isdigit():
        value = f"{value.strip()} g"
    ag = q(value, "acceleration", name) / G0
    if not 0 <= ag <= 2:
        raise ArchitectureError(f"{name} = {ag:.4g} g is not a plausible peak ground acceleration")
    return ag


def _damping(value: Any) -> float:
    """Viscous damping ratio as a fraction: "5 %", 0.05, or a bare 5 (read as per cent)."""
    xi = q(value, "dimensionless", "damping")
    if isinstance(value, (int, float)) and xi > 1:
        xi /= 100
    if not 0 < xi < 0.5:
        raise ArchitectureError(f"damping {xi * 100:g}% is not plausible (5% for ordinary buildings)")
    return xi


def return_period(nominal_life: Any = "50 years", use_class: str = "II", limit_state: str = "SLV") -> dict:
    """NTC 2018 §2.4 and §3.2.1: reference period VR and return period TR of the seismic action."""
    vn = q(nominal_life if not isinstance(nominal_life, (int, float)) else f"{nominal_life} years", "time",
           "VN") / 31_557_600
    cls = str(use_class).strip().upper()
    if cls not in CU:
        raise ArchitectureError("use_class: I, II, III or IV")
    states = [s.strip().upper() for s in (limit_state if isinstance(limit_state, (list, tuple)) else
                                          [limit_state])]
    rows = []
    vr = max(35.0, vn * CU[cls])
    for state in states:
        if state not in PVR:
            raise ArchitectureError("limit_state: SLO, SLD, SLV or SLC")
        tr = -vr / math.log(1 - PVR[state])
        row = {"limit_state": state, "PVR": PVR[state], "TR_years": tr}
        if not GRID_RETURN_PERIODS[0] <= tr <= GRID_RETURN_PERIODS[-1]:
            row["warning"] = (f"TR outside the grid range {GRID_RETURN_PERIODS[0]}-{GRID_RETURN_PERIODS[-1]} years: "
                              "NTC Allegato A extrapolation rules apply")
        rows.append(row)
    out = {"VN_years": vn, "use_class": cls, "CU": CU[cls], "VR_years": vr, "return_periods": rows,
           "norm": "NTC 2018 §2.4.1-2.4.3 (VR = VN·CU >= 35 years), §3.2.1 (PVR), TR = -VR/ln(1-PVR)"}
    if vn * CU[cls] < 35:
        out["note"] = "VN·CU < 35 years: VR = 35 years (NTC 2018 §2.4.3)"
    return out


def interpolate_tr(return_period_years: float, values: dict) -> dict:
    """NTC Allegato A: log(p) = log(p1) + log(p2/p1)·log(TR/TR1)/log(TR2/TR1) for ag, F0 and Tc*."""
    tr = float(return_period_years)
    points = sorted((float(k), v) for k, v in values.items())
    if len(points) < 2:
        raise ArchitectureError("give the parameters for (at least) two return periods: {TR: {ag, F0, Tc}}")
    low = max((p for p in points if p[0] <= tr), default=points[0], key=lambda p: p[0])
    high = min((p for p in points if p[0] >= tr), default=points[-1], key=lambda p: p[0])
    if low[0] == high[0]:
        pair = [p for p in points if p[0] != low[0]]
        high = pair[0] if pair and pair[0][0] > low[0] else high
        low = pair[-1] if pair and pair[-1][0] < high[0] else low
    out = {}
    for key in ("ag", "F0", "Tc"):
        p1, p2 = float(_param(low[1], key)), float(_param(high[1], key))
        if low[0] == high[0]:
            out[key] = p1
        else:
            out[key] = math.exp(math.log(p1) + math.log(p2 / p1) * math.log(tr / low[0]) / math.log(high[0] / low[0]))
    return {"TR_years": tr, "ag_g": out["ag"], "F0": out["F0"], "Tc_star_s": out["Tc"],
            "between_TR": [low[0], high[0]], "norm": "NTC 2018 Allegato A, eq. for intermediate return periods"}


def _param(row: dict, key: str) -> float:
    for name in (key, key.lower(), key + "_star", "Tc*", "tc"):
        if name in row:
            return _ag_g(row[name]) if key == "ag" else float(row[name])
    raise ArchitectureError(f"missing {key} in {row}")


def read_grid(path: Path) -> np.ndarray:
    """Rows [lon, lat, ag(g), F0, Tc*] x 9 return periods from an Allegato B file (ag in g/10 as published)."""
    rows = []
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            parts = line.replace(";", " ").replace(",", " ").replace("\t", " ").split()
            if len(parts) < 30:
                continue
            try:
                numbers = [float(p) for p in parts[:30]]
            except ValueError:
                continue                                  # header row
            rows.append(numbers[1:30])
    if not rows:
        raise ArchitectureError(f"{path.name}: no grid rows (expected ID LON LAT and 27 values per line)")
    grid = np.asarray(rows, dtype=float)
    grid[:, 2::3] /= 10.0                                 # ag from g/10 to g
    return grid


def site_parameters(lat: float, lon: float, return_period_years: float, grid: str | Path) -> dict:
    """ag, F0, Tc* at a point (NTC Allegato A): 4 nearest nodes weighted by 1/d, then the TR interpolation."""
    path = Path(str(grid)).expanduser()
    if not path.is_file():
        raise ArchitectureError(f"grid file not found: {path}")
    table = read_grid(path)
    lat_r, lon_r = math.radians(float(lat)), math.radians(float(lon))
    nlat, nlon = np.radians(table[:, 1]), np.radians(table[:, 0])
    # haversine distances (km): the grid spacing is ~10 km, a sphere is exact enough for the weights
    a = np.sin((nlat - lat_r) / 2) ** 2 + np.cos(lat_r) * np.cos(nlat) * np.sin((nlon - lon_r) / 2) ** 2
    dist = 2 * 6371.0 * np.arcsin(np.sqrt(np.clip(a, 0, 1)))
    order = np.argsort(dist)[:4]
    if dist[order[0]] > 15:
        raise ArchitectureError(f"the point is {dist[order[0]]:.1f} km from the nearest grid node: outside the grid?")
    if dist[order[0]] < 1e-6:
        values = table[order[0], 2:]
    else:
        weights = 1 / dist[order]
        values = (table[order, 2:] * weights[:, None]).sum(axis=0) / weights.sum()
    by_tr = {tr: {"ag": f"{values[3 * i]} g", "F0": values[3 * i + 1], "Tc": values[3 * i + 2]}
             for i, tr in enumerate(GRID_RETURN_PERIODS)}
    result = interpolate_tr(return_period_years, by_tr)
    result["nodes"] = [{"lon": table[i, 0], "lat": table[i, 1], "distance_km": dist[i]} for i in order]
    result["norm"] = "NTC 2018 Allegato A (4 surrounding nodes, weights 1/d) and Allegato B grid"
    return result


def _site(ag: float, f0: float, tc_star: float, soil: str, topography: str, h_over_H: float | None,
          component: str) -> dict:
    soil = str(soil).strip().upper()
    topo = str(topography).strip().upper()
    if soil not in SOILS:
        raise ArchitectureError("soil category: A, B, C, D or E (S1 / S2 need specific studies, NTC 3.2.2)")
    if topo not in TOPOGRAPHY:
        raise ArchitectureError("topographic category: T1, T2, T3 or T4")
    st = TOPOGRAPHY[topo]
    if h_over_H is not None and topo != "T1":
        ratio = min(max(float(h_over_H), 0.0), 1.0)          # linear from 1 at the base to the crest value
        st = 1 + (st - 1) * ratio
    if component == "vertical":
        ss, cc = 1.0, 1.0
        fv = 1.35 * f0 * math.sqrt(ag)
        return {"SS": ss, "ST": st, "S": ss * st, "Fv": fv, "TB": 0.05, "TC": 0.15, "TD": 1.0, "amplification": fv}
    lo, hi, a, b, cf, ce = SOILS[soil]
    ss = min(max(a - b * f0 * ag, lo), hi)
    cc = cf * tc_star ** ce if ce else 1.0
    tc = cc * tc_star
    return {"SS": ss, "CC": cc, "ST": st, "S": ss * st, "TB": tc / 3, "TC": tc, "TD": 4.0 * ag + 1.6,
            "amplification": f0}


def _ordinate(t: float, ag: float, s: float, eta: float, amp: float, tb: float, tc: float, td: float) -> float:
    if t < tb:
        return ag * s * eta * amp * (t / tb + (1 - t / tb) / (eta * amp))
    if t < tc:
        return ag * s * eta * amp
    if t < td:
        return ag * s * eta * amp * tc / t
    return ag * s * eta * amp * tc * td / t ** 2


def spectrum(ag: Any, F0: float, Tc_star: Any, soil: str = "A", topography: str = "T1", h_over_H: float | None = None,
             damping: Any = "5 %", q_factor: float | None = None, component: str = "horizontal",
             periods: Sequence[float] | None = None) -> dict:
    """NTC 2018 §3.2.3.2 elastic spectrum (and §3.2.3.5 design spectrum with q): parameters and ordinates in g."""
    agg = _ag_g(ag)
    f0 = float(F0)
    tc_star = q(Tc_star, "time", "Tc*")
    if not 1.5 <= f0 <= 4.0 or not 0.05 <= tc_star <= 1.0:
        raise ArchitectureError("F0 (about 2.2-3.0) or Tc* (about 0.2-0.5 s) out of the range of the NTC grid")
    component = str(component).lower()
    if component not in ("horizontal", "vertical"):
        raise ArchitectureError("component: horizontal or vertical")
    xi = _damping(damping) * 100
    site = _site(agg, f0, tc_star, soil, topography, h_over_H, component)
    eta = max(math.sqrt(10 / (5 + xi)), 0.55)
    tb, tc, td, amp, s = site["TB"], site["TC"], site["TD"], site["amplification"], site["S"]
    grid = sorted(set(float(t) for t in (periods or DEFAULT_PERIODS)) | {0.0, tb, tc, td})
    rows = []
    for t in grid:
        row = {"T_s": t, "Se_g": _ordinate(t, agg, s, eta, amp, tb, tc, td)}
        if q_factor:
            sd = _ordinate(t, agg, s, 1 / float(q_factor), amp, tb, tc, td)
            if component == "horizontal":
                sd = max(sd, 0.2 * agg)
            row["Sd_g"] = sd
        rows.append(row)
    plateau = agg * s * eta * amp
    meets = [abs(_ordinate(tb - 1e-9, agg, s, eta, amp, tb, tc, td) - plateau) < 1e-6,
             abs(_ordinate(tc + 1e-9, agg, s, eta, amp, tb, tc, td) - plateau) < 1e-6,
             abs(_ordinate(td - 1e-9, agg, s, eta, amp, tb, tc, td)
                 - _ordinate(td + 1e-9, agg, s, eta, amp, tb, tc, td)) < 1e-6]
    out = {"component": component, "ag_g": agg, "F0": f0, "Tc_star_s": tc_star, "soil": str(soil).upper(),
           "topography": str(topography).upper(), "damping_pct": xi, "eta": eta, **site,
           "plateau_Se_g": plateau, "ordinates": rows,
           "check": {"method": "the four branches meet at TB, TC and TD; plateau = ag·S·η·F0", "agrees": all(meets)},
           "norm": "NTC 2018 §3.2.3.2.1 (horizontal) / §3.2.3.2.2 (vertical), Tab. 3.2.IV-3.2.VI",
           "note": PROFESSIONAL_NOTE}
    if q_factor:
        out["q"] = float(q_factor)
        out["design_note"] = ("design spectrum: η replaced by 1/q (NTC 2018 §3.2.3.5)"
                              + ("; Sd >= 0.2·ag" if component == "horizontal" else "; q <= 1.5 for the vertical "
                                 "component"))
        if component == "vertical" and float(q_factor) > 1.5:
            out["warning"] = "q for the vertical component is at most 1.5 (NTC 2018 §7.3.1)"
    return out


def _spectral(args: dict, period: float) -> tuple[float, dict]:
    spec = spectrum(**{**args, "periods": [period]})
    row = next(r for r in spec["ordinates"] if abs(r["T_s"] - period) < 1e-12)
    return row.get("Sd_g", row["Se_g"]), spec


def _weights(values: Sequence[Any], name: str) -> list[float]:
    """Storey weights in N ("1200 kN") or masses in kg ("120 t") -> weights in N."""
    out = []
    for value in values:
        text = str(value)
        try:
            out.append(q(value, "force", name))
        except ValueError:
            if any(text.rstrip().endswith(u) for u in ("kg", " t", "g")):
                out.append(q(value, "mass", name) * G0)
            else:
                raise
    return out


def linear_static(weights: Sequence[Any], heights: Sequence[Any], spectrum_args: dict, period: Any = None,
                  structure: str = "rc_frame", total_height: Any = None) -> dict:
    """
    NTC 2018 §7.3.3.2 linear static analysis: storey weights Wi (seismic combination G1 + G2 + Σψ2j·Qkj) at heights
    zi above the foundation, the design spectrum arguments (ag, F0, Tc_star, soil, topography, q_factor), T1 given
    or C1·H^(3/4) (Circolare C7.3.3.2: C1 0.085 steel frames, 0.075 RC frames, 0.050 others).
    """
    w = _weights(weights, "W")
    z = [q(h, "length", "z") for h in heights]
    if len(w) != len(z) or not w:
        raise ArchitectureError("give one weight per storey and the height of each storey above the foundation")
    if structure not in C1:
        raise ArchitectureError(f"structure: one of {', '.join(C1)}")
    height = q(total_height, "length", "H") if total_height is not None else max(z)
    t1 = q(period, "time", "T1") if period is not None else C1[structure] * height ** 0.75
    sd, spec = _spectral(spectrum_args, t1)
    tc, td = spec["TC"], spec["TD"]
    lam = 0.85 if (t1 < 2 * tc and len(w) >= 3) else 1.0
    total = sum(w)
    fh = sd * total * lam
    zw = sum(zi * wi for zi, wi in zip(z, w))
    forces = [fh * zi * wi / zw for zi, wi in zip(z, w)]
    order = sorted(range(len(z)), key=lambda i: z[i])
    rows, shear = [], 0.0
    for i in reversed(order):
        shear += forces[i]
        rows.append({"storey": i + 1, "z_m": z[i], "W_kN": w[i] / 1e3, "F_kN": forces[i] / 1e3,
                     "shear_below_kN": shear / 1e3})
    rows.reverse()
    out = {"T1_s": t1, "T1_source": "given" if period is not None else f"C1·H^(3/4), C1 = {C1[structure]}",
           "Sd_T1_g": sd, "lambda": lam, "W_total_kN": total / 1e3, "Fh_kN": fh / 1e3, "storeys": rows,
           "overturning_moment_kNm": sum(f * zi for f, zi in zip(forces, z)) / 1e3,
           "check": {"method": "Σ Fi = Fh", "sum_F_kN": sum(forces) / 1e3,
                     "agrees": abs(sum(forces) - fh) <= 1e-9 * max(fh, 1)},
           "spectrum": {k: spec[k] for k in ("ag_g", "S", "TB", "TC", "TD", "q") if k in spec},
           "norm": "NTC 2018 §7.3.3.2 (eq. 7.3.6-7.3.7), Circolare 2019 C7.3.3.2",
           "notes": ["add the accidental eccentricity (±5% of the plan dimension, NTC §7.2.6) and torsional effects",
                     "the method needs a building regular in height (NTC §7.2.1)", PROFESSIONAL_NOTE]}
    if t1 > 2.5 * tc or t1 > td:
        out["warning"] = (f"T1 = {t1:.3g} s exceeds 2.5·TC = {2.5 * tc:.3g} s or TD = {td:.3g} s: the linear static "
                          "analysis is NOT allowed (NTC 2018 §7.3.3.2), use the modal analysis")
    return out


def _cqc(values: np.ndarray, omegas: np.ndarray, xi: float) -> np.ndarray:
    """Complete quadratic combination of modal values [mode, item] (Der Kiureghian, equal damping)."""
    beta = omegas[None, :] / omegas[:, None]
    rho = (8 * xi ** 2 * (1 + beta) * beta ** 1.5) / ((1 - beta ** 2) ** 2 + 4 * xi ** 2 * beta * (1 + beta) ** 2)
    return np.sqrt(np.maximum(np.einsum("ik,ij,jk->k", values, rho, values), 0))


def modal(weights: Sequence[Any], stiffnesses: Sequence[Any], heights: Sequence[Any], spectrum_args: dict) -> dict:
    """
    NTC 2018 §7.3.3.1 modal analysis with response spectrum of a shear-type building: storey weights (or masses),
    lateral storey stiffnesses (kN/m, storey 1 = ground storey), storey heights above the foundation.
    """
    w = np.asarray(_weights(weights, "W"))
    k = np.asarray([q(s, "stiffness", "k") for s in stiffnesses])
    z = np.asarray([q(h, "length", "z") for h in heights])
    n = len(w)
    if not n or len(k) != n or len(z) != n:
        raise ArchitectureError("give one weight, one storey stiffness and one height per storey")
    if (k <= 0).any() or (w <= 0).any():
        raise ArchitectureError("weights and stiffnesses must be positive")
    m = w / G0
    stiff = np.zeros((n, n))
    for i in range(n):
        stiff[i, i] += k[i]
        if i + 1 < n:
            stiff[i, i] += k[i + 1]
            stiff[i, i + 1] = stiff[i + 1, i] = -k[i + 1]
    root = 1 / np.sqrt(m)
    values, vectors = np.linalg.eigh(stiff * root[:, None] * root[None, :])
    omegas = np.sqrt(values)
    shapes = vectors * root[:, None]
    xi = _damping(spectrum_args.get("damping", "5 %"))
    modes, forces, shears, disps = [], [], [], []
    total_mass = m.sum()
    cumulative = 0.0
    for j in range(n):
        phi = shapes[:, j] / shapes[-1, j]
        gamma = phi @ m / (phi @ (m * phi))
        meff = (phi @ m) ** 2 / (phi @ (m * phi))
        cumulative += meff / total_mass
        period = 2 * math.pi / omegas[j]
        sd, _spec = _spectral(spectrum_args, period)
        f = gamma * m * phi * sd * G0
        forces.append(f)
        shears.append(np.cumsum(f[::-1])[::-1])
        disps.append(gamma * phi * sd * G0 / omegas[j] ** 2)
        modes.append({"mode": j + 1, "T_s": period, "Sd_g": sd, "participation": gamma,
                      "effective_mass_pct": 100 * meff / total_mass, "cumulative_pct": 100 * cumulative,
                      "shape_top_1": phi.tolist()})
    shears_a, disps_a = np.asarray(shears), np.asarray(disps)
    cqc_shear = _cqc(shears_a, omegas, xi)
    srss_shear = np.sqrt((shears_a ** 2).sum(axis=0))
    cqc_disp = _cqc(disps_a, omegas, xi)
    needed = next((md["mode"] for md in modes if md["cumulative_pct"] >= 85), n)
    storeys = [{"storey": i + 1, "z_m": z[i], "shear_CQC_kN": cqc_shear[i] / 1e3, "shear_SRSS_kN": srss_shear[i] / 1e3,
                "displacement_CQC_mm": cqc_disp[i] * 1e3} for i in range(n)]
    out = {"modes": modes, "modes_for_85pct_mass": needed, "storeys": storeys, "base_shear_CQC_kN": cqc_shear[0] / 1e3,
           "total_weight_kN": w.sum() / 1e3,
           "check": {"method": "Σ effective modal masses = total mass", "sum_pct": cumulative * 100,
                     "agrees": abs(cumulative - 1) < 1e-6},
           "norm": "NTC 2018 §7.3.3.1 (modes with >= 85% of the mass, CQC combination), §7.3.3.3 displacements",
           "notes": ["displacements from the design spectrum: multiply by μd (NTC eq. 7.3.8) for the SLV checks",
                     "shear-type model: rigid floors, storey stiffness from the columns / walls of each storey",
                     PROFESSIONAL_NOTE]}
    return out
