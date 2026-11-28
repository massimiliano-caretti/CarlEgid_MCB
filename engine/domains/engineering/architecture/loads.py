"""
Actions on buildings (NTC 2018 ch. 2 and 3):

  combinations    ULS fundamental (A1 STR, A2 GEO, EQU), SLS characteristic / frequent / quasi-permanent, seismic and
                  the seismic masses, each variable action taken as leading in turn (Tab. 2.5.I ψ, Tab. 2.6.I γ)
  imposed_load    Tab. 3.1.II imposed loads by category of use (qk, Qk, Hk)
  snow_load       §3.4: qs = μi·qsk·CE·Ct with qsk from the zone and the altitude, μ1 of a pitched roof
  wind_pressure   §3.3: vb from the zone and the altitude, return-period factor cr, exposure coefficient ce(z) of the
                  exposure category, p = qr·ce·cp·cd

All loads of one combination are in the same unit (kN/m², kN/m, kN...: `unit`), and assumed to act in the same
direction (unfavourable); permanent actions that are favourable must be checked with the γ of the favourable column.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from engine.domains.engineering.architecture import PROFESSIONAL_NOTE, ArchitectureError
from engine.domains.engineering.architecture.inputs import deg
from engine.domains.engineering.mechanics.units import convert, parse, q

# Tab. 2.5.I: category -> (label, ψ0, ψ1, ψ2)
PSI = {
    "A": ("residential", 0.7, 0.5, 0.3), "B": ("offices", 0.7, 0.5, 0.3),
    "C": ("crowding areas", 0.7, 0.7, 0.6), "D": ("shopping areas", 0.7, 0.7, 0.6),
    "E": ("storage, industrial (≥ 6 kN/m²)", 1.0, 0.9, 0.8), "F": ("vehicle traffic ≤ 30 kN", 0.7, 0.7, 0.6),
    "G": ("vehicle traffic 30-160 kN", 0.7, 0.5, 0.3), "H": ("roofs for maintenance only", 0.0, 0.0, 0.0),
    "wind": ("wind", 0.6, 0.2, 0.0), "snow": ("snow, altitude ≤ 1000 m", 0.5, 0.2, 0.0),
    "snow_high": ("snow, altitude > 1000 m", 0.7, 0.5, 0.2), "temperature": ("temperature", 0.6, 0.5, 0.0),
}
# Tab. 2.6.I partial factors (unfavourable, favourable)
GAMMA = {"A1": {"G1": (1.3, 1.0), "G2": (1.5, 0.8), "Q": (1.5, 0.0)},
         "A2": {"G1": (1.0, 1.0), "G2": (1.3, 0.8), "Q": (1.3, 0.0)},
         "EQU": {"G1": (1.1, 0.9), "G2": (1.5, 0.8), "Q": (1.5, 0.0)}}
# Tab. 3.1.II: category -> (description, qk kN/m², Qk kN, Hk kN/m)
IMPOSED = {
    "A": ("residential rooms and services", 2.00, 2.00, 1.00),
    "A_stairs": ("residential stairs, balconies, landings", 4.00, 4.00, 2.00),
    "B1": ("offices not open to the public", 2.00, 2.00, 1.00),
    "B2": ("offices open to the public", 3.00, 2.00, 1.00),
    "C1": ("areas with tables (schools, cafés, restaurants, banks...)", 3.00, 3.00, 1.00),
    "C2": ("areas with fixed seats (churches, theatres, cinemas, lecture halls...)", 4.00, 4.00, 2.00),
    "C3": ("areas without obstacles (museums, exhibitions, stations, public stairs...)", 5.00, 5.00, 3.00),
    "D1": ("shops", 4.00, 4.00, 2.00), "D2": ("shopping centres, markets, department stores", 5.00, 5.00, 2.00),
    "E1": ("storage, libraries, archives, warehouses (minimum)", 6.00, 7.00, 1.00),
    "F": ("garages and traffic of vehicles ≤ 30 kN", 2.50, 20.00, 1.00),
    "H": ("roofs accessible for maintenance only", 0.50, 1.20, 1.00),
}
# §3.4.2 snow zones: zone -> (qsk up to 200 m, coefficient, altitude scale)
SNOW = {"I-Alpina": (1.50, 1.39, 728.0), "I-Mediterranea": (1.50, 1.35, 602.0), "II": (1.00, 0.85, 481.0),
        "III": (0.60, 0.51, 481.0)}
EXPOSURE_SNOW = {"windswept": 0.9, "normal": 1.0, "sheltered": 1.1}
# Tab. 3.3.I wind zones: zone -> (vb0 m/s, a0 m, ks, regions)
WIND = {
    1: (25, 1000, 0.40, "Valle d'Aosta, Piemonte, Lombardia, Trentino Alto Adige, Veneto, Friuli Venezia Giulia "
                        "(except the province of Trieste)"),
    2: (25, 750, 0.45, "Emilia Romagna"),
    3: (27, 500, 0.37, "Toscana, Marche, Umbria, Lazio, Abruzzo, Molise, Puglia, Campania, Basilicata, Calabria "
                       "(except the province of Reggio Calabria)"),
    4: (28, 500, 0.36, "Sicilia and the province of Reggio Calabria"),
    5: (28, 750, 0.40, "Sardegna (east of the line Capo Teulada - Isola di Maddalena)"),
    6: (28, 500, 0.36, "Sardegna (west of the line Capo Teulada - Isola di Maddalena)"),
    7: (28, 1000, 0.54, "Liguria"),
    8: (30, 1500, 0.50, "province of Trieste"),
    9: (31, 500, 0.32, "islands (except Sicilia and Sardegna) and open sea"),
}
# Tab. 3.3.II exposure categories: (kr, z0 m, zmin m)
EXPOSURE_WIND = {"I": (0.17, 0.01, 2.0), "II": (0.19, 0.05, 4.0), "III": (0.20, 0.10, 5.0), "IV": (0.22, 0.30, 8.0),
                 "V": (0.23, 0.70, 12.0)}
RHO_AIR = 1.25


def _value(value: Any, unit: str, name: str) -> float:
    number, given = parse(value)
    if not given or given.replace(" ", "") == unit.replace(" ", ""):
        return number
    return float(convert(value, unit)["value"])


def combinations(G1: Any, G2: Any = 0, variable: Sequence[dict] = (), unit: str = "kN/m2",
                 G2_defined: bool = False) -> dict:
    """
    NTC 2018 §2.5.3 combinations of permanent G1 (structural), G2 (non-structural) and variable actions
    [{name, category (Tab. 2.5.I key: A..H, wind, snow, snow_high, temperature), value}] in one unit.
    G2_defined: G2 fully defined (γG2 = γG1, NTC Tab. 2.6.I note).
    """
    g1, g2 = _value(G1, unit, "G1"), _value(G2, unit, "G2")
    loads = []
    for item in variable:
        category = str(item.get("category") or "").strip()
        key = next((k for k in PSI if k.lower() == category.lower()), None)
        if key is None:
            raise ArchitectureError(f"category {category!r}: one of {', '.join(PSI)}")
        loads.append({"name": str(item.get("name") or PSI[key][0]), "category": key,
                      "value": _value(item.get("value", 0), unit, "Q"), "psi": PSI[key][1:]})
    results: dict[str, Any] = {}
    for label, factors in GAMMA.items():
        g_g2 = factors["G1"][0] if G2_defined else factors["G2"][0]
        base = factors["G1"][0] * g1 + g_g2 * g2
        best = {"value": base, "leading": None}
        for lead in loads or [None]:
            total = base
            if lead is not None:
                total += factors["Q"][0] * lead["value"]
                total += sum(factors["Q"][0] * o["psi"][0] * o["value"] for o in loads if o is not lead)
            if total >= best["value"]:
                best = {"value": total, "leading": lead["name"] if lead else None}
        results[f"ULS_{label}"] = {**best, "gamma_G1": factors["G1"][0], "gamma_G2": g_g2,
                                   "gamma_Q": factors["Q"][0]}
    for label, index in (("SLS_characteristic", 0), ("SLS_frequent", 1)):
        best = {"value": g1 + g2, "leading": None}
        for lead in loads:
            first = lead["value"] if index == 0 else lead["psi"][1] * lead["value"]
            total = g1 + g2 + first + sum(o["psi"][0 if index == 0 else 2] * o["value"] for o in loads
                                          if o is not lead)
            if total >= best["value"]:
                best = {"value": total, "leading": lead["name"]}
        results[label] = best
    quasi = g1 + g2 + sum(o["psi"][2] * o["value"] for o in loads)
    results["SLS_quasi_permanent"] = {"value": quasi}
    results["seismic"] = {"value": quasi, "formula": "E + G1 + G2 + Σ ψ2j·Qkj (the seismic action E added "
                                                     "separately)"}
    results["seismic_masses"] = {"value": quasi, "formula": "G1 + G2 + Σ ψ2j·Qkj (NTC 2018 eq. 2.5.7)"}
    return {"unit": unit, "G1": g1, "G2": g2, "variable": [{k: v for k, v in o.items()} for o in loads],
            "combinations": results,
            "norm": "NTC 2018 §2.5.3 (eq. 2.5.1-2.5.7), Tab. 2.5.I (ψ), Tab. 2.6.I (γ)",
            "notes": ["all actions taken as unfavourable and acting together; check the favourable cases with "
                      "γG1 = 1.0, γG2 = 0.8, γQ = 0", PROFESSIONAL_NOTE]}


def imposed_load(category: str = "") -> dict:
    """NTC 2018 Tab. 3.1.II: qk (kN/m²), Qk (kN), Hk (kN/m); no category = the whole table."""
    if not category:
        return {"table": {k: {"use": v[0], "qk_kN_m2": v[1], "Qk_kN": v[2], "Hk_kN_m": v[3]}
                          for k, v in IMPOSED.items()},
                "norm": "NTC 2018 Tab. 3.1.II (values for the most common categories; read the table for the rest)"}
    key = next((k for k in IMPOSED if k.lower() == str(category).strip().lower()), None)
    if key is None:
        raise ArchitectureError(f"category: one of {', '.join(IMPOSED)}")
    use, qk, qq, hk = IMPOSED[key]
    out = {"category": key, "use": use, "qk_kN_m2": qk, "Qk_kN": qq, "Hk_kN_m": hk,
           "psi": PSI.get(key[0], (None,) * 4)[1:], "norm": "NTC 2018 Tab. 3.1.II, Tab. 2.5.I"}
    if key == "E1":
        out["note"] = "≥ 6.00 kN/m²: the real stored load must be assessed case by case"
    return out


def snow_load(zone: str, altitude: Any, roof_angle: Any = "0 deg", exposure: str = "normal", Ct: float = 1.0) -> dict:
    """NTC 2018 §3.4: qs = μ1·qsk·CE·Ct on a roof with one or two pitches (no snow guards, no drifts)."""
    key = next((k for k in SNOW if k.lower().replace("-", "").replace(" ", "")
                == str(zone).lower().replace("-", "").replace(" ", "")), None)
    if key is None:
        raise ArchitectureError(f"zone: one of {', '.join(SNOW)} (NTC 2018 Fig. 3.4.1, by province)")
    a_s = q(altitude, "length", "altitude")
    if a_s > 1500:
        raise ArchitectureError("above 1500 m the snow load needs specific local studies (NTC 2018 §3.4.2)")
    base, coefficient, scale = SNOW[key]
    qsk = base if a_s <= 200 else coefficient * (1 + (a_s / scale) ** 2)
    alpha = deg(roof_angle, "roof angle")
    if alpha <= 30:
        mu = 0.8
    elif alpha < 60:
        mu = 0.8 * (60 - alpha) / 30
    else:
        mu = 0.0
    if exposure not in EXPOSURE_SNOW:
        raise ArchitectureError(f"exposure: one of {', '.join(EXPOSURE_SNOW)}")
    ce = EXPOSURE_SNOW[exposure]
    return {"zone": key, "altitude_m": a_s, "qsk_kN_m2": qsk, "roof_angle_deg": alpha, "mu1": mu, "CE": ce, "Ct": Ct,
            "qs_kN_m2": mu * qsk * ce * Ct,
            "norm": "NTC 2018 §3.4.1-3.4.5 (eq. 3.4.1-3.4.2, Tab. 3.4.II-3.4.III)",
            "notes": ["load on the horizontal projection of the roof; drifts, accumulation near parapets and "
                      "unbalanced cases of pitched roofs are not included", PROFESSIONAL_NOTE]}


def _ce(z: float, category: str, ct: float = 1.0) -> float:
    kr, z0, zmin = EXPOSURE_WIND[category]
    zz = max(z, zmin)
    return kr ** 2 * ct * math.log(zz / z0) * (7 + ct * math.log(zz / z0))


def wind_pressure(zone: int, altitude: Any, height: Any, exposure_category: str, cp: float = 1.0, cd: float = 1.0,
                  ct: float = 1.0, return_period: float = 50) -> dict:
    """NTC 2018 §3.3: p = qr·ce·cp·cd, qr = ½ρ·vr², vr = vb·cr, vb = vb0·ca."""
    try:
        zone_n = int(zone)
        vb0, a0, ks, regions = WIND[zone_n]
    except (KeyError, ValueError):
        raise ArchitectureError("zone: 1-9 (NTC 2018 Tab. 3.3.I)") from None
    a_s = q(altitude, "length", "altitude")
    z = q(height, "length", "height")
    category = str(exposure_category).strip().upper()
    if category not in EXPOSURE_WIND:
        raise ArchitectureError("exposure category: I, II, III, IV or V (NTC 2018 Fig. 3.3.2 from the zone and the "
                                "terrain roughness class)")
    ca = 1.0 if a_s <= a0 else 1 + ks * (a_s / a0 - 1)
    vb = vb0 * ca
    tr = float(return_period)
    if tr < 5:
        raise ArchitectureError("return period at least 5 years")
    cr = 0.75 * math.sqrt(1 - 0.2 * math.log(-math.log(1 - 1 / tr)))
    vr = vb * cr
    qr = 0.5 * RHO_AIR * vr ** 2
    ce = _ce(z, category, ct)
    out = {"zone": zone_n, "regions": regions, "vb0_m_s": vb0, "a0_m": a0, "ks": ks, "ca": ca, "vb_m_s": vb,
           "cr": cr, "vr_m_s": vr, "qr_kN_m2": qr / 1e3, "exposure_category": category, "z_m": z, "ce": ce,
           "cp": cp, "cd": cd, "p_kN_m2": qr * ce * cp * cd / 1e3,
           "norm": "NTC 2018 §3.3.1-3.3.7 (eq. 3.3.1-3.3.7, Tab. 3.3.I-3.3.II)",
           "notes": ["cp from the Circolare 2019 C3.3.8 for the shape of the building (external and internal)",
                     PROFESSIONAL_NOTE]}
    if a_s > 1500:
        out["warning"] = "above 1500 m the wind speed needs specific local data (NTC 2018 §3.3.1)"
    return out
