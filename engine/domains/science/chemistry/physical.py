"""
General and physical chemistry, laboratory helpers and water analysis, computed (SI inside, the user's units outside).

Quantities may be numbers in the documented default unit or strings with a unit ("1 atm", "25 °C", "250 mL",
"1.2 bar"): the converter knows pressure, volume, temperature, amount and mass units. Every function returns the
values with their units, the assumptions (ideal gas, ideal solution, 25 °C data...) and a "check" where a second,
independent way exists (the ideal gas law put back, a square multicomponent system solved directly as well as by
least squares, the two-point Arrhenius energy against the fitted one...).

Data tables (stated in every result that uses them): standard reduction potentials at 25 °C (CRC Handbook),
cryoscopic / ebullioscopic constants of common solvents, and the EU drinking-water parametric values
(Directive (EU) 2020/2184, Annex I): national transpositions may be stricter and the user must check the text in
force; nothing else is "remembered" (no thermodynamic database: ΔfH°, S°, ΔfG° values come from the user or a cited
source such as the NIST WebBook).
"""

from __future__ import annotations

import math
import re
from typing import Sequence

import numpy as np

R = 8.314462618                     # J mol-1 K-1
FARADAY = 96485.33212               # C mol-1
ZERO_C = 273.15
# A temperature given as a bare number is kelvin; below this it is almost surely meant in °C (25, 37, 100) and is
# refused with a request for the unit (cryogenic values are written with their unit: "77 K")
BARE_KELVIN_MIN = 150.0


class PhysicalError(ValueError):
    """A problem that cannot be computed as given (the message says why)."""


_UNITS = {
    "pressure": {"pa": 1.0, "kpa": 1e3, "mpa": 1e6, "hpa": 100.0, "bar": 1e5, "mbar": 100.0, "atm": 101325.0,
                 "mmhg": 133.322387415, "torr": 101325.0 / 760, "psi": 6894.757293168},
    "volume": {"m3": 1.0, "l": 1e-3, "dm3": 1e-3, "ml": 1e-6, "cm3": 1e-6, "ul": 1e-9, "µl": 1e-9},
    "amount": {"mol": 1.0, "mmol": 1e-3, "umol": 1e-6, "µmol": 1e-6, "kmol": 1e3},
    "mass": {"kg": 1.0, "g": 1e-3, "mg": 1e-6, "ug": 1e-9, "µg": 1e-9},
}
DEFAULT_UNITS = {"pressure": "atm", "volume": "l", "amount": "mol", "mass": "g", "temperature": "k"}


def to_si(value, kind: str) -> float:
    """A number (in DEFAULT_UNITS[kind]) or a "value unit" string, in SI (Pa, m3, mol, kg, K)."""
    if isinstance(value, (int, float)):
        number, unit = float(value), DEFAULT_UNITS[kind]
    else:
        match = re.fullmatch(r"\s*([-+]?[\d.]+(?:[eE][-+]?\d+)?)\s*([^\d\s].*?)?\s*", str(value))
        if not match:
            raise PhysicalError(f"cannot read the quantity {value!r}")
        number, unit = float(match.group(1)), (match.group(2) or DEFAULT_UNITS[kind])
    unit = unit.strip().lower().replace("°", "").replace(" ", "").replace("³", "3")
    if kind == "temperature":
        if isinstance(value, (int, float)) and number < BARE_KELVIN_MIN:
            # a bare 25 is kelvin here but °C for the pH operations: never guessed (nernst(T=25) would be 25 K)
            raise PhysicalError(f"temperature {number:g} without a unit: a bare number is read in kelvin and "
                                f"{number:g} K is implausible here. Write '{number:g} °C' or '{number:g} K'")
        if unit in ("k", "kelvin"):
            kelvin = number
        elif unit in ("c", "celsius", "degc"):
            kelvin = number + ZERO_C
        elif unit in ("f", "fahrenheit"):
            kelvin = (number - 32) * 5 / 9 + ZERO_C
        else:
            raise PhysicalError(f"unknown temperature unit {unit!r} (K, °C, °F)")
        if kelvin <= 0:
            raise PhysicalError("temperature at or below absolute zero")
        return kelvin
    factors = _UNITS[kind]
    if unit not in factors:
        raise PhysicalError(f"unknown {kind} unit {unit!r} ({', '.join(factors)})")
    return number * factors[unit]


# --------------------------------------------------------------------------- #
# Gases
# --------------------------------------------------------------------------- #

