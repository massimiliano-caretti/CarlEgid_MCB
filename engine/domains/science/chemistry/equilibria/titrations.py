"""Titrations: simulated acid-base, redox, precipitation and complexometric curves, end points of measured ones."""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from engine.domains.science.chemistry.equilibria.solutions import (
    EquilibriumError, LN10, System, _bisection, alpha_at, nernst_slope, solve_ph, system,
)


# --------------------------------------------------------------------------- #
# Simulated titrations
# --------------------------------------------------------------------------- #

def _volumes(v_max: float, step: float | None, points: Sequence[float] | None) -> np.ndarray:
    if points:
        return np.asarray(sorted(float(v) for v in points), dtype=float)
    if v_max <= 0:
        raise EquilibriumError("give the final titrant volume (v_max)")
    step = step or v_max / 100
    count = int(round(v_max / step))
    if count > 20000:
        raise EquilibriumError("too many points: use a larger step")
    return np.linspace(0.0, v_max, count + 1)


def _inflections(volumes: np.ndarray, values: np.ndarray, contrast: float = 3.0) -> list[dict]:
    """
    Inflections of a simulated curve: local maxima of |dY/dV| at least `contrast` times the smallest slope found
    on EACH side within a tenth of the volume range (a real jump stands out of the buffer regions around it), with a
    parabolic refinement of the position.
    """
    dv = np.diff(volumes)
    slope = np.abs(np.diff(values) / dv)
    middle = (volumes[:-1] + volumes[1:]) / 2
    reach = max(3, slope.size // 10)
    found = []
    for i in range(1, slope.size - 1):
        if not (slope[i] >= slope[i - 1] and slope[i] > slope[i + 1]):
            continue
        left, right = slope[max(0, i - reach):i], slope[i + 1:i + 1 + reach]
        if left.size == 0 or right.size == 0 or slope[i] < contrast * max(float(left.min()), float(right.min())):
            continue
        y0, y1, y2 = slope[i - 1], slope[i], slope[i + 1]
        denominator = y0 - 2 * y1 + y2
        shift = 0.5 * (y0 - y2) / denominator if denominator else 0.0
        v = float(middle[i] + shift * (middle[i + 1] - middle[i]))
        found.append({"volume": v, "value": float(np.interp(v, volumes, values))})
    return found


def titration_acid_base(analyte: Sequence[dict], v0: float, titrant: dict, v_max: float,
                        step: float | None = None, points: Sequence[float] | None = None, cations: float = 0.0,
                        anions: float = 0.0, temperature: float = 25.0, activity: bool = False) -> dict:
    """Volumes in mL, concentrations in mol/L. titrant: {"strong_base": c} or {"strong_acid": c}."""
    systems = [system(s) for s in analyte]
    if "strong_base" in titrant:
        c_t, sign = float(titrant["strong_base"]), 1
    elif "strong_acid" in titrant:
        c_t, sign = float(titrant["strong_acid"]), -1
    else:
        raise EquilibriumError("titrant: {strong_base: c} or {strong_acid: c}")
    volumes = _volumes(v_max, step, points)
    fine = np.linspace(0.0, float(volumes.max()), 2001)

    def curve(grid: np.ndarray) -> np.ndarray:
        values = []
        for v in grid:
            dilution = v0 / (v0 + v)
            added = c_t * v / (v0 + v)
            diluted = [System(s.name, s.pkas, s.z0, s.conc * dilution, s.species) for s in systems]
            values.append(solve_ph(diluted, cations=cations * dilution + (added if sign > 0 else 0.0),
                                   anions=anions * dilution + (added if sign < 0 else 0.0),
                                   temperature=temperature, activity=activity)["pH"])
        return np.asarray(values)

    ph = curve(volumes)
    fine_ph = curve(fine)
    found = _inflections(fine, fine_ph)
    expected = []
    if len(systems) == 1:
        s = systems[0]
        for k in range(len(s.pkas) + 1):
            if sign > 0:
                v_e = (anions * v0 + s.conc * v0 * (k - s.z0) - cations * v0) / c_t
            else:
                v_e = (cations * v0 + s.conc * v0 * (s.z0 - k) - anions * v0) / c_t
            if 0 < v_e <= float(volumes.max()):
                expected.append({"volume": v_e, "after_proton": k, "pH": float(np.interp(v_e, fine, fine_ph))})
    elif not systems:
        v_e = ((anions - cations) if sign > 0 else (cations - anions)) * v0 / c_t
        if 0 < v_e <= float(volumes.max()):
            expected.append({"volume": v_e, "pH": float(np.interp(v_e, fine, fine_ph))})
    matched = [any(abs(e["volume"] - f["volume"]) < 0.01 * max(1.0, e["volume"]) for f in found) for e in expected]
    notes = ["volumes in mL, concentrations in mol/L; the dilution by the titrant is included"]
    if expected and not all(matched):
        notes.append("an expected equivalence point shows no inflection (too weak an acid / base step, e.g. the third "
                     "proton of phosphoric acid): it cannot be detected by pH")
    return {"volumes_ml": volumes.round(6).tolist(), "pH": [round(float(v), 4) for v in ph],
            "equivalence_points": expected, "inflections": found, "notes": notes,
            "check": {"expected_found_as_inflection": matched,
                      "agrees": bool(expected) and any(matched) or (not expected and bool(found))}}


def titration_redox(analyte: dict, titrant: dict, v0: float, v_max: float, step: float | None = None,
                    points: Sequence[float] | None = None, temperature: float = 25.0) -> dict:
    """
    analyte: {"e0", "n", "conc", "form": "red" (titrated by an oxidant, default) | "ox"}; titrant: {"e0", "n", "conc"}
    (its oxidised form when the analyte is reduced, and vice versa). Formal potentials (V) in the medium; Nernstian.
    """
    s_n = nernst_slope(temperature)
    ea, na, ca = float(analyte["e0"]), int(analyte["n"]), float(analyte["conc"])
    et, nt, ct = float(titrant["e0"]), int(titrant["n"]), float(titrant["conc"])
    reduced = str(analyte.get("form") or "red").lower().startswith("red")
    volumes = [v for v in _volumes(v_max, step, points) if v > 0]

    def frac_ox(e: float, e0: float, n: int) -> float:
        x = n * (e - e0) / s_n
        return 1.0 / (1.0 + 10 ** (-x)) if x > -300 else 0.0

    def potential(v: float) -> float:
        a_mol, t_mol = ca * v0, ct * v

        def g(e: float) -> float:
            if reduced:
                return na * a_mol * frac_ox(e, ea, na) - nt * t_mol * (1 - frac_ox(e, et, nt))
            return nt * t_mol * frac_ox(e, et, nt) - na * a_mol * (1 - frac_ox(e, ea, na))

        low, high = -5.0, 5.0
        for _ in range(200):
            middle = (low + high) / 2
            if g(middle) < 0:
                low = middle
            else:
                high = middle
        return (low + high) / 2

    e_values = [potential(v) for v in volumes]
    v_e = na * ca * v0 / (nt * ct)
    e_eq = potential(v_e)
    expected = (na * ea + nt * et) / (na + nt)
    return {"volumes_ml": [round(v, 6) for v in volumes], "E_volts": [round(e, 5) for e in e_values],
            "equivalence_volume_ml": v_e, "E_at_equivalence": e_eq,
            "notes": [f"Nernst slope {s_n * 1000:.2f} mV per decade at {temperature:g} °C; formal potentials assumed "
                      "constant (pH and medium effects are in the E0 you give)"],
            "check": {"E_equivalence_formula": expected, "agrees": abs(e_eq - expected) < 1e-4}}


def titration_precipitation(analyte_conc: float, titrant_conc: float, ksp: float, v0: float, v_max: float,
                            step: float | None = None, points: Sequence[float] | None = None) -> dict:
    """1:1 precipitation (X- titrated with M+, e.g. Cl- with Ag+): pX and pM along the titration."""
    volumes = _volumes(v_max, step, points)

    def free(v: float) -> tuple[float, float]:
        """Free [X-] and [M+] after the titrant volume v (mol/L): the mass balance with the solubility product."""
        x_tot = analyte_conc * v0 / (v0 + v)
        m_tot = titrant_conc * v / (v0 + v)
        if x_tot * m_tot <= ksp:
            return x_tot, m_tot
        d = x_tot - m_tot
        x = (d + math.sqrt(d * d + 4 * ksp)) / 2 if d >= 0 else 2 * ksp / (-d + math.sqrt(d * d + 4 * ksp))
        return x, ksp / x

    p_x, p_m = [], []
    for v in volumes:
        x, m = free(v)
        p_x.append(round(-math.log10(x), 5) if x > 0 else None)
        p_m.append(round(-math.log10(m), 5) if m > 0 else None)
    v_e = analyte_conc * v0 / titrant_conc
    x_eq, m_eq = free(v_e)
    # independent check: at equivalence the solver must give [X-] = [M+] = sqrt(Ksp), i.e. pX = pKsp / 2
    p_x_eq = -math.log10(x_eq)
    return {"volumes_ml": volumes.round(6).tolist(), "pX": p_x, "pM": p_m, "equivalence_volume_ml": v_e,
            "pX_at_equivalence": p_x_eq,
            "check": {"pKsp_half": -math.log10(ksp) / 2, "pM_at_equivalence": -math.log10(m_eq),
                      "agrees": abs(p_x_eq + math.log10(ksp) / 2) < 1e-6 and abs(x_eq - m_eq) <= 1e-9 * x_eq},
            "notes": ["ideal; no complex formation (AgCl2-) or adsorption"]}


def titration_complexometric(metal_conc: float, ligand_conc: float, v0: float, v_max: float,
                             log_kf: float, ph: float | None = None, step: float | None = None,
                             points: Sequence[float] | None = None) -> dict:
    """Metal titrated with EDTA (1:1). With pH, Kf' = Kf · α(Y4-) from EDTA's pKa values (no auxiliary ligand)."""
    kf = 10 ** float(log_kf)
    notes = []
    if ph is not None:
        alpha = alpha_at("edta", float(ph))
        kf *= alpha
        notes.append(f"α(Y4-) at pH {ph:g} = {alpha:.3e}: conditional log Kf' = {math.log10(kf):.3f}")
    volumes = _volumes(v_max, step, points)
    p_m = []
    for v in volumes:
        m_tot = metal_conc * v0 / (v0 + v)
        l_tot = ligand_conc * v / (v0 + v)

        def excess(log_m: float) -> float:
            m = math.exp(log_m)
            return m + kf * m * l_tot / (1 + kf * m) - m_tot

        log_m = _bisection(excess, -230.0, math.log(m_tot) + 1e-9)
        p_m.append(round(-log_m / LN10, 5))
    v_e = metal_conc * v0 / ligand_conc
    c_eq = metal_conc * v0 / (v0 + v_e)
    log_m_eq = _bisection(lambda lm: math.exp(lm) + kf * math.exp(lm) * c_eq / (1 + kf * math.exp(lm)) - c_eq,
                          -230.0, math.log(c_eq) + 1e-9)
    p_eq = -log_m_eq / LN10
    approx = 0.5 * (math.log10(kf) - math.log10(c_eq))
    return {"volumes_ml": volumes.round(6).tolist(), "pM": p_m, "equivalence_volume_ml": v_e, "pM_at_equivalence": p_eq,
            "conditional_log_kf": math.log10(kf), "notes": notes + ["1:1 complex; no auxiliary complexing agent"],
            "check": {"pM_equivalence_approx": approx, "agrees": abs(p_eq - approx) < 0.05 or kf * c_eq < 1e4}}


# --------------------------------------------------------------------------- #
# End points of measured titration curves
# --------------------------------------------------------------------------- #

def end_point(volumes: Sequence[float], values: Sequence[float], gran: str = "none", v0: float | None = None,
              window: Sequence[float] = (0.3, 0.95)) -> dict:
    """
    End point(s) of a measured curve (pH or potential vs volume): maximum of the first derivative (parabolic
    refinement), zero crossing of the second derivative; Gran ("weak_acid": V·10^-pH vs V; "strong_acid":
    (V0 + V)·10^-pH vs V, titrant a strong base) on the points between window[0] and window[1] of the end point.
    """
    v = np.asarray([float(x) for x in volumes], dtype=float)
    y = np.asarray([float(x) for x in values], dtype=float)
    if v.size != y.size or v.size < 5:
        raise EquilibriumError("at least 5 (volume, reading) pairs of equal length are needed")
    order = np.argsort(v, kind="stable")
    v, y = v[order], y[order]
    unique, index = np.unique(v, return_inverse=True)
    if unique.size != v.size:                                # duplicates: averaged
        y = np.array([y[index == i].mean() for i in range(unique.size)])
        v = unique
    d1 = np.diff(y) / np.diff(v)
    vm = (v[:-1] + v[1:]) / 2
    i = int(np.argmax(np.abs(d1)))
    if 0 < i < d1.size - 1:
        y0, y1, y2 = abs(d1[i - 1]), abs(d1[i]), abs(d1[i + 1])
        denominator = y0 - 2 * y1 + y2
        shift = 0.5 * (y0 - y2) / denominator if denominator else 0.0
        v_first = float(vm[i] + shift * (vm[min(i + 1, vm.size - 1)] - vm[i]))
    else:
        v_first = float(vm[i])
    d2 = np.diff(d1) / np.diff(vm)
    v2 = (vm[:-1] + vm[1:]) / 2
    v_second = None
    best = None
    for k in range(d2.size - 1):
        if d2[k] == 0 or d2[k] * d2[k + 1] < 0:
            crossing = float(v2[k] - d2[k] * (v2[k + 1] - v2[k]) / (d2[k + 1] - d2[k])) if d2[k + 1] != d2[k] \
                else float(v2[k])
            if best is None or abs(crossing - v_first) < abs(best - v_first):
                best = crossing
    v_second = best
    result = {"first_derivative_max": v_first, "second_derivative_zero": v_second,
              "reading_at_end_point": float(np.interp(v_first, v, y)), "points": int(v.size)}
    estimates = [e for e in (v_first, v_second) if e is not None]
    if gran in ("weak_acid", "strong_acid"):
        low, high = window[0] * v_first, window[1] * v_first
        mask = (v >= low) & (v <= high)
        if mask.sum() >= 3:
            if gran == "weak_acid":
                g = v[mask] * 10 ** (-y[mask])
            else:
                if v0 is None:
                    raise EquilibriumError("the strong-acid Gran function needs the initial volume v0")
                g = (v0 + v[mask]) * 10 ** (-y[mask])
            slope, intercept = np.polyfit(v[mask], g, 1)
            if slope != 0:
                v_gran = float(-intercept / slope)
                result["gran"] = {"end_point": v_gran, "points_used": int(mask.sum()), "slope": float(slope)}
                estimates.append(v_gran)
                if gran == "weak_acid" and slope < 0:
                    result["gran"]["ka_estimate"] = float(-slope)
        else:
            result["gran"] = {"note": "fewer than 3 points before the end point in the window"}
    spread = (max(estimates) - min(estimates)) if len(estimates) > 1 else 0.0
    result["check"] = {"estimates": estimates, "spread": spread,
                       "agrees": spread <= 0.02 * max(abs(v_first), 1e-9) or spread <= float(np.median(np.diff(v)))}
    result["notes"] = ["derivatives amplify noise: take small increments near the end point; the methods should "
                       "agree within one increment"]
    return result


def titre(end_point_ml: float, titrant_conc: float, aliquot_ml: float, ratio: float = 1.0,
          u_end_point: float = 0.0, u_titrant_conc: float = 0.0, u_aliquot: float = 0.0) -> dict:
    """Analyte concentration = titrant conc x V(end point) x (mol analyte / mol titrant) / aliquot volume."""
    c = titrant_conc * end_point_ml * ratio / aliquot_ml
    relative = math.sqrt((u_end_point / end_point_ml) ** 2 + (u_titrant_conc / titrant_conc) ** 2 +
                         (u_aliquot / aliquot_ml) ** 2)
    return {"concentration": c, "standard_uncertainty": c * relative, "relative_uncertainty_percent": 100 * relative,
            "notes": ["uncertainties combined in quadrature (product / quotient, uncorrelated)"]}
