"""
Building physics and the dwelling rules:

  u_value               thermal transmittance of a layered element (EN ISO 6946: Rsi / Rse by heat-flow direction),
                        areal mass, comparison with the DM 26/6/2015 reference values of the climate zone
  glaser                interstitial condensation (EN ISO 13788): temperatures, saturation and vapour pressures at
                        the interfaces (sd = μ·d), the condensing interfaces by the lower convex hull ("taut
                        string"), condensation rate; with 12 monthly climates the accumulation / drying cycle
  surface_condensation  inner surface temperature factor fRsi against the mould (80 %) and condensation limits
  climate_zone          DPR 412/93 zone from the degree days, heating period and daily hours (DPR 74/2013)
  heating_energy        transmission + ventilation losses H (W/K) and the seasonal need 0.024·H·GG (no gains)
  reverberation         Sabine and Eyring reverberation times per octave band, the DIN 18041 targets
  mass_law              weighted sound reduction index of a single heavy wall Rw = 37.5·lg(m') - 42
  acoustic_requirements DPCM 5/12/1997 passive acoustic requirements by building category
  daylight              mean daylight factor (Circolare 3151/1967 formula) and the 1/8 window-to-floor ratio
  dwelling_check        DM 5/7/1975 heights, room areas, area per occupant, light ratio of each room

Temperatures always with their unit ("20 °C"); relative humidity as "65 %" or 0.65.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from engine.domains.engineering.architecture import PROFESSIONAL_NOTE, ArchitectureError
from engine.domains.engineering.architecture.inputs import fraction
from engine.domains.engineering.mechanics.units import q

DELTA0 = 2e-10                          # vapour permeability of still air, kg/(m·s·Pa) (EN ISO 13788)
SURFACE = {"horizontal": (0.13, 0.04), "up": (0.10, 0.04), "down": (0.17, 0.04)}   # EN ISO 6946 Tab. 7
ZONES = ("A", "B", "C", "D", "E", "F")
# DM 26/6/2015, reference building values from 2019 (public) / 2021 (all): element -> per zone A-B, C, D, E, F
REFERENCE_U = {"wall": (0.43, 0.34, 0.29, 0.26, 0.24), "roof": (0.35, 0.33, 0.26, 0.22, 0.20),
               "floor": (0.44, 0.38, 0.29, 0.26, 0.24), "window": (3.00, 2.20, 1.80, 1.40, 1.10)}
# DM 26/6/2015 Appendix B (renovations of the envelope), from 2021
RENOVATION_U = {"wall": (0.40, 0.36, 0.32, 0.28, 0.26), "roof": (0.32, 0.32, 0.26, 0.24, 0.22),
                "floor": (0.42, 0.38, 0.32, 0.29, 0.28), "window": (3.00, 2.00, 1.80, 1.40, 1.00)}
# DPR 412/93 degree-day limits and DPR 74/2013 heating periods / daily hours
CLIMATE = [("A", 600, "1 December - 15 March", 6), ("B", 900, "1 December - 31 March", 8),
           ("C", 1400, "15 November - 31 March", 10), ("D", 2100, "1 November - 15 April", 12),
           ("E", 3000, "15 October - 15 April", 14), ("F", math.inf, "no limits", 24)]
# DPCM 5/12/1997 Tab. B: category -> (description, R'w min, D2m,nT,w min, L'n,w max, LASmax, LAeq)
ACOUSTIC = {"A": ("residential", 50, 40, 63, 35, 35), "B": ("offices", 50, 42, 55, 35, 35),
            "C": ("hotels, boarding houses", 50, 40, 63, 35, 35), "D": ("hospitals, clinics", 55, 45, 58, 35, 25),
            "E": ("schools", 50, 48, 58, 35, 25), "F": ("leisure, worship", 50, 42, 55, 35, 35),
            "G": ("commercial", 50, 42, 55, 35, 35)}
HABITABLE = {"bedroom_single", "bedroom_double", "living", "kitchen", "studio", "habitable"}
SERVICE = {"bathroom", "corridor", "storage", "kitchenette", "laundry", "closet"}
DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def psat(theta_c: float) -> float:
    """Saturation vapour pressure (Pa) over water / ice, EN ISO 13788 eq. E.7-E.8."""
    if theta_c >= 0:
        return 610.5 * math.exp(17.269 * theta_c / (237.3 + theta_c))
    return 610.5 * math.exp(21.875 * theta_c / (265.5 + theta_c))


def dew_temperature(p: float) -> float:
    """Temperature (°C) at which p is the saturation pressure (inverse of psat)."""
    x = math.log(p / 610.5)
    return 237.3 * x / (17.269 - x) if p >= 610.5 else 265.5 * x / (21.875 - x)


def _celsius(value: Any, name: str) -> float:
    return q(value, "temperature", name) - 273.15


def _layers(layers: Sequence[dict]) -> list[dict]:
    rows = []
    for i, layer in enumerate(layers):
        name = str(layer.get("name") or f"layer {i + 1}")
        thickness = q(layer["thickness"], "length", "thickness") if layer.get("thickness") is not None else 0.0
        if layer.get("resistance") is not None:
            resistance = q(layer["resistance"], "thermal_resistance", "R")
        elif layer.get("conductivity") is not None or layer.get("lambda") is not None:
            k = q(layer.get("conductivity", layer.get("lambda")), "thermal_conductivity", "λ")
            if k <= 0 or thickness <= 0:
                raise ArchitectureError(f"{name}: thickness and conductivity must be positive")
            resistance = thickness / k
        else:
            raise ArchitectureError(f"{name}: give conductivity (λ) with the thickness, or a thermal resistance")
        mu = float(layer.get("mu", 1.0))
        sd = q(layer["sd"], "length", "sd") if layer.get("sd") is not None else mu * thickness
        density = q(layer["density"], "density", "density") if layer.get("density") is not None else None
        rows.append({"name": name, "thickness_m": thickness, "R_m2K_W": resistance, "sd_m": sd,
                     "areal_mass_kg_m2": density * thickness if density is not None else None})
    if not rows:
        raise ArchitectureError("give the layers from inside to outside")
    return rows


def _zone_index(zone: str) -> int:
    z = str(zone).strip().upper()
    if z not in ZONES:
        raise ArchitectureError("climate zone: A, B, C, D, E or F")
    return max(ZONES.index(z) - 1, 0)        # A and B share the first column


def u_value(layers: Sequence[dict], direction: str = "horizontal", element: str = "wall", climate_zone: str = "",
            Rsi: Any = None, Rse: Any = None) -> dict:
    """U = 1 / (Rsi + Σ d/λ + Σ R + Rse), layers from inside to outside."""
    if direction not in SURFACE:
        raise ArchitectureError("direction of the heat flow: horizontal (walls), up (roofs), down (floors)")
    rows = _layers(layers)
    rsi = q(Rsi, "thermal_resistance", "Rsi") if Rsi is not None else SURFACE[direction][0]
    rse = q(Rse, "thermal_resistance", "Rse") if Rse is not None else SURFACE[direction][1]
    total = rsi + rse + sum(r["R_m2K_W"] for r in rows)
    u = 1 / total
    out: dict[str, Any] = {"layers": rows, "Rsi": rsi, "Rse": rse, "R_total_m2K_W": total, "U_W_m2K": u,
                           "thickness_m": sum(r["thickness_m"] for r in rows)}
    masses = [r["areal_mass_kg_m2"] for r in rows if r["areal_mass_kg_m2"] is not None]
    if masses:
        out["areal_mass_kg_m2"] = sum(masses)
    out["check"] = {"method": "U·R_total = 1", "agrees": abs(u * total - 1) < 1e-12}
    if climate_zone:
        if element not in REFERENCE_U:
            raise ArchitectureError(f"element: one of {', '.join(REFERENCE_U)}")
        index = _zone_index(climate_zone)
        new, renovation = REFERENCE_U[element][index], RENOVATION_U[element][index]
        out["DM_26_6_2015"] = {"zone": str(climate_zone).upper(), "element": element,
                               "reference_building_U": new, "renovation_U_max": renovation,
                               "meets_reference": u <= new, "meets_renovation": u <= renovation,
                               "source": "DM 26/6/2015 Appendix A Tab. 1-4 (reference building, from 2019/2021) and "
                                         "Appendix B Tab. 1-4 (renovations, from 2021) as recorded in CarlEgid: "
                                         "verify against the decree and any stricter regional rule"}
    out["norm"] = "EN ISO 6946:2017 (Rsi / Rse Tab. 7, homogeneous layers; no thermal bridges, no fixings)"
    return out


def _temperatures(rows: list[dict], rsi: float, rse: float, ti: float, te: float) -> list[float]:
    total = rsi + rse + sum(r["R_m2K_W"] for r in rows)
    temps, r_acc = [], rsi
    temps.append(ti - (ti - te) * r_acc / total)          # inner surface
    for row in rows:
        r_acc += row["R_m2K_W"]
        temps.append(ti - (ti - te) * r_acc / total)
    return temps


def _hull(points: list[tuple[float, float]]) -> list[int]:
    """Indices of the lower convex hull of points sorted by x (Andrew's monotone chain)."""
    hull: list[int] = []
    for i, (x, y) in enumerate(points):
        while len(hull) >= 2:
            (x1, y1), (x2, y2) = points[hull[-2]], points[hull[-1]]
            if (x2 - x1) * (y - y1) - (y2 - y1) * (x - x1) <= 0:
                hull.pop()
            else:
                break
        hull.append(i)
    return hull


def _path(sd: list[float], ps: list[float], pi: float, pe: float, pinned: set[int]) -> tuple[list[float], list[int]]:
    """Vapour pressure at every interface and the vertices (touching / pinned interfaces) of the taut string."""
    n = len(sd) - 1
    start, end = min(pi, ps[0]), min(pe, ps[n])
    anchors = [0, *sorted(k for k in pinned if 0 < k < n), n]
    values = {0: start, n: end, **{k: ps[k] for k in pinned if 0 < k < n}}
    vertices: list[int] = []
    for a, b in zip(anchors, anchors[1:]):
        idx = list(range(a, b + 1))
        pts = [(sd[k], values[k] if k in (a, b) else ps[k]) for k in idx]
        # equal sd (vapour-open layers): the lowest pressure binds
        hull = [idx[j] for j in _hull(pts)]
        vertices += hull if not vertices else hull[1:]
    p = []
    for k in range(n + 1):
        right = next(v for v in vertices if v >= k)
        left = max(v for v in vertices if v <= k)
        pl = values.get(left, ps[left])
        pr = values.get(right, ps[right])
        if right == left or sd[right] == sd[left]:
            p.append(min(pl, pr))
        else:
            p.append(pl + (pr - pl) * (sd[k] - sd[left]) / (sd[right] - sd[left]))
    return p, vertices


def _rates(sd: list[float], p: list[float], vertices: list[int]) -> dict[int, float]:
    """Net condensation (+) / evaporation (-) rate at each interior vertex, kg/(m²·s)."""
    rates = {}
    for i in range(1, len(vertices) - 1):
        a, k, b = vertices[i - 1], vertices[i], vertices[i + 1]
        inflow = (p[a] - p[k]) / max(sd[k] - sd[a], 1e-9)
        outflow = (p[k] - p[b]) / max(sd[b] - sd[k], 1e-9)
        rates[k] = DELTA0 * (inflow - outflow)
    return rates


def glaser(layers: Sequence[dict], T_in: Any, RH_in: Any, T_out: Any = None, RH_out: Any = None,
           direction: str = "horizontal", months: Sequence[dict] | None = None) -> dict:
    """
    EN ISO 13788 interstitial condensation. Layers inside -> outside [{name, thickness, conductivity, mu | sd}].
    months (optional): 12 dicts January..December {T_out, RH_out, T_in?, RH_in?} for the yearly cycle.
    """
    rows = _layers(layers)
    rsi, rse = SURFACE.get(direction, SURFACE["horizontal"])
    sd = [0.0]
    for row in rows:
        sd.append(sd[-1] + row["sd_m"])
    names = ["inner surface"] + [f"after {r['name']}" for r in rows]

    def state(ti: float, rhi: float, te: float, rhe: float, pinned: set[int]):
        temps = _temperatures(rows, rsi, rse, ti, te)
        ps = [psat(t) for t in temps]
        pi, pe = rhi * psat(ti), rhe * psat(te)
        p, vertices = _path(sd, ps, pi, pe, pinned)
        return temps, ps, pi, pe, p, _rates(sd, p, vertices)

    out: dict[str, Any] = {"sd_total_m": sd[-1], "norm": "EN ISO 13788:2013 (Glaser method)", "note": PROFESSIONAL_NOTE}
    if T_out is not None:
        ti, te = _celsius(T_in, "T_in"), _celsius(T_out, "T_out")
        rhi, rhe = fraction(RH_in, "RH_in"), fraction(RH_out, "RH_out")
        temps, ps, pi, pe, p, rates = state(ti, rhi, te, rhe, set())
        condensing = {k: r for k, r in rates.items() if r > 1e-15}
        out["design_condition"] = {
            "p_in_Pa": pi, "p_out_Pa": pe,
            "interfaces": [{"interface": names[k], "sd_m": sd[k], "T_C": temps[k], "psat_Pa": ps[k], "p_Pa": p[k]}
                           for k in range(len(sd))],
            "condensation": bool(condensing),
            "condensing_interfaces": [{"interface": names[k], "rate_g_m2_day": r * 86400 * 1e3}
                                      for k, r in condensing.items()],
            "surface_condensation_inside": pi > ps[0]}
        out["check"] = {"method": "vapour pressure never above saturation at the interfaces",
                        "agrees": all(p[k] <= ps[k] + 1e-6 for k in range(len(sd)))}
    if months:
        if len(months) != 12:
            raise ArchitectureError("months: 12 climates, January to December")
        climates = []
        for m in months:
            ti = _celsius(m.get("T_in", T_in), "T_in")
            rhi = fraction(m.get("RH_in", RH_in), "RH_in")
            climates.append((ti, rhi, _celsius(m["T_out"], "T_out"), fraction(m["RH_out"], "RH_out")))
        # EN ISO 13788: the cycle starts with the first month of the condensation period (condensation this month,
        # none the month before), so that it ends with the drying months
        wet = [any(r > 1e-15 for r in state(*c, set())[5].values()) for c in climates]
        first = next((i for i in range(12) if wet[i] and not wet[i - 1]), 0 if all(wet) else None)
        cycle = []
        if first is None:
            out["yearly"] = {"result": "no interstitial condensation in any month"}
        else:
            accumulated: dict[int, float] = {}
            peak = 0.0
            for step in range(12):
                index = (first + step) % 12
                pinned = {k for k, v in accumulated.items() if v > 0}
                _t, _ps, _pi, _pe, _p, rates = state(*climates[index], pinned)
                for k, r in rates.items():
                    if r > 1e-15 or k in pinned:
                        accumulated[k] = max(accumulated.get(k, 0.0) + r * DAYS[index] * 86400, 0.0)
                total = sum(accumulated.values())
                peak = max(peak, total)
                cycle.append({"month": index + 1, "accumulated_g_m2": total * 1e3,
                              "by_interface_g_m2": {names[k]: v * 1e3 for k, v in accumulated.items() if v > 0}})
            remaining = sum(accumulated.values())
            out["yearly"] = {"first_condensation_month": first + 1, "months": cycle, "max_accumulated_g_m2": peak * 1e3,
                             "dries_out_in_the_year": remaining <= 1e-12,
                             "result": "the condensate evaporates within the year" if remaining <= 1e-12 else
                             "the condensate does NOT evaporate within the year: it accumulates"}
            if remaining > 1e-12:
                out["warning"] = "interstitial condensation accumulates year after year (EN ISO 13788 not satisfied)"
    if T_out is None and not months:
        raise ArchitectureError("give T_out / RH_out (one condition) or months (12 climates)")
    return out


def surface_condensation(T_in: Any, RH_in: Any, T_out: Any, U: Any = None, layers: Sequence[dict] | None = None,
                         Rsi: Any = "0.25 m2K/W") -> dict:
    """EN ISO 13788 §5: fRsi of an element against the mould (surface RH 80 %) and condensation (100 %) limits."""
    ti, te = _celsius(T_in, "T_in"), _celsius(T_out, "T_out")
    rhi = fraction(RH_in, "RH_in")
    rsi = q(Rsi, "thermal_resistance", "Rsi")
    if layers:
        r_layers = sum(r["R_m2K_W"] for r in _layers(layers))
        r_total = rsi + r_layers + 0.04
    elif U is not None:
        u = q(U, "heat_transfer_coefficient", "U")
        r_total = 1 / u - SURFACE["horizontal"][0] + rsi       # same element, Rsi for the mould check
    else:
        raise ArchitectureError("give U or the layers")
    f_rsi = 1 - rsi / r_total
    theta_si = te + f_rsi * (ti - te)
    pi = rhi * psat(ti)
    theta_mould = dew_temperature(pi / 0.8)
    theta_dew = dew_temperature(pi)
    f_mould = (theta_mould - te) / (ti - te)
    f_dew = (theta_dew - te) / (ti - te)
    out = {"theta_si_C": theta_si, "f_Rsi": f_rsi, "p_in_Pa": pi, "theta_si_min_mould_C": theta_mould,
           "f_Rsi_min_mould": f_mould, "dew_point_C": theta_dew, "f_Rsi_min_condensation": f_dew,
           "mould_risk": f_rsi < f_mould, "surface_condensation": f_rsi < f_dew,
           "norm": "EN ISO 13788:2013 §5 (Rsi = 0.25 m²K/W, surface RH <= 80 %); DM 26/6/2015 requires the check"}
    if f_rsi < f_mould:
        out["warning"] = "risk of mould growth on the inner surface (fRsi below fRsi,min)"
    return out


def climate_zone(degree_days: float) -> dict:
    gg = float(degree_days)
    if gg < 0:
        raise ArchitectureError("degree days must be positive")
    for zone, limit, period, hours in CLIMATE:
        if gg <= limit:
            return {"degree_days": gg, "zone": zone, "heating_period": period, "max_daily_hours": hours,
                    "norm": "DPR 412/1993 art. 2 (zones), DPR 74/2013 art. 4 (periods and hours); the municipal "
                            "degree days are in DPR 412/93 Annex A (updated lists)"}
    raise ArchitectureError("degree days not classified")


def heating_energy(elements: Sequence[dict], volume: Any, degree_days: float, air_changes: float = 0.5,
                   efficiency: float = 1.0) -> dict:
    """Seasonal heating need Q = 0.024·(Σ b·U·A + 0.34·n·V)·GG (kWh) without solar / internal gains."""
    rows, h_t = [], 0.0
    for item in elements:
        u = q(item["U"], "heat_transfer_coefficient", "U")
        a = q(item["area"], "area", "area")
        b = float(item.get("b", 1.0))
        h = b * u * a
        h_t += h
        rows.append({"name": str(item.get("name") or "element"), "U": u, "A_m2": a, "b": b, "H_W_K": h})
    v = q(volume, "volume", "volume")
    h_v = 0.34 * float(air_changes) * v
    total = h_t + h_v
    need = 0.024 * total * float(degree_days)
    out = {"elements": rows, "H_T_W_K": h_t, "H_V_W_K": h_v, "H_W_K": total, "Q_need_kWh": need,
           "Q_delivered_kWh": need / float(efficiency) if efficiency else None,
           "zone": climate_zone(degree_days)["zone"],
           "check": {"method": "Σ element H + ventilation H = H", "agrees":
                     abs(sum(r["H_W_K"] for r in rows) + h_v - total) < 1e-9 * max(total, 1)},
           "norm": "degree-day method (simplified): the APE / UNI/TS 11300 calculation includes gains, "
                   "intermittence and systems",
           "note": "for the energy certificate (APE) and the DM 26/6/2015 checks use a certified UNI/TS 11300 "
                   "program; a whole-building simulation needs EnergyPlus"}
    return out


def reverberation(volume: Any, surfaces: Sequence[dict], use: str = "") -> dict:
    """Sabine T = 0.161·V/A and Eyring T = 0.161·V/(-S·ln(1 - ᾱ)) per band; surfaces [{name, area, alpha}]."""
    v = q(volume, "volume", "volume")
    bands: dict[str, list[tuple[float, float]]] = {}
    total_area = 0.0
    for s in surfaces:
        a = q(s["area"], "area", "area")
        total_area += a
        alpha = s.get("alpha")
        values = alpha if isinstance(alpha, dict) else {"single": alpha}
        for band, value in values.items():
            bands.setdefault(str(band), []).append((a, float(value)))
    rows = []
    for band, items in bands.items():
        if sum(a for a, _ in items) < total_area - 1e-9:
            raise ArchitectureError(f"band {band}: give α for every surface")
        absorption = sum(a * al for a, al in items)
        mean = absorption / total_area
        if not 0 < mean < 1:
            raise ArchitectureError("mean absorption coefficient must be between 0 and 1")
        sabine = 0.161 * v / absorption
        eyring = 0.161 * v / (-total_area * math.log(1 - mean))
        rows.append({"band": band, "A_m2": absorption, "alpha_mean": mean, "T_Sabine_s": sabine,
                     "T_Eyring_s": eyring})
    out: dict[str, Any] = {"volume_m3": v, "surface_m2": total_area, "bands": rows,
                           "check": {"method": "Eyring <= Sabine", "agrees": all(r["T_Eyring_s"] <= r["T_Sabine_s"]
                                                                                 + 1e-12 for r in rows)},
                           "norm": "Sabine / Eyring (EN 12354-6 statistical approach)"}
    targets = {"music": 0.45 * math.log10(v) + 0.07, "speech": 0.37 * math.log10(v) - 0.14,
               "teaching": 0.32 * math.log10(v) - 0.17}
    if use:
        if use not in targets:
            raise ArchitectureError(f"use: one of {', '.join(targets)}")
        out["target_T_s"] = {"use": use, "T_soll_s": targets[use],
                             "source": "DIN 18041:2016 groups A1 (music), A2 (speech), A3 (teaching), 30 m³ < V; "
                                       "Italian schools: UNI 11532-2"}
    return out


def mass_law(areal_mass: Any) -> dict:
    """Rw = 37.5·lg(m') - 42 dB for a single heavy wall (EN 12354-1 Annex B, m' >= 150 kg/m²)."""
    m = _areal(areal_mass)
    rw = 37.5 * math.log10(m) - 42
    out = {"areal_mass_kg_m2": m, "Rw_dB": rw, "norm": "EN 12354-1 Annex B / UNI/TR 11175 (laboratory index: the "
                                                     "apparent R'w in the building is lower, by flanking paths)"}
    if m < 150:
        out["warning"] = "the formula is for m' >= 150 kg/m²"
    return out


def _areal(value: Any) -> float:
    from engine.domains.engineering.mechanics.units import parse

    number, unit = parse(value)
    if unit and unit.replace(" ", "").replace("²", "2") not in ("kg/m2",):
        raise ArchitectureError("areal mass in kg/m2")
    return number


def acoustic_requirements(category: str) -> dict:
    key = str(category).strip().upper()
    if key not in ACOUSTIC:
        raise ArchitectureError("category A-G (DPCM 5/12/1997 Tab. A)")
    name, rw, d2m, ln, lasmax, laeq = ACOUSTIC[key]
    return {"category": key, "buildings": name, "R_w_min_dB": rw, "D2m_nT_w_min_dB": d2m, "L_n_w_max_dB": ln,
            "L_ASmax_max_dBA": lasmax, "L_Aeq_max_dBA": laeq,
            "norm": "DPCM 5/12/1997 Tab. B (R'w between units, D2m,nT,w façade, L'n,w floors, services)"}


def daylight(window_area: Any, floor_area: Any, internal_surfaces: Any, transmittance: float = 0.75,
             window_factor: float = 0.5, reveal_factor: float = 1.0, mean_reflectance: float = 0.6,
             requirement_pct: float = 2.0) -> dict:
    """Mean daylight factor η = A·t·ε·ψ / (S·(1 - rm)) (Circolare Min. LL.PP. 3151/1967) and the 1/8 ratio."""
    a = q(window_area, "area", "window area")
    floor = q(floor_area, "area", "floor area")
    s = q(internal_surfaces, "area", "internal surfaces")
    eta = a * transmittance * window_factor * reveal_factor / (s * (1 - mean_reflectance))
    return {"FLDm_pct": eta * 100, "requirement_pct": requirement_pct, "FLDm_verified": eta * 100 >= requirement_pct,
            "window_to_floor": a / floor, "one_eighth_verified": a / floor >= 1 / 8,
            "assumptions": {"t": transmittance, "epsilon": window_factor, "psi": reveal_factor, "r_m": mean_reflectance},
            "norm": "Circolare 3151/1967 formula; DM 5/7/1975 art. 5 (FLDm >= 2 %, windows >= 1/8 of the floor)",
            "note": "ε = 0.5 for a vertical window with a free view of the sky; reduce it for obstructions"}


def dwelling_check(rooms: Sequence[dict], occupants: int = 0, studio_flat: bool = False) -> dict:
    """DM 5/7/1975: rooms [{name, use, area, height, window_area?}] (use: bedroom_single, bedroom_double, living,
    kitchen, studio, habitable, bathroom, corridor, storage, kitchenette, laundry, closet)."""
    rows, problems, total = [], [], 0.0
    for room in rooms:
        use = str(room.get("use") or "").lower()
        if use not in HABITABLE | SERVICE:
            raise ArchitectureError(f"use {use!r}: one of {', '.join(sorted(HABITABLE | SERVICE))}")
        name = str(room.get("name") or use)
        area = q(room["area"], "area", "area")
        total += area
        row: dict[str, Any] = {"name": name, "use": use, "area_m2": area}
        if room.get("height") is not None:
            h = q(room["height"], "length", "height")
            limit = 2.70 if use in HABITABLE else 2.40
            row["height_m"], row["height_min_m"] = h, limit
            if h < limit - 1e-9:
                problems.append(f"{name}: height {h:.2f} m below {limit:.2f} m (art. 1)")
        minimum = {"bedroom_single": 9.0, "bedroom_double": 14.0, "living": 14.0}.get(use)
        if minimum:
            row["area_min_m2"] = minimum
            if area < minimum - 1e-9:
                problems.append(f"{name}: {area:.2f} m² below {minimum:.0f} m² (art. 2)")
        if use in HABITABLE:
            if room.get("window_area") is None:
                row["light_ratio"] = "window area not given"
            else:
                window = q(room["window_area"], "area", "window area")
                row["window_to_floor"] = window / area
                if window / area < 1 / 8 - 1e-9:
                    problems.append(f"{name}: windows {window:.2f} m² below 1/8 of the floor (art. 5)")
        rows.append(row)
    out: dict[str, Any] = {"rooms": rows, "total_area_m2": total}
    if occupants:
        needed = 14 * min(occupants, 4) + 10 * max(occupants - 4, 0)
        out["area_needed_for_occupants_m2"] = needed
        if total < needed:
            problems.append(f"{total:.1f} m² for {occupants} occupants: at least {needed} m² (art. 2)")
    if studio_flat:
        needed = 28 if occupants <= 1 else 38
        out["studio_flat_min_m2"] = needed
        if total < needed:
            problems.append(f"studio flat of {total:.1f} m²: at least {needed} m² including the bathroom (art. 3)")
    if not any(r["use"] == "living" for r in rows) and not studio_flat:
        problems.append("no living room of at least 14 m² (art. 2)")
    out["verified"] = not problems
    if problems:
        out["warnings"] = problems
    out["norm"] = ("DM 5/7/1975 (heights art. 1, areas art. 2-3, light and air art. 5); municipal building rules "
                   "and regional laws may set different values (e.g. attics, mountain areas)")
    out["note"] = PROFESSIONAL_NOTE
    return out