def ideal_gas(pressure=None, volume=None, amount=None, temperature=None) -> dict:
    """PV = nRT with exactly one of the four missing (defaults: atm, L, mol, K)."""
    given = {"pressure": pressure, "volume": volume, "amount": amount, "temperature": temperature}
    missing = [k for k, v in given.items() if v is None]
    if len(missing) != 1:
        raise PhysicalError("give exactly three of pressure, volume, amount, temperature")
    p = to_si(pressure, "pressure") if pressure is not None else None
    v = to_si(volume, "volume") if volume is not None else None
    n = to_si(amount, "amount") if amount is not None else None
    t = to_si(temperature, "temperature") if temperature is not None else None
    if p is None:
        p = n * R * t / v
    elif v is None:
        v = n * R * t / p
    elif n is None:
        n = p * v / (R * t)
    else:
        t = p * v / (n * R)
    return {"pressure": {"Pa": p, "kPa": p / 1e3, "bar": p / 1e5, "atm": p / 101325}, "volume": {"L": v * 1e3,
            "m3": v}, "amount_mol": n, "temperature": {"K": t, "°C": t - ZERO_C}, "solved_for": missing[0],
            "notes": ["ideal gas: fair below a few bar and well above the boiling point"],
            "check": {"pv_minus_nrt_relative": (p * v - n * R * t) / (p * v), "agrees": abs(p * v - n * R * t)
                      <= 1e-9 * p * v}}


def van_der_waals(amount, volume, temperature, a: float, b: float) -> dict:
    """P = nRT/(V - nb) - a n²/V², a in L² bar mol-2 and b in L mol-1 (as tabulated)."""
    n = to_si(amount, "amount")
    v_l = to_si(volume, "volume") * 1e3
    t = to_si(temperature, "temperature")
    r_lbar = R / 100.0                                         # 0.0831446 L bar mol-1 K-1
    if v_l <= n * b:
        raise PhysicalError("the volume is smaller than the excluded volume n·b")
    p = n * r_lbar * t / (v_l - n * b) - a * n * n / (v_l * v_l)
    ideal = n * r_lbar * t / v_l
    return {"pressure_bar": p, "ideal_pressure_bar": ideal, "compressibility_Z": p * v_l / (n * r_lbar * t),
            "notes": ["a and b from the user's table (L² bar mol-2, L mol-1)"]}


def combined_gas(p1=None, v1=None, t1=None, p2=None, v2=None, t2=None) -> dict:
    """P1 V1 / T1 = P2 V2 / T2 (fixed amount); one value missing; units as given (T converted to K)."""
    values = {"p1": p1, "v1": v1, "t1": t1, "p2": p2, "v2": v2, "t2": t2}
    missing = [k for k, v in values.items() if v is None]
    if len(missing) != 1:
        raise PhysicalError("give five of p1, v1, t1, p2, v2, t2")
    pv = {k: (to_si(v, "pressure") if k[0] == "p" else to_si(v, "volume") if k[0] == "v" else to_si(v, "temperature"))
          for k, v in values.items() if v is not None}
    name = missing[0]
    if name == "p1":
        pv[name] = pv["p2"] * pv["v2"] / pv["t2"] * pv["t1"] / pv["v1"]
    elif name == "v1":
        pv[name] = pv["p2"] * pv["v2"] / pv["t2"] * pv["t1"] / pv["p1"]
    elif name == "t1":
        pv[name] = pv["p1"] * pv["v1"] / (pv["p2"] * pv["v2"] / pv["t2"])
    elif name == "p2":
        pv[name] = pv["p1"] * pv["v1"] / pv["t1"] * pv["t2"] / pv["v2"]
    elif name == "v2":
        pv[name] = pv["p1"] * pv["v1"] / pv["t1"] * pv["t2"] / pv["p2"]
    else:
        pv[name] = pv["p2"] * pv["v2"] / (pv["p1"] * pv["v1"] / pv["t1"])
    value = pv[name]
    shown = ({"Pa": value, "kPa": value / 1e3, "atm": value / 101325} if name[0] == "p" else
             {"L": value * 1e3, "mL": value * 1e6} if name[0] == "v" else {"K": value, "°C": value - ZERO_C})
    return {"solved_for": name, "value": shown,
            "check": {"agrees": math.isclose(pv["p1"] * pv["v1"] / pv["t1"], pv["p2"] * pv["v2"] / pv["t2"],
                                             rel_tol=1e-12)}}


# --------------------------------------------------------------------------- #
# Thermochemistry
# --------------------------------------------------------------------------- #

