"""
Fluids and fluid power: water / air properties (tables, linear interpolation), Reynolds number, Darcy friction
factor (Colebrook-White solved iteratively; Haaland as the independent check; 64/Re in laminar flow), pipe head and
pressure losses with minor losses, pump operating point on the system curve (quadratic fit of the pump curve
points), NPSH available, affinity laws, hydraulic / pneumatic cylinders, orifice flow.

Water properties: density and dynamic viscosity at 0-100 °C (IAPWS-based handbook values), vapour pressure at
0-100 °C. Other fluids: give density and viscosity (or use CoolProp through run_python when installed).
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.mechanics.units import G0, q, q_opt

WATER_T = (0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100)
WATER_RHO = (999.8, 999.7, 998.2, 995.7, 992.2, 988.0, 983.2, 977.8, 971.8, 965.3, 958.4)
WATER_MU = (1.792e-3, 1.307e-3, 1.002e-3, 0.798e-3, 0.653e-3, 0.547e-3, 0.467e-3, 0.404e-3, 0.355e-3, 0.315e-3,
            0.282e-3)
WATER_PV_KPA = (0.611, 1.228, 2.339, 4.247, 7.384, 12.35, 19.95, 31.20, 47.41, 70.18, 101.42)
AIR_20C = (1.204, 1.825e-5)
WATER_SOURCE = "handbook values from IAPWS-95 / IAPWS 2008 viscosity (interpolated linearly between 10 °C steps)"
ROUGHNESS_MM = {"drawn_tubing": 0.0015, "pvc": 0.0015, "pe": 0.007, "copper": 0.0015, "stainless": 0.015,
                "commercial_steel": 0.045, "galvanized": 0.15, "cast_iron": 0.26, "concrete": 1.0,
                "riveted_steel": 3.0}


class FluidError(ValueError):
    pass


def fluid_properties(fluid: str = "water", temperature: Any = "20 °C", density: Any = None,
                     viscosity: Any = None) -> dict:
    """Density (kg/m³) and dynamic viscosity (Pa·s) of water (0-100 °C), air (20 °C) or the values given."""
    if density is not None and viscosity is not None:
        return {"density": q(density, "density", "density"), "viscosity": q(viscosity, "dynamic_viscosity",
                                                                             "viscosity"), "source": "given"}
    if fluid == "water":
        t = q(temperature, "temperature", "temperature") - 273.15
        if not 0 <= t <= 100:
            raise FluidError("water properties tabulated from 0 to 100 °C: give density and viscosity")
        return {"density": float(np.interp(t, WATER_T, WATER_RHO)), "viscosity": float(np.interp(t, WATER_T,
                                                                                                 WATER_MU)),
                # the vapour pressure grows exponentially: interpolate its logarithm (linear overestimates by ~4 %)
                "vapour_pressure_Pa": math.exp(float(np.interp(t, WATER_T, np.log(WATER_PV_KPA)))) * 1e3,
                "temperature_C": t,
                "source": WATER_SOURCE}
    if fluid == "air":
        return {"density": AIR_20C[0], "viscosity": AIR_20C[1], "source": "dry air at 20 °C, 101.325 kPa"}
    raise FluidError("fluid: water or air, or give density and viscosity")


def friction_factor(reynolds: float, relative_roughness: float) -> dict:
    """Darcy friction factor: laminar 64/Re; turbulent Colebrook-White (iterated) checked against Haaland."""
    re, rr = float(reynolds), float(relative_roughness)
    if re <= 0:
        raise FluidError("Reynolds number must be positive")
    if re < 2300:
        return {"f": 64 / re, "regime": "laminar", "check": {"method": "Hagen-Poiseuille 64/Re", "agrees": True}}
    haaland = (-1.8 * math.log10((rr / 3.7) ** 1.11 + 6.9 / re)) ** -2
    f = haaland
    for _ in range(100):
        new = (-2 * math.log10(rr / 3.7 + 2.51 / (re * math.sqrt(f)))) ** -2
        if abs(new - f) < 1e-14:
            break
        f = new
    regime = "transitional (2300-4000: uncertain, turbulent value given)" if re < 4000 else "turbulent"
    return {"f": f, "regime": regime, "check": {"method": "Haaland explicit formula (±2 % of Colebrook)",
                                                "f": haaland, "agrees": abs(haaland - f) <= 0.03 * f}}


def pipe(flow: Any, d: Any, length: Any, roughness: Any = None, material: str = "commercial_steel",
         minor_K: float = 0.0, fluid: str = "water", temperature: Any = "20 °C", density: Any = None,
         viscosity: Any = None, elevation: Any = 0) -> dict:
    """Pressure drop of a full circular pipe: velocity, Re, friction factor, major + minor losses, total head."""
    qv = q(flow, "flow", "flow")
    dia = q(d, "length", "d")
    span = q(length, "length", "length")
    eps = q(roughness, "length", "roughness") if roughness is not None else ROUGHNESS_MM.get(material, None)
    if eps is None:
        raise FluidError(f"material {material!r}: {', '.join(ROUGHNESS_MM)} (or give roughness)")
    if roughness is None:
        eps = eps / 1e3
    props = fluid_properties(fluid, temperature, density, viscosity)
    rho, mu = props["density"], props["viscosity"]
    area = math.pi * dia ** 2 / 4
    v = qv / area
    re = rho * v * dia / mu
    fr = friction_factor(re, eps / dia)
    hf = fr["f"] * span / dia * v * v / (2 * G0)
    hm = float(minor_K) * v * v / (2 * G0)
    dz = q(elevation, "length", "elevation")
    total = hf + hm + dz
    out = {"velocity_m_s": v, "reynolds": re, "relative_roughness": eps / dia, "friction_factor": fr["f"],
           "regime": fr["regime"], "head_loss_major_m": hf, "head_loss_minor_m": hm, "static_head_m": dz,
           "total_head_m": total, "pressure_drop_kPa": rho * G0 * total / 1e3,
           "system_k_s2_m5": (hf + hm) / qv ** 2 if qv else None, "fluid": props, "check": fr["check"]}
    if v > 3 and fluid == "water":
        out["warning"] = "water velocity above 3 m/s: noise and erosion; usual design 0.5-2 m/s"
    return out


def pump_point(pump_curve: Sequence[Sequence[float]], static_head: Any = 0, system_k: float | None = None,
               system_points: Sequence[Sequence[float]] | None = None, efficiency: float | None = None,
               density: Any = "998 kg/m3", flow_unit: str = "m3/h") -> dict:
    """
    Operating point: pump curve [[Q, H(m)], ...] (Q in flow_unit) fitted with H = a + bQ + cQ²; system curve
    H = H_static + k·Q² (k in m per (m³/s)²) or points. Shaft power with the efficiency.
    """
    factor = q(f"1 {flow_unit}", "flow", "flow_unit")
    pts = np.array(pump_curve, dtype=float)
    if pts.shape[0] < 3:
        raise FluidError("give at least 3 points of the pump curve")
    qs, hs = pts[:, 0] * factor, pts[:, 1]
    c2, c1, c0 = np.polyfit(qs, hs, 2)
    hstat = q(static_head, "length", "static_head")
    if system_points is not None:
        sp = np.array(system_points, dtype=float)
        k = float(np.sum((sp[:, 1] - hstat) * (sp[:, 0] * factor) ** 2) / np.sum((sp[:, 0] * factor) ** 4))
    elif system_k is not None:
        k = float(system_k)
    else:
        raise FluidError("give system_k (from the pipe operation) or system_points")
    roots = np.roots([c2 - k, c1, c0 - hstat])
    real = [r.real for r in roots if abs(r.imag) < 1e-12 and r.real > 0]
    if not real:
        raise FluidError("the pump cannot deliver against this system (no intersection)")
    qop = min(real, key=lambda r: abs(r - qs.mean()))
    hop = c0 + c1 * qop + c2 * qop * qop
    rho = q(density, "density", "density")
    out = {"flow": qop / factor, "flow_unit": flow_unit, "head_m": hop, "hydraulic_power_kW": rho * G0 * qop * hop / 1e3,
           "pump_fit": {"a": c0, "b": c1, "c": c2, "max_fit_error_m": float(np.max(np.abs(
               c0 + c1 * qs + c2 * qs ** 2 - hs)))},
           "check": {"method": "system head at the operating flow equals the pump head",
                     "system_head_m": hstat + k * qop * qop, "agrees": abs(hstat + k * qop * qop - hop) < 1e-6 * max(1, hop)}}
    if qop > qs.max() * 1.05 or qop < qs.min() * 0.95:
        out["warning"] = "the operating point is outside the given pump curve (extrapolated)"
    if efficiency:
        out["shaft_power_kW"] = out["hydraulic_power_kW"] / float(efficiency)
    return out


def npsh_available(suction_head: Any, losses: Any = 0, temperature: Any = "20 °C", pressure: Any = "101.325 kPa",
                   density: Any = None) -> dict:
    """NPSHa = (p_surface - p_vapour)/(ρg) + z_suction (+ above the pump, - below) - suction losses (water)."""
    props = fluid_properties("water", temperature)
    rho = q(density, "density", "density") if density is not None else props["density"]
    p = q(pressure, "stress", "pressure")
    value = (p - props["vapour_pressure_Pa"]) / (rho * G0) + q(suction_head, "length", "suction_head") \
        - q(losses, "length", "losses")
    return {"NPSHa_m": value, "vapour_pressure_kPa": props["vapour_pressure_Pa"] / 1e3,
            "note": "keep NPSHa above the pump's NPSHr with a margin (≥ 0.5-1 m or 10-30 %)"}


def affinity(flow: Any, head: Any, power: Any, n1: Any, n2: Any, d1: Any = None, d2: Any = None) -> dict:
    """Affinity laws: Q ∝ n·D³, H ∝ n²·D², P ∝ n³·D⁵ (same pump, similar points)."""
    r = q(n2, "angular_velocity", "n2") / q(n1, "angular_velocity", "n1")
    dr = q(d2, "length", "d2") / q(d1, "length", "d1") if d1 is not None and d2 is not None else 1.0
    qv, h, p = q(flow, "flow", "flow"), q(head, "length", "head"), q(power, "power", "power")
    return {"flow_m3_h": qv * r * dr ** 3 * 3600, "head_m": h * r * r * dr * dr, "power_kW": p * r ** 3 * dr ** 5 / 1e3}


def cylinder(bore: Any, rod: Any = 0, pressure: Any = None, flow: Any = None, force: Any = None,
             efficiency: float = 0.9, stroke: Any = None, pneumatic: bool = False) -> dict:
    """Hydraulic / pneumatic cylinder: push / pull forces, speeds, required pressure, air consumption."""
    d = q(bore, "length", "bore")
    dr = q(rod, "length", "rod")
    if dr >= d:
        raise FluidError("the rod must be thinner than the bore")
    a_full, a_ring = math.pi * d * d / 4, math.pi * (d * d - dr * dr) / 4
    out: dict[str, Any] = {"area_piston_cm2": a_full * 1e4, "area_annulus_cm2": a_ring * 1e4}
    p = q_opt(pressure, "stress", "pressure")
    if p is not None:
        out["push_force_kN"] = p * a_full * efficiency / 1e3
        out["pull_force_kN"] = p * a_ring * efficiency / 1e3
    if force is not None:
        f = q(force, "force", "force")
        out["pressure_needed_push_bar"] = f / (a_full * efficiency) / 1e5
        out["pressure_needed_pull_bar"] = f / (a_ring * efficiency) / 1e5
    if flow is not None:
        qv = q(flow, "flow", "flow")
        out["speed_out_m_s"] = qv / a_full
        out["speed_in_m_s"] = qv / a_ring
        if p is not None:
            out["hydraulic_power_kW"] = p * qv / 1e3
    if pneumatic and stroke is not None and p is not None:
        s = q(stroke, "length", "stroke")
        ratio = (p + 101_325) / 101_325
        out["free_air_per_cycle_l"] = (a_full + a_ring) * s * ratio * 1e3
    return out


def orifice(d: Any, delta_p: Any, density: Any = "998 kg/m3", cd: float = 0.61) -> dict:
    """Flow through a sharp-edged orifice: Q = Cd·A·√(2Δp/ρ)."""
    area = math.pi * q(d, "length", "d") ** 2 / 4
    dp = q(delta_p, "stress", "delta_p")
    rho = q(density, "density", "density")
    flow = cd * area * math.sqrt(2 * dp / rho)
    return {"flow_l_min": flow * 60e3, "flow_m3_h": flow * 3600, "velocity_jet_m_s": math.sqrt(2 * dp / rho)}
