"""
Rotors: helicopters and multicopter drones (Leishman, "Principles of Helicopter Aerodynamics", ch. 2-5).

  hover            momentum theory for a rotor (or n rotors): induced velocity, ideal power, power with a figure of
                   merit or from the blade-element estimate (κ·Pi + ρA·Vtip³·σ·Cd0/8), disc and power loading
                   (check: Pi = T^1.5/√(2ρA))
  forward_flight   power required vs airspeed: induced (Glauert's inflow), profile (1 + 4.65 μ²) and parasite
                   (flat-plate area) power; best-endurance and best-range speeds (check: the curve at zero speed
                   equals the hover power)
  multicopter      drone sizing: thrust and power per rotor in hover, electrical power and current, hover
                   endurance from the battery, thrust-to-weight with the motors' maximum thrust, warnings (low T/W,
                   battery C-rate, heavy disc loading)
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.aeronautics import AeroError, check, force
from engine.domains.engineering.aeronautics.atmosphere import density
from engine.domains.engineering.mechanics.units import G0, q

KT = 1852 / 3600


def _thrust(mass: Any, thrust: Any) -> float:
    if thrust is not None:
        return force(thrust, "thrust")
    if mass is not None:
        return q(mass, "mass", "mass") * G0
    raise AeroError("give mass or thrust")


def hover(diameter: Any, mass: Any = None, thrust: Any = None, rotors: int = 1, altitude: Any = 0,
          delta_T: Any = None, figure_of_merit: float | None = None, solidity: float | None = None,
          tip_speed: Any = None, cd0: float = 0.011, kappa: float = 1.15) -> dict:
    d = q(diameter, "length", "diameter")
    area = math.pi * d * d / 4
    rho = density(altitude, delta_T)
    n = max(1, int(rotors))
    t_total = _thrust(mass, thrust)
    t = t_total / n
    vi = math.sqrt(t / (2 * rho * area))
    p_ideal = t * vi
    out: dict[str, Any] = {"rotors": n, "thrust_per_rotor_N": t, "induced_velocity_m_s": vi,
                           "ideal_power_per_rotor_W": p_ideal, "disc_loading_N_m2": t / area,
                           "density_kg_m3": rho}
    if solidity is not None and tip_speed is not None:
        vt = q(tip_speed, "velocity", "tip_speed")
        profile = rho * area * vt ** 3 * float(solidity) * float(cd0) / 8
        power = float(kappa) * p_ideal + profile
        ct = t / (rho * area * vt * vt)
        out.update({"profile_power_per_rotor_W": profile, "thrust_coefficient_CT": ct,
                    "blade_loading_CT_sigma": ct / float(solidity), "figure_of_merit": p_ideal / power})
        if ct / float(solidity) > 0.12:
            out["warning"] = "blade loading CT/σ above 0.12: close to blade stall"
    elif figure_of_merit:
        power = p_ideal / float(figure_of_merit)
        out["figure_of_merit"] = float(figure_of_merit)
    else:
        power = p_ideal / 0.7
        out["figure_of_merit"] = 0.7
        out["note"] = "figure of merit 0.7 assumed (good full-size rotors 0.7-0.8, small drone propellers 0.5-0.65)"
    out.update({"power_per_rotor_W": power, "total_power_W": power * n, "power_loading_N_W": t / power,
                "check": check("ideal power T^1.5/√(2ρA)", p_ideal, t ** 1.5 / math.sqrt(2 * rho * area),
                               rel_tol=1e-9)})
    return out


def forward_flight(mass: Any, diameter: Any, tip_speed: Any, solidity: float, flat_plate_area: Any,
                   cd0: float = 0.011, kappa: float = 1.15, altitude: Any = 0, delta_T: Any = None,
                   speed_range: Sequence[Any] = ("0 m/s", "80 m/s"), points: int = 81,
                   tail_rotor_fraction: float = 0.1, transmission_efficiency: float = 0.95) -> dict:
    w = q(mass, "mass", "mass") * G0
    d = q(diameter, "length", "diameter")
    area = math.pi * d * d / 4
    vt = q(tip_speed, "velocity", "tip_speed")
    f = q(flat_plate_area, "area", "flat_plate_area")
    rho = density(altitude, delta_T)
    lo, hi = (q(v, "velocity", "speed_range") for v in speed_range)
    vs = np.linspace(lo, hi, max(10, min(int(points), 300)))
    vh = math.sqrt(w / (2 * rho * area))
    induced = []
    for v in vs:
        vi = vh
        for _ in range(200):                                     # Glauert: vi = vh² / √(V² + vi²) (level, small α)
            new = vh * vh / math.sqrt(v * v + vi * vi)
            if abs(new - vi) < 1e-10:
                break
            vi = 0.5 * (vi + new)
        induced.append(vi)
    induced = np.asarray(induced)
    mu = vs / vt
    p_i = float(kappa) * w * induced
    p_0 = rho * area * vt ** 3 * float(solidity) * float(cd0) / 8 * (1 + 4.65 * mu ** 2)
    p_p = 0.5 * rho * f * vs ** 3
    main = p_i + p_0 + p_p
    total = main * (1 + float(tail_rotor_fraction)) / float(transmission_efficiency)
    i_end = int(np.argmin(total))
    per_distance = np.where(vs > 0.5, total / np.maximum(vs, 1e-9), np.inf)
    i_range = int(np.argmin(per_distance))
    hover_power = (float(kappa) * w * vh + rho * area * vt ** 3 * float(solidity) * float(cd0) / 8) \
        * (1 + float(tail_rotor_fraction)) / float(transmission_efficiency)
    out = {"hover_induced_velocity_m_s": vh, "hover_power_W": float(total[0]) if vs[0] == 0 else hover_power,
           "best_endurance_speed_m_s": float(vs[i_end]), "best_endurance_speed_kt": float(vs[i_end] / KT),
           "minimum_power_W": float(total[i_end]), "best_range_speed_m_s": float(vs[i_range]),
           "best_range_speed_kt": float(vs[i_range] / KT), "power_at_best_range_W": float(total[i_range]),
           "advance_ratio_at_max_speed": float(mu[-1]),
           "table": [{"V_kt": float(v / KT), "P_induced_kW": float(a / 1e3), "P_profile_kW": float(b / 1e3),
                      "P_parasite_kW": float(c / 1e3), "P_total_kW": float(t / 1e3)}
                     for v, a, b, c, t in list(zip(vs, p_i, p_0, p_p, total))[::max(1, len(vs) // 10)]],
           "method": "momentum (Glauert) induced power, blade-element profile power (1 + 4.65 μ²), parasite "
                     "½ρfV³; tail rotor as a fraction of the main rotor power",
           "_v": vs, "_total": total, "_induced": p_i, "_profile": p_0, "_parasite": p_p}
    if vs[0] == 0:
        out["check"] = check("power curve at zero speed = hover power", float(total[0]), hover_power, rel_tol=1e-6)
    if mu[-1] > 0.4:
        out["warning"] = "advance ratio above 0.4: retreating blade stall and compressibility limit the real speed"
    return out


def multicopter(mass: Any, rotors: int, prop_diameter: Any, cells_series: int | None = None,
                capacity: Any = None, chemistry: str = "lipo", usable_fraction: float = 0.8,
                figure_of_merit: float = 0.6, motor_efficiency: float = 0.85, max_thrust_per_motor: Any = None,
                c_rating: float | None = None, altitude: Any = 0, delta_T: Any = None,
                battery_mass: Any = None) -> dict:
    """mass = take-off mass with battery and payload; max_thrust_per_motor from the motor maker's table."""
    from engine.domains.engineering.aeronautics.propulsion import battery

    n = int(rotors)
    if n < 3:
        raise AeroError("a multicopter has at least 3 rotors")
    hovering = hover(prop_diameter, mass=mass, rotors=n, altitude=altitude, delta_T=delta_T,
                     figure_of_merit=figure_of_merit)
    shaft = hovering["total_power_W"]
    electrical = shaft / float(motor_efficiency)
    w = q(mass, "mass", "mass") * G0
    out: dict[str, Any] = {"hover_thrust_per_rotor_N": hovering["thrust_per_rotor_N"],
                           "hover_thrust_per_rotor_g": hovering["thrust_per_rotor_N"] / G0 * 1000,
                           "disc_loading_N_m2": hovering["disc_loading_N_m2"], "hover_shaft_power_W": shaft,
                           "hover_electrical_power_W": electrical, "figure_of_merit": figure_of_merit,
                           "motor_and_esc_efficiency": motor_efficiency,
                           "efficiency_g_per_W": w / G0 * 1000 / electrical}
    warnings = []
    if cells_series and capacity is not None:
        pack = battery(int(cells_series), capacity, chemistry, usable_fraction=usable_fraction, c_rating=c_rating)
        current = electrical / pack["nominal_voltage_V"]
        endurance_min = pack["usable_energy_Wh"] / electrical * 60
        out.update({"battery": pack["pack"], "battery_energy_Wh": pack["energy_Wh"], "hover_current_A": current,
                    "hover_endurance_min": endurance_min, "hover_c_rate": current / pack["capacity_Ah"]})
        out["check"] = check("endurance from the current: usable Ah / I", endurance_min,
                             pack["capacity_Ah"] * float(usable_fraction) / current * 60, rel_tol=1e-9)
        if c_rating and current > pack.get("max_continuous_current_A", float("inf")):
            warnings.append("the hover current exceeds the battery's continuous rating")
        if battery_mass is not None:
            share = q(battery_mass, "mass", "battery_mass") * G0 / w
            out["battery_mass_fraction"] = share
            if share > 0.5:
                warnings.append("battery above half the mass: endurance gains flatten out")
        out["note"] = "hover only: forward flight, wind, cold and battery ageing shorten it; land with reserve"
    if max_thrust_per_motor is not None:
        t_max = force(max_thrust_per_motor, "max_thrust_per_motor")
        tw = t_max * n / w
        out["thrust_to_weight"] = tw
        out["hover_thrust_fraction_of_max"] = 1 / tw
        if tw < 1.6:
            warnings.append(f"thrust-to-weight {tw:.2f}: too low for safe control (aim for 2 or more)")
    if hovering["disc_loading_N_m2"] > 400:
        warnings.append("high disc loading: bigger propellers would hover with less power")
    if warnings:
        out["warnings"] = warnings
    return out