def gibbs(delta_h_kj: float, delta_s_j: float, temperature=298.15) -> dict:
    """ΔG = ΔH - TΔS, K = exp(-ΔG/RT), the temperature where ΔG changes sign."""
    t = to_si(temperature, "temperature")
    dg = delta_h_kj - t * delta_s_j / 1000
    ln_k = -dg * 1000 / (R * t)
    ln_k_direct = -delta_h_kj * 1000 / (R * t) + delta_s_j / R
    crossover = delta_h_kj * 1000 / delta_s_j if delta_s_j else None
    # An independent route (the old check rewrote the same formula): Gibbs-Helmholtz, d(ΔG/T)/d(1/T) = ΔH, taken
    # numerically on ΔG(T) itself, recovers ΔH only if ΔG mixes the kJ and J and the kelvins correctly
    step = max(t * 1e-4, 1e-3)
    g_over_t = [(delta_h_kj - x * delta_s_j / 1000) / x for x in (t - step, t + step)]
    dh_back = (g_over_t[1] - g_over_t[0]) / (1 / (t + step) - 1 / (t - step))
    agrees = math.isclose(ln_k, ln_k_direct, rel_tol=1e-9, abs_tol=1e-9) and \
        math.isclose(dh_back, delta_h_kj, rel_tol=1e-6, abs_tol=1e-6)
    return {"delta_g_kj_per_mol": dg, "K": math.exp(ln_k) if ln_k < 700 else math.inf, "log10_K": ln_k / math.log(10),
            "temperature_K": t, "spontaneous": dg < 0,
            "sign_change_at_K": crossover if crossover and crossover > 0 else None,
            "notes": ["ΔH and ΔS assumed constant with temperature"],
            "check": {"method": "Gibbs-Helmholtz: d(ΔG/T)/d(1/T) recovers ΔH", "dH_from_dG_kj": dh_back,
                      "ln_K_from_dH_dS": ln_k_direct, "agrees": agrees}}


def hess(steps: Sequence[dict]) -> dict:
    """Σ factor · ΔH of the given steps (kJ/mol): a step reversed has factor -1."""
    total = 0.0
    lines = []
    for step in steps:
        factor, dh = float(step.get("factor", 1)), float(step["dH"])
        total += factor * dh
        lines.append({"reaction": step.get("reaction", ""), "dH": dh, "factor": factor, "contribution": factor * dh})
    return {"delta_h_kj_per_mol": total, "steps": lines}


def reaction_from_formation(species: Sequence[dict], temperature=298.15) -> dict:
    """
    species: [{"name", "coefficient" (negative for reactants), "dHf" kJ/mol, "S" J/mol/K, "dGf" kJ/mol}] (values from
    the user / a cited table). ΔrX = Σ ν X; ΔrG checked against ΔrH - TΔrS when both are given.
    """
    t = to_si(temperature, "temperature")
    sums = {}
    for key in ("dHf", "S", "dGf"):
        if all(key in s for s in species):
            sums[key] = sum(float(s["coefficient"]) * float(s[key]) for s in species)
    result = {"delta_r_H_kj": sums.get("dHf"), "delta_r_S_j_per_K": sums.get("S"), "delta_r_G_kj": sums.get("dGf")}
    if "dHf" in sums and "S" in sums:
        result["delta_r_G_from_H_S_kj"] = sums["dHf"] - t * sums["S"] / 1000
        if "dGf" in sums:
            result["check"] = {"agrees": abs(result["delta_r_G_from_H_S_kj"] - sums["dGf"]) < 0.5,
                               "difference_kj": result["delta_r_G_from_H_S_kj"] - sums["dGf"]}
    return result


def vant_hoff(k1: float, t1, t2, delta_h_kj: float) -> dict:
    a, b = to_si(t1, "temperature"), to_si(t2, "temperature")
    ln_ratio = -delta_h_kj * 1000 / R * (1 / b - 1 / a)
    return {"K2": k1 * math.exp(ln_ratio), "notes": ["ΔH° assumed constant between the two temperatures"]}


def clausius_clapeyron(p1, t1, t2, delta_h_vap_kj: float) -> dict:
    p = to_si(p1, "pressure")
    a, b = to_si(t1, "temperature"), to_si(t2, "temperature")
    p2 = p * math.exp(-delta_h_vap_kj * 1000 / R * (1 / b - 1 / a))
    return {"p2_Pa": p2, "p2_kPa": p2 / 1e3, "p2_mmHg": p2 / 133.322387415,
            "notes": ["ΔHvap assumed constant; ideal vapour"]}


