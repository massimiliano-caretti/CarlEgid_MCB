"""
Thermodynamics and heat transfer for machines and buildings: air-standard cycles (Otto, Diesel, Brayton, Carnot)
state by state with the closed-form efficiency as the check; conduction through plane and cylindrical layers with
surface films (thermal resistances, interface temperatures); heat exchangers by LMTD and by ε-NTU (each checks the
other); Dittus-Boelter / laminar Nusselt for pipe flow; building heat loads (transmission U·A·ΔT and ventilation);
thermal expansion.

Properties of real working fluids (steam for Rankine cycles, refrigerants for vapour-compression cycles, humid air)
need CoolProp through run_python: this module refuses to guess them.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from engine.core.checks import unverified_check
from engine.domains.engineering.mechanics.units import q, q_opt

AIR = {"cp": 1005.0, "cv": 718.0, "R": 287.0, "gamma": 1.4}


class ThermoError(ValueError):
    pass


def _gas(gamma: float | None, cp: float | None) -> tuple[float, float, float]:
    g = float(gamma) if gamma else AIR["gamma"]
    c_p = float(cp) if cp else AIR["cp"]
    return g, c_p, c_p / g


def otto(compression_ratio: float, T1: Any = "300 K", p1: Any = "100 kPa", T3: Any = None, heat_in: Any = None,
         gamma: float | None = None, cp: float | None = None) -> dict:
    """Air-standard Otto cycle: states 1-4, net work, efficiency (check: 1 - r^(1-γ))."""
    r = float(compression_ratio)
    g, c_p, c_v = _gas(gamma, cp)
    t1, pr1 = q(T1, "temperature", "T1"), q(p1, "stress", "p1")
    t2 = t1 * r ** (g - 1)
    p2 = pr1 * r ** g
    if T3 is not None:
        t3 = q(T3, "temperature", "T3")
    elif heat_in is not None:
        t3 = t2 + q(heat_in, "specific_energy", "heat_in") / c_v
    else:
        raise ThermoError("give T3 or heat_in (J/kg)")
    p3 = p2 * t3 / t2
    t4 = t3 / r ** (g - 1)
    p4 = p3 / r ** g
    qin, qout = c_v * (t3 - t2), c_v * (t4 - t1)
    eta = (qin - qout) / qin
    closed = 1 - r ** (1 - g)
    return {"states": _states([(t1, pr1), (t2, p2), (t3, p3), (t4, p4)]), "heat_in_kJ_kg": qin / 1e3,
            "heat_out_kJ_kg": qout / 1e3, "net_work_kJ_kg": (qin - qout) / 1e3, "efficiency": eta,
            "check": {"method": "closed form 1 - r^(1-γ)", "efficiency": closed, "agrees": abs(closed - eta) < 1e-9},
            "notes": [f"air standard: γ = {g}, cp = {c_p} J/(kg·K), cold-air constant properties"]}


def diesel(compression_ratio: float, cutoff_ratio: float, T1: Any = "300 K", p1: Any = "100 kPa",
           gamma: float | None = None, cp: float | None = None) -> dict:
    """Air-standard Diesel cycle (check: 1 - (rc^γ - 1)/(γ·r^(γ-1)·(rc - 1)))."""
    r, rc = float(compression_ratio), float(cutoff_ratio)
    g, c_p, c_v = _gas(gamma, cp)
    t1, pr1 = q(T1, "temperature", "T1"), q(p1, "stress", "p1")
    t2, p2 = t1 * r ** (g - 1), pr1 * r ** g
    t3, p3 = t2 * rc, p2
    t4 = t3 * (rc / r) ** (g - 1)
    p4 = p3 * (rc / r) ** g
    qin, qout = c_p * (t3 - t2), c_v * (t4 - t1)
    eta = 1 - qout / qin
    closed = 1 - (rc ** g - 1) / (g * r ** (g - 1) * (rc - 1))
    return {"states": _states([(t1, pr1), (t2, p2), (t3, p3), (t4, p4)]), "heat_in_kJ_kg": qin / 1e3,
            "net_work_kJ_kg": (qin - qout) / 1e3, "efficiency": eta,
            "check": {"method": "closed-form Diesel efficiency", "efficiency": closed, "agrees": abs(closed - eta) < 1e-9}}


def brayton(pressure_ratio: float, T1: Any = "300 K", T3: Any = "1400 K", p1: Any = "100 kPa",
            eta_compressor: float = 1.0, eta_turbine: float = 1.0, gamma: float | None = None,
            cp: float | None = None) -> dict:
    """Gas turbine (Brayton / Joule) with isentropic efficiencies (ideal check: 1 - rp^((1-γ)/γ))."""
    rp = float(pressure_ratio)
    g, c_p, _ = _gas(gamma, cp)
    t1, t3 = q(T1, "temperature", "T1"), q(T3, "temperature", "T3")
    pr1 = q(p1, "stress", "p1")
    k = (g - 1) / g
    t2s, t4s = t1 * rp ** k, t3 / rp ** k
    t2 = t1 + (t2s - t1) / float(eta_compressor)
    t4 = t3 - float(eta_turbine) * (t3 - t4s)
    wc, wt = c_p * (t2 - t1), c_p * (t3 - t4)
    qin = c_p * (t3 - t2)
    eta = (wt - wc) / qin
    out = {"states": _states([(t1, pr1), (t2, pr1 * rp), (t3, pr1 * rp), (t4, pr1)]),
           "compressor_work_kJ_kg": wc / 1e3, "turbine_work_kJ_kg": wt / 1e3, "net_work_kJ_kg": (wt - wc) / 1e3,
           "back_work_ratio": wc / wt, "efficiency": eta}
    if eta_compressor == eta_turbine == 1.0:
        closed = 1 - rp ** -k
        out["check"] = {"method": "ideal closed form 1 - rp^(-(γ-1)/γ)", "efficiency": closed,
                        "agrees": abs(closed - eta) < 1e-9}
    carnot = 1 - t1 / t3
    if eta > carnot:
        out["warning"] = "efficiency above Carnot: impossible, check the input"
    return out


def carnot(T_hot: Any, T_cold: Any) -> dict:
    th, tc = q(T_hot, "temperature", "T_hot"), q(T_cold, "temperature", "T_cold")
    if not th > tc > 0:
        raise ThermoError("T_hot must exceed T_cold (absolute temperatures)")
    return {"efficiency_engine": 1 - tc / th, "COP_refrigerator": tc / (th - tc), "COP_heat_pump": th / (th - tc),
            "note": "upper bounds: real machines reach a fraction (often 40-60 %) of these"}


def _states(rows: Sequence[tuple[float, float]]) -> list[dict]:
    return [{"state": i + 1, "T_K": t, "T_C": t - 273.15, "p_kPa": p / 1e3} for i, (t, p) in enumerate(rows)]


def wall(layers: Sequence[dict], T_in: Any, T_out: Any, h_in: Any = None, h_out: Any = None, area: Any = "1 m2",
         geometry: str = "plane", r_inner: Any = None, length: Any = "1 m") -> dict:
    """
    Conduction through layers [{name, thickness, k}] (plane) or around a pipe (cylindrical: r_inner, length) with
    surface coefficients: U-value, heat flow, interface temperatures. Check: the temperature drops add up.
    """
    ti, to = q(T_in, "temperature", "T_in"), q(T_out, "temperature", "T_out")
    rows: list[tuple[str, float]] = []
    a = q(area, "area", "area")
    if geometry == "plane":
        if h_in is not None:
            rows.append(("inside film", 1 / (q(h_in, "heat_transfer_coefficient", "h_in") * a)))
        for layer in layers:
            t = q(layer["thickness"], "length", "thickness")
            k = q(layer["k"], "thermal_conductivity", "k")
            rows.append((str(layer.get("name") or "layer"), t / (k * a)))
        if h_out is not None:
            rows.append(("outside film", 1 / (q(h_out, "heat_transfer_coefficient", "h_out") * a)))
    elif geometry == "cylindrical":
        r = q(r_inner, "length", "r_inner")
        span = q(length, "length", "length")
        if h_in is not None:
            rows.append(("inside film", 1 / (q(h_in, "heat_transfer_coefficient", "h_in") * 2 * math.pi * r * span)))
        for layer in layers:
            t = q(layer["thickness"], "length", "thickness")
            k = q(layer["k"], "thermal_conductivity", "k")
            rows.append((str(layer.get("name") or "layer"), math.log((r + t) / r) / (2 * math.pi * k * span)))
            r += t
        if h_out is not None:
            rows.append(("outside film", 1 / (q(h_out, "heat_transfer_coefficient", "h_out") * 2 * math.pi * r * span)))
    else:
        raise ThermoError("geometry: plane or cylindrical")
    total = sum(r for _, r in rows)
    flow = (ti - to) / total
    temps, t = [], ti
    for name, r in rows:
        t -= flow * r
        temps.append({"after": name, "T_C": t - 273.15, "resistance_K_W": r})
    # No independent check: the drops add up to T_in - T_out because the flow was computed from that difference
    out = {"heat_flow_W": flow, "total_resistance_K_W": total, "interfaces": temps,
           "check": unverified_check("thermal resistances in series; no second method")}
    if geometry == "plane":
        out["U_W_m2K"] = 1 / (total * a)
    return out


def exchanger(kind: str = "counterflow", m_hot: Any = None, cp_hot: Any = "4180 J/kgK", Th_in: Any = None,
              m_cold: Any = None, cp_cold: Any = "4180 J/kgK", Tc_in: Any = None, UA: Any = None,
              Th_out: Any = None, Tc_out: Any = None) -> dict:
    """
    ε-NTU rating (UA, flows, inlet temperatures -> outlets, duty) checked by LMTD, or LMTD from four temperatures.
    kind: counterflow | parallel.
    """
    if kind not in ("counterflow", "parallel"):
        raise ThermoError("kind: counterflow or parallel (shell-and-tube: use the F correction in a script)")
    thi, tci = q(Th_in, "temperature", "Th_in"), q(Tc_in, "temperature", "Tc_in")
    if UA is not None:
        ua = q(UA, "thermal_conductance", "UA")
        ch = q(m_hot, "mass_flow", "m_hot") * q(cp_hot, "specific_heat", "cp_hot")
        cc = q(m_cold, "mass_flow", "m_cold") * q(cp_cold, "specific_heat", "cp_cold")
        cmin, cmax = min(ch, cc), max(ch, cc)
        cr, ntu = cmin / cmax, ua / cmin
        if kind == "counterflow":
            eps = (ntu / (1 + ntu) if abs(cr - 1) < 1e-12
                   else (1 - math.exp(-ntu * (1 - cr))) / (1 - cr * math.exp(-ntu * (1 - cr))))
        else:
            eps = (1 - math.exp(-ntu * (1 + cr))) / (1 + cr)
        duty = eps * cmin * (thi - tci)
        tho, tco = thi - duty / ch, tci + duty / cc
        lmtd = _lmtd(kind, thi, tho, tci, tco)
        return {"effectiveness": eps, "NTU": ntu, "Cr": cr, "duty_kW": duty / 1e3, "Th_out_C": tho - 273.15,
                "Tc_out_C": tco - 273.15, "LMTD_K": lmtd,
                "check": {"method": "LMTD duty UA·ΔT_lm with the computed outlets", "duty_kW": ua * lmtd / 1e3,
                          "agrees": abs(ua * lmtd - duty) < 1e-6 * max(1, duty)}}
    tho, tco = q(Th_out, "temperature", "Th_out"), q(Tc_out, "temperature", "Tc_out")
    lmtd = _lmtd(kind, thi, tho, tci, tco)
    out: dict[str, Any] = {"LMTD_K": lmtd}
    if m_hot is not None:
        duty = q(m_hot, "mass_flow", "m_hot") * q(cp_hot, "specific_heat", "cp_hot") * (thi - tho)
        out.update({"duty_kW": duty / 1e3, "UA_W_K": duty / lmtd})
    return out


def _lmtd(kind: str, thi: float, tho: float, tci: float, tco: float) -> float:
    d1, d2 = (thi - tco, tho - tci) if kind == "counterflow" else (thi - tci, tho - tco)
    if d1 <= 0 or d2 <= 0:
        raise ThermoError("temperature cross: impossible for this exchanger")
    return d1 if abs(d1 - d2) < 1e-12 else (d1 - d2) / math.log(d1 / d2)


def pipe_convection(reynolds: float, prandtl: float, k: Any, d: Any, heating: bool = True) -> dict:
    """Nusselt in a pipe: laminar fully developed 3.66 (constant wall T); Dittus-Boelter for Re > 10 000."""
    kf, dia = q(k, "thermal_conductivity", "k"), q(d, "length", "d")
    re, pr = float(reynolds), float(prandtl)
    if re < 2300:
        nu, method = 3.66, "laminar, fully developed, constant wall temperature"
    else:
        nu = 0.023 * re ** 0.8 * pr ** (0.4 if heating else 0.3)
        method = "Dittus-Boelter (valid Re > 10 000, 0.6 < Pr < 160, L/D > 10)"
        if re < 10_000:
            method += " — Re below its range: use Gnielinski in a script"
    return {"Nu": nu, "h_W_m2K": nu * kf / dia, "method": method}


def heat_load(elements: Sequence[dict], T_in: Any, T_out: Any, volume: Any = None, air_changes: float = 0.5,
              heat_recovery: float = 0.0) -> dict:
    """Design heat loss: Σ U·A·ΔT of the envelope [{name, U, A}] + ventilation ρ·cp·n·V·ΔT (EN 12831 simplified)."""
    dt = q(T_in, "temperature", "T_in") - q(T_out, "temperature", "T_out")
    rows, total = [], 0.0
    for element in elements:
        u = q(element["U"], "heat_transfer_coefficient", "U")
        a = q(element["A"], "area", "A")
        loss = u * a * dt
        rows.append({"name": element.get("name", ""), "W": loss})
        total += loss
    vent = 0.0
    if volume is not None:
        v = q(volume, "volume", "volume")
        vent = 1.2 * 1005 * float(air_changes) * v / 3600 * dt * (1 - float(heat_recovery))
    return {"transmission_W": total, "ventilation_W": vent, "total_W": total + vent, "elements": rows,
            "delta_T_K": dt, "note": "simplified steady-state loss; EN 12831-1 adds thermal bridges, ground and "
                                     "reheat; cooling loads need solar and internal gains"}


def expansion(length: Any, alpha: float, delta_T: Any, E: Any = None) -> dict:
    """Thermal expansion ΔL = α·L·ΔT (α in 1/K or µm/(m·K) when > 1e-3) and the stress if fully restrained."""
    span = q(length, "length", "length")
    a = float(alpha)
    a = a * 1e-6 if a > 1e-3 else a
    dt = q(delta_T, "temperature_difference", "delta_T")
    out = {"elongation_mm": a * span * dt * 1e3, "alpha_per_K": a}
    e = q_opt(E, "stress", "E")
    if e:
        out["restrained_stress_MPa"] = -e * a * dt / 1e6
    return out