# --------------------------------------------------------------------------- #
# Kinetics
# --------------------------------------------------------------------------- #

def _fit(x: np.ndarray, y: np.ndarray) -> tuple[float, float, float]:
    slope, intercept = np.polyfit(x, y, 1)
    predicted = slope * x + intercept
    ss_res = float(((y - predicted) ** 2).sum())
    ss_tot = float(((y - y.mean()) ** 2).sum())
    return float(slope), float(intercept), 1 - ss_res / ss_tot if ss_tot else 1.0


def rate_law(times: Sequence[float], concentrations: Sequence[float]) -> dict:
    """Integrated rate laws of order 0, 1 and 2 fitted to [A](t); the best R² is reported with k and the half-life."""
    t = np.asarray([float(v) for v in times], dtype=float)
    c = np.asarray([float(v) for v in concentrations], dtype=float)
    if t.size != c.size or t.size < 3:
        raise PhysicalError("at least 3 (time, concentration) pairs")
    if np.any(c <= 0):
        raise PhysicalError("concentrations must be positive")
    c0 = float(c[np.argmin(t)])
    fits = {}
    slope, intercept, r2 = _fit(t, c)
    fits["0"] = {"k": -slope, "r2": r2, "plot": "[A] vs t", "half_life": c0 / (2 * -slope) if slope < 0 else None}
    slope, intercept, r2 = _fit(t, np.log(c))
    fits["1"] = {"k": -slope, "r2": r2, "plot": "ln[A] vs t", "half_life": math.log(2) / -slope if slope < 0 else None}
    slope, intercept, r2 = _fit(t, 1 / c)
    fits["2"] = {"k": slope, "r2": r2, "plot": "1/[A] vs t", "half_life": 1 / (slope * c0) if slope > 0 else None}
    best = max(fits, key=lambda k: fits[k]["r2"])
    ranked = sorted((f["r2"] for f in fits.values()), reverse=True)
    observed = None
    if c.min() <= c0 / 2:
        order = np.argsort(t)
        ts, cs = t[order], c[order]
        k = int(np.argmax(cs <= c0 / 2))
        if k > 0:
            observed = float(np.interp(c0 / 2, [cs[k], cs[k - 1]], [ts[k], ts[k - 1]]))
    return {"fits": fits, "best_order": int(best), "k": fits[best]["k"], "half_life": fits[best]["half_life"],
            "notes": ["units of k follow the data: order 0 conc/time, order 1 1/time, order 2 1/(conc·time)",
                      "an order is supported when its R² clearly exceeds the others AND the residuals show no trend"],
            "check": {"r2_margin_over_next": ranked[0] - ranked[1], "observed_half_life": observed,
                      "agrees": observed is None or fits[best]["half_life"] is None or
                      abs(observed - fits[best]["half_life"]) <= 0.1 * fits[best]["half_life"]}}


def arrhenius(temperatures: Sequence, rate_constants: Sequence[float]) -> dict:
    """ln k = ln A - Ea / (R T): Ea (kJ/mol) and A from a straight-line fit; checked by the two-point formula."""
    t = np.asarray([to_si(v, "temperature") for v in temperatures], dtype=float)
    k = np.asarray([float(v) for v in rate_constants], dtype=float)
    if t.size != k.size or t.size < 2 or np.any(k <= 0):
        raise PhysicalError("at least two (T, k > 0) pairs")
    if t.size == 2:
        slope = (math.log(k[1]) - math.log(k[0])) / (1 / t[1] - 1 / t[0])
        intercept, r2 = math.log(k[0]) - slope / t[0], 1.0
    else:
        slope, intercept, r2 = _fit(1 / t, np.log(k))
    ea = -slope * R / 1000
    lo, hi = int(np.argmin(t)), int(np.argmax(t))
    two_point = R * math.log(k[hi] / k[lo]) / (1 / t[lo] - 1 / t[hi]) / 1000
    return {"activation_energy_kj_per_mol": ea, "pre_exponential_A": math.exp(intercept), "r2": r2,
            "check": {"two_point_Ea_kj": two_point, "agrees": abs(two_point - ea) <= 0.1 * abs(ea) + 1e-9}}


# --------------------------------------------------------------------------- #
# Electrochemistry
# --------------------------------------------------------------------------- #

# Standard reduction potentials, V vs SHE, 25 °C (CRC Handbook of Chemistry and Physics)
STANDARD_POTENTIALS = {
    "F2/F-": (2.866, 2), "H2O2/H2O": (1.776, 2), "Ce4+/Ce3+": (1.72, 1), "Au3+/Au": (1.498, 3),
    "MnO4-/Mn2+": (1.507, 5), "Cl2/Cl-": (1.358, 2), "O2/H2O": (1.229, 4), "Br2/Br-": (1.066, 2),
    "Ag+/Ag": (0.7996, 1), "Fe3+/Fe2+": (0.771, 1), "I2/I-": (0.5355, 2), "Cu+/Cu": (0.521, 1),
    "Cu2+/Cu": (0.3419, 2), "AgCl/Ag": (0.22233, 1), "Sn4+/Sn2+": (0.151, 2), "H+/H2": (0.0, 2),
    "Pb2+/Pb": (-0.1262, 2), "Sn2+/Sn": (-0.1375, 2), "Ni2+/Ni": (-0.257, 2), "Co2+/Co": (-0.28, 2),
    "Cd2+/Cd": (-0.4030, 2), "Fe2+/Fe": (-0.447, 2), "Zn2+/Zn": (-0.7618, 2), "Al3+/Al": (-1.662, 3),
    "Mg2+/Mg": (-2.372, 2), "Na+/Na": (-2.71, 1), "Ca2+/Ca": (-2.868, 2), "K+/K": (-2.931, 1),
    "Li+/Li": (-3.0401, 1),
}
POTENTIALS_SOURCE = "CRC Handbook of Chemistry and Physics, standard reduction potentials at 25 °C"


def _couple(value) -> tuple[float, int | None, str]:
    if isinstance(value, (int, float)):
        return float(value), None, f"{value} V"
    key = str(value).replace(" ", "")
    for name, (e0, n) in STANDARD_POTENTIALS.items():
        if name.lower() == key.lower():
            return e0, n, name
    raise PhysicalError(f"unknown couple {value!r}: give E° in volts or one of {', '.join(STANDARD_POTENTIALS)}")


def cell(cathode, anode, n: int | None = None, temperature=298.15, reaction_quotient: float | None = None) -> dict:
    """Galvanic cell: E°cell = E°(cathode) - E°(anode), ΔG° = -nFE°, K, and E by Nernst when Q is given."""
    e_cat, n_cat, name_cat = _couple(cathode)
    e_an, n_an, name_an = _couple(anode)
    if n is None:
        if n_cat is None or n_an is None:
            raise PhysicalError("give n, the electrons exchanged in the balanced cell reaction")
        n = n_cat * n_an // math.gcd(n_cat, n_an)
    t = to_si(temperature, "temperature")
    e_cell = e_cat - e_an
    dg = -n * FARADAY * e_cell / 1000
    ln_k = n * FARADAY * e_cell / (R * t)
    result = {"cathode": name_cat, "anode": name_an, "n": n, "E0_cell_V": e_cell, "delta_g0_kj": dg,
              "log10_K": ln_k / math.log(10), "spontaneous": e_cell > 0, "source": POTENTIALS_SOURCE,
              "notes": ["standard states (1 M, 1 bar, 25 °C); formal potentials in a real medium differ"],
              "check": {"log10_K_from_dG": -dg * 1000 / (R * t) / math.log(10),
                        "agrees": math.isclose(-dg * 1000 / (R * t), ln_k, rel_tol=1e-12, abs_tol=1e-12)}}
    if reaction_quotient is not None:
        result["E_cell_V"] = e_cell - R * t / (n * FARADAY) * math.log(float(reaction_quotient))
    return result


def nernst(e0, n: int, reaction_quotient: float, temperature=298.15) -> dict:
    e, n_table, name = _couple(e0)
    t = to_si(temperature, "temperature")
    value = e - R * t / (int(n) * FARADAY) * math.log(float(reaction_quotient))
    slope = R * t * math.log(10) / (int(n) * FARADAY)
    return {"couple": name, "E_V": value, "slope_V_per_decade": slope,
            "check": {"E_log10_form": e - slope * math.log10(float(reaction_quotient)),
                      "agrees": math.isclose(value, e - slope * math.log10(float(reaction_quotient)), abs_tol=1e-12)}}


# --------------------------------------------------------------------------- #
# Colligative properties
# --------------------------------------------------------------------------- #

# solvent -> (Kf, Kb) in K kg mol-1
SOLVENTS = {"water": (1.86, 0.512), "benzene": (5.12, 2.53), "cyclohexane": (20.0, 2.79), "camphor": (37.7, 5.95),
            "acetic acid": (3.90, 3.07), "chloroform": (4.68, 3.63), "ethanol": (1.99, 1.22)}


def colligative(molality: float | None = None, solvent: str = "water", vant_hoff_i: float = 1.0,
                kf: float | None = None, kb: float | None = None, molarity: float | None = None,
                temperature=298.15) -> dict:
    """Freezing-point depression, boiling-point elevation (from the molality) and osmotic pressure (molarity)."""
    constants = SOLVENTS.get(str(solvent).lower())
    kf = kf if kf is not None else (constants[0] if constants else None)
    kb = kb if kb is not None else (constants[1] if constants else None)
    result = {"solvent": solvent, "i": vant_hoff_i, "notes": ["dilute ideal solutions; i is the ideal van 't Hoff "
                                                              "factor unless measured"]}
    if molality is not None:
        if kf is not None:
            result["freezing_point_depression_K"] = vant_hoff_i * kf * molality
        if kb is not None:
            result["boiling_point_elevation_K"] = vant_hoff_i * kb * molality
    if molarity is not None:
        t = to_si(temperature, "temperature")
        pressure = vant_hoff_i * molarity * 1000 * R * t
        result["osmotic_pressure"] = {"Pa": pressure, "kPa": pressure / 1e3, "atm": pressure / 101325}
    return result


def molar_mass_from_freezing(delta_t: float, solute_g: float, solvent_kg: float, kf: float = 1.86,
                             vant_hoff_i: float = 1.0) -> dict:
    molality = delta_t / (vant_hoff_i * kf)
    return {"molality": molality, "molar_mass_g_per_mol": solute_g / (molality * solvent_kg)}


# --------------------------------------------------------------------------- #
# Spectrophotometry
# --------------------------------------------------------------------------- #

def beer_lambert(absorbance: float | None = None, epsilon: float | None = None, path_cm: float = 1.0,
                 concentration: float | None = None, transmittance_percent: float | None = None) -> dict:
    """A = ε b c (one of A, ε, c missing); A from %T when given (A = 2 - log10 %T)."""
    if transmittance_percent is not None:
        absorbance = 2 - math.log10(float(transmittance_percent))
    values = {"absorbance": absorbance, "epsilon": epsilon, "concentration": concentration}
    missing = [k for k, v in values.items() if v is None]
    if len(missing) != 1:
        raise PhysicalError("give two of absorbance (or transmittance_percent), epsilon, concentration")
    if absorbance is None:
        absorbance = epsilon * path_cm * concentration
    elif epsilon is None:
        epsilon = absorbance / (path_cm * concentration)
    else:
        concentration = absorbance / (epsilon * path_cm)
    notes = ["units: ε in L mol-1 cm-1 with c in mol/L and b in cm"]
    if absorbance > 1.5 or absorbance < 0.1:
        notes.append("absorbance outside about 0.1-1.5: photometric error grows (dilute or change the path)")
    return {"absorbance": absorbance, "epsilon": epsilon, "path_cm": path_cm, "concentration": concentration,
            "transmittance_percent": 100 * 10 ** (-absorbance), "solved_for": missing[0], "notes": notes}


def multicomponent(epsilons: Sequence[Sequence[float]], absorbances: Sequence[float], path_cm: float = 1.0) -> dict:
    """
    Mixture analysis: A(λ) = b Σ ε_i(λ) c_i at several wavelengths (rows) for the components (columns), solved by
    least squares; with as many wavelengths as components the direct solution is the check.
    """
    e = np.asarray(epsilons, dtype=float) * float(path_cm)
    a = np.asarray(absorbances, dtype=float)
    if e.ndim != 2 or e.shape[0] != a.size:
        raise PhysicalError("epsilons: one row per wavelength (one value per component), absorbances: one per row")
    if e.shape[0] < e.shape[1]:
        raise PhysicalError("at least as many wavelengths as components")
    c, *_ = np.linalg.lstsq(e, a, rcond=None)
    residuals = a - e @ c
    condition = float(np.linalg.cond(e))
    check = {"condition_number": condition}
    if e.shape[0] == e.shape[1]:
        direct = np.linalg.solve(e, a)
        check.update({"direct_solution": direct.tolist(), "agrees": bool(np.allclose(direct, c, rtol=1e-9))})
    else:
        normal = np.linalg.solve(e.T @ e, e.T @ a)
        check.update({"normal_equations": normal.tolist(), "agrees": bool(np.allclose(normal, c, rtol=1e-6))})
    notes = []
    if condition > 100:
        notes.append("ill-conditioned: the spectra are too similar at these wavelengths, choose wavelengths where "
                     "they differ")
    return {"concentrations": c.tolist(), "residuals": residuals.tolist(), "notes": notes, "check": check}


# --------------------------------------------------------------------------- #
# Laboratory helpers
# --------------------------------------------------------------------------- #

def prepare_solution(concentration: float, volume, molar_mass: float, purity_percent: float = 100.0,
                     stock_percent_w_w: float | None = None, stock_density_g_ml: float | None = None) -> dict:
    """Mass to weigh (solid) or volume of a concentrated reagent (w/w % and density) for `concentration` mol/L."""
    v_l = to_si(volume, "volume") * 1e3
    moles = concentration * v_l
    mass = moles * molar_mass / (purity_percent / 100)
    result = {"moles": moles, "volume_L": v_l, "molar_mass": molar_mass}
    if stock_percent_w_w is not None and stock_density_g_ml is not None:
        stock_molarity = 10 * stock_percent_w_w * stock_density_g_ml / molar_mass
        result.update({"stock_molarity": stock_molarity, "stock_volume_mL": moles / stock_molarity * 1000,
                       "how": "add the acid / reagent to water, never water to the concentrated acid"})
        result["check"] = {"mass_of_solute_g": moles * molar_mass,
                           "mass_from_stock_g": moles / stock_molarity * 1000 * stock_density_g_ml *
                           stock_percent_w_w / 100}
        result["check"]["agrees"] = math.isclose(result["check"]["mass_of_solute_g"],
                                                 result["check"]["mass_from_stock_g"], rel_tol=1e-9)
    else:
        result.update({"mass_to_weigh_g": mass, "purity_percent": purity_percent,
                       "how": "weigh, dissolve in less than the final volume, bring to the mark in a volumetric "
                              "flask"})
    return result


def dilution(c1: float | None = None, v1: float | None = None, c2: float | None = None,
             v2: float | None = None) -> dict:
    values = {"c1": c1, "v1": v1, "c2": c2, "v2": v2}
    missing = [k for k, v in values.items() if v is None]
    if len(missing) != 1:
        raise PhysicalError("give three of c1, v1, c2, v2 (same units on both sides)")
    if c1 is None:
        c1 = c2 * v2 / v1
    elif v1 is None:
        v1 = c2 * v2 / c1
    elif c2 is None:
        c2 = c1 * v1 / v2
    else:
        v2 = c1 * v1 / c2
    if c2 > c1:
        raise PhysicalError("a dilution cannot raise the concentration")
    return {"c1": c1, "v1": v1, "c2": c2, "v2": v2, "solvent_to_add": v2 - v1, "solved_for": missing[0]}


def dilution_series(stock: float, factor: float, steps: int, final_volume: float) -> dict:
    """Serial dilution: each step takes final_volume / factor of the previous solution and fills to final_volume."""
    if factor <= 1 or steps < 1:
        raise PhysicalError("factor > 1 and at least one step")
    transfer = final_volume / factor
    rows = [{"step": i + 1, "concentration": stock / factor ** (i + 1), "transfer": transfer,
             "diluent": final_volume - transfer} for i in range(int(steps))]
    return {"steps": rows, "notes": ["serial dilutions propagate the pipetting error of every step"]}


def convert_concentration(value: float, from_unit: str, to_unit: str, molar_mass: float | None = None,
                          density_g_ml: float | None = None) -> dict:
    """Between mol/L, mmol/L, µmol/L, g/L, mg/L (= ppm in dilute water), µg/L (ppb), % w/v and % w/w (density)."""
    grams_per_litre = {"g/l": 1.0, "mg/l": 1e-3, "ppm": 1e-3, "ug/l": 1e-6, "µg/l": 1e-6, "ppb": 1e-6,
                       "%w/v": 10.0}
    molar = {"mol/l": 1.0, "m": 1.0, "mmol/l": 1e-3, "mm": 1e-3, "umol/l": 1e-6, "µmol/l": 1e-6, "µm": 1e-6}

    def to_gl(number: float, unit: str) -> float:
        key = unit.lower().replace(" ", "")
        if key in grams_per_litre:
            return number * grams_per_litre[key]
        if key in molar:
            if not molar_mass:
                raise PhysicalError("molar mass needed between molar and mass units")
            return number * molar[key] * molar_mass
        if key == "%w/w":
            if not density_g_ml:
                raise PhysicalError("density (g/mL) needed for % w/w")
            return number * density_g_ml * 10
        raise PhysicalError(f"unknown unit {unit!r}")

    gl = to_gl(float(value), from_unit)
    one = to_gl(1.0, to_unit)
    notes = []
    if any(u.lower().startswith("pp") for u in (from_unit, to_unit)):
        notes.append("ppm = mg/L and ppb = µg/L only for dilute aqueous solutions (density 1 g/mL)")
    return {"value": gl / one, "unit": to_unit, "g_per_l": gl, "notes": notes}


def water_hardness(calcium_mg_l: float, magnesium_mg_l: float) -> dict:
    """Total hardness as mg/L CaCO3, French degrees (°f = 10 mg/L CaCO3) and German degrees (°dH = 10 mg/L CaO)."""
    from engine.domains.science.chemistry.formula import molar_mass

    m_ca, m_mg = molar_mass("Ca")["molar_mass_g_per_mol"], molar_mass("Mg")["molar_mass_g_per_mol"]
    m_caco3, m_cao = molar_mass("CaCO3")["molar_mass_g_per_mol"], molar_mass("CaO")["molar_mass_g_per_mol"]
    mmol = calcium_mg_l / m_ca + magnesium_mg_l / m_mg
    caco3 = mmol * m_caco3
    return {"hardness_mmol_per_l": mmol, "mg_per_l_CaCO3": caco3, "french_degrees": caco3 / 10,
            "german_degrees": mmol * m_cao / 10,
            "class": "soft" if caco3 < 150 else "medium" if caco3 < 300 else "hard",
            "notes": ["classes are indicative (no single legal scale)"]}


# Directive (EU) 2020/2184, Annex I (parametric values; the transitional values are noted)
EU_DRINKING_WATER = {
    "nitrate": (50, "mg/L"), "nitrite": (0.50, "mg/L"), "arsenic": (10, "µg/L"),
    "lead": (5, "µg/L (10 µg/L until 12 January 2036)"), "cadmium": (5, "µg/L"),
    "chromium": (25, "µg/L (50 µg/L until 12 January 2036)"), "copper": (2.0, "mg/L"), "mercury": (1, "µg/L"),
    "nickel": (20, "µg/L"), "fluoride": (1.5, "mg/L"), "boron": (1.5, "mg/L"), "antimony": (10, "µg/L"),
    "selenium": (20, "µg/L"), "uranium": (30, "µg/L"), "bromate": (10, "µg/L"), "cyanide": (50, "µg/L"),
    "benzene": (1.0, "µg/L"), "1,2-dichloroethane": (3.0, "µg/L"), "vinyl chloride": (0.50, "µg/L"),
    "trihalomethanes total": (100, "µg/L"), "pesticides (each)": (0.10, "µg/L"), "pesticides total": (0.50, "µg/L"),
    "pfas total": (0.50, "µg/L"), "sum of pfas": (0.10, "µg/L"), "benzo(a)pyrene": (0.010, "µg/L"),
    "ammonium": (0.50, "mg/L (indicator)"), "chloride": (250, "mg/L (indicator)"),
    "sulfate": (250, "mg/L (indicator)"), "sodium": (200, "mg/L (indicator)"), "iron": (200, "µg/L (indicator)"),
    "manganese": (50, "µg/L (indicator)"), "aluminium": (200, "µg/L (indicator)"),
    "conductivity": (2500, "µS/cm at 20 °C (indicator)"), "ph": ("6.5-9.5", "(indicator)"),
}
EU_DRINKING_WATER_SOURCE = ("Directive (EU) 2020/2184, Annex I — check the national transposition in force "
                            "(Italy: D.Lgs. 18/2023), which may add parameters or stricter values")


def drinking_water_limits(parameters: Sequence[str] | None = None, measured: dict | None = None) -> dict:
    """The EU parametric values, and the comparison of measured values given in the same unit."""
    table = EU_DRINKING_WATER
    keys = [p.lower() for p in parameters] if parameters else list(table)
    unknown = [k for k in keys if k not in table]
    rows = [{"parameter": k, "limit": table[k][0], "unit": table[k][1]} for k in keys if k in table]
    for row in rows:
        value = (measured or {}).get(row["parameter"])
        if value is not None and isinstance(row["limit"], (int, float)):
            row["measured"] = value
            row["exceeds"] = float(value) > float(row["limit"])
    return {"limits": rows, "unknown_parameters": unknown, "source": EU_DRINKING_WATER_SOURCE,
            "notes": ["compare in the unit of the limit; a single result above the limit needs confirmation "
                      "(measurement uncertainty, sampling)"]}
