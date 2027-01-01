"""
Propulsion: propellers, gas turbines, piston engines, electric motors and batteries.

  propeller_momentum   actuator disc: induced velocity, ideal power and ideal efficiency for a thrust (or the static
                       thrust of a power with a figure of merit)
  propeller_coefficients  CT, CP, J, efficiency (and the static figure of merit) from measured thrust / power / rpm
  propeller_bemt       blade-element momentum theory with Prandtl's tip loss: thrust, torque, power, efficiency of a
                       propeller from its geometry (constant pitch or tabulated chord / angle); check: the efficiency
                       stays below the momentum-theory ideal
  turbojet / turbofan  steady cycle analysis with component efficiencies (Mattingly, "Elements of Propulsion"):
                       station temperatures and pressures, fuel-air ratio, specific thrust, TSFC, thermal /
                       propulsive / overall efficiencies; check: with ideal components the thermal efficiency equals
                       the Brayton cycle of the Mechanics agent (engine.domains.engineering.mechanics.thermo.brayton)
  piston_lapse         power at altitude (Gagg-Ferrar), turbocharged up to the critical altitude
  electric_motor       Kv / resistance / no-load current model: speed, torque, power, efficiency (check: power
                       balance)
  battery              pack voltage, energy, usable energy, maximum current, mass estimate
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.core.checks import unverified_check
from engine.domains.engineering.aeronautics import AeroError, check
from engine.domains.engineering.aeronautics.atmosphere import RHO0, density, state
from engine.domains.engineering.mechanics.units import G0, parse, q, q_opt

CELL_VOLTAGE = {"lipo": (3.7, 4.2, 3.3), "li-ion": (3.6, 4.2, 3.0), "lifepo4": (3.2, 3.65, 2.8),
                "nimh": (1.2, 1.4, 1.0)}
CELL_ENERGY_WH_KG = {"lipo": 150.0, "li-ion": 230.0, "lifepo4": 110.0, "nimh": 70.0}


# --------------------------------------------------------------------------- #
# Propellers
# --------------------------------------------------------------------------- #

def propeller_momentum(diameter: Any, thrust: Any = None, power: Any = None, speed: Any = "0 m/s",
                       altitude: Any = 0, rho: Any = None, figure_of_merit: float = 1.0, blades_hub: Any = None) -> dict:
    d = q(diameter, "length", "diameter")
    area = math.pi * d * d / 4
    r = density(altitude, rho=rho)
    v = q(speed, "velocity", "speed")
    if thrust is None and power is None:
        raise AeroError("give thrust or power")
    if thrust is not None:
        t = q(thrust, "force", "thrust")
    else:
        p = q(power, "power", "power") * float(figure_of_merit)
        if v > 0:
            # solve P = T (V + vi), vi = -V/2 + sqrt(V²/4 + T/(2ρA)) by bisection
            lo, hi = 0.0, p / v
            for _ in range(200):
                mid = (lo + hi) / 2
                vi = -v / 2 + math.sqrt(v * v / 4 + mid / (2 * r * area))
                lo, hi = (mid, hi) if mid * (v + vi) < p else (lo, mid)
            t = lo
        else:
            t = (2 * r * area) ** (1 / 3) * p ** (2 / 3)
    vi = -v / 2 + math.sqrt(v * v / 4 + t / (2 * r * area))
    ideal_power = t * (v + vi)
    out = {"thrust_N": t, "induced_velocity_m_s": vi, "ideal_power_W": ideal_power, "disc_area_m2": area,
           "disc_loading_N_m2": t / area, "density_kg_m3": r, "slipstream_velocity_m_s": v + 2 * vi}
    if v > 0:
        out["ideal_efficiency"] = t * v / ideal_power
        out["check"] = check("ideal efficiency 2/(1 + √(1 + T/(q·A)))", out["ideal_efficiency"],
                             2 / (1 + math.sqrt(1 + t / (0.5 * r * v * v * area))), rel_tol=1e-9)
    else:
        out["check"] = check("static ideal power T^1.5/√(2ρA)", ideal_power, t ** 1.5 / math.sqrt(2 * r * area),
                             rel_tol=1e-9)
        out["power_with_figure_of_merit_W"] = ideal_power / float(figure_of_merit)
    out["note"] = "actuator disc: an upper bound; real propellers reach 75-88 % of it in cruise, FM 0.5-0.75 static"
    return out


def _omega(rpm: Any) -> float:
    """rad/s of a rotation speed; a bare number is in rpm, as the parameter says (review 2026-10-29)."""
    number, unit = parse(rpm)
    return q(rpm if unit else f"{number} rpm", "angular_velocity", "rpm")


def propeller_coefficients(diameter: Any, rpm: Any, thrust: Any = None, power: Any = None, torque: Any = None,
                           speed: Any = "0 m/s", altitude: Any = 0, rho: Any = None) -> dict:
    d = q(diameter, "length", "diameter")
    n = _omega(rpm) / (2 * math.pi)                               # rev/s
    r = density(altitude, rho=rho)
    v = q(speed, "velocity", "speed")
    p = q_opt(power, "power", "power")
    if p is None and torque is not None:
        p = q(torque, "torque", "torque") * 2 * math.pi * n
    t = q_opt(thrust, "force", "thrust")
    out: dict[str, Any] = {"advance_ratio_J": v / (n * d), "rev_per_s": n, "tip_speed_m_s": math.pi * d * n,
                           "tip_mach": math.pi * d * n / state(q(altitude, "length", "altitude"))["a"]}
    if t is not None:
        out["CT"] = t / (r * n * n * d ** 4)
    if p is not None:
        out["CP"] = p / (r * n ** 3 * d ** 5)
    if t is not None and p is not None:
        if v > 0:
            out["efficiency"] = t * v / p
            out["check"] = check("η = J·CT/CP", out["efficiency"], out["advance_ratio_J"] * out["CT"] / out["CP"],
                                 rel_tol=1e-9)
        else:
            area = math.pi * d * d / 4
            out["figure_of_merit"] = t ** 1.5 / math.sqrt(2 * r * area) / p
            out["thrust_per_power_g_W"] = t / G0 * 1000 / p
    if out["tip_mach"] > 0.8:
        out["warning"] = "tip Mach above 0.8: compressibility losses and noise"
    return out


def propeller_bemt(diameter: Any, rpm: Any, speed: Any = "0 m/s", blades: int = 2, pitch: Any = None,
                   chord: Any = None, stations: Sequence[dict] | None = None, hub_diameter: Any = None,
                   altitude: Any = 0, rho: Any = None, cl_alpha: float = 5.7, alpha_zero_lift_deg: float = -2.0,
                   cl_max: float = 1.2, cd0: float = 0.012, cd_k: float = 0.02, elements: int = 40) -> dict:
    """
    Geometry: pitch (geometric, '10 in' or '0.25 m') + chord (constant), or stations [{r_R, chord, beta_deg}].
    Section polar: cl = cl_alpha·(α - α0) capped at ±cl_max, cd = cd0 + cd_k·cl².
    """
    d = q(diameter, "length", "diameter")
    radius = d / 2
    omega = _omega(rpm)
    v = q(speed, "velocity", "speed")
    r_air = density(altitude, rho=rho)
    hub = q(hub_diameter, "length", "hub_diameter") / 2 if hub_diameter is not None else 0.12 * radius
    nb = int(blades)
    if nb < 1 or omega <= 0 or radius <= hub:
        raise AeroError("blades >= 1, rpm > 0, diameter larger than the hub")
    edges = np.linspace(hub, radius, max(10, min(int(elements), 200)) + 1)
    rs = (edges[:-1] + edges[1:]) / 2
    dr = np.diff(edges)
    if stations:
        table = sorted(stations, key=lambda row: float(row["r_R"]))
        xr = np.array([float(row["r_R"]) for row in table]) * radius
        chords = np.interp(rs, xr, [q(row["chord"], "length", "chord") for row in table])
        betas = np.radians(np.interp(rs, xr, [float(row["beta_deg"]) for row in table]))
    elif pitch is not None and chord is not None:
        p = q(pitch, "length", "pitch")
        chords = np.full_like(rs, q(chord, "length", "chord"))
        betas = np.arctan(p / (2 * math.pi * rs))
    else:
        raise AeroError("give pitch and chord, or stations [{r_R, chord, beta_deg}]")
    a0 = math.radians(float(alpha_zero_lift_deg))
    va, vt = np.full_like(rs, max(v, 0.5)), np.zeros_like(rs)
    stalled = np.zeros_like(rs, dtype=bool)
    for _ in range(500):
        phi = np.arctan2(v + va, omega * rs - vt)
        alpha = betas - phi
        cl = np.clip(cl_alpha * (alpha - a0), -cl_max, cl_max)
        stalled = np.abs(cl_alpha * (alpha - a0)) > cl_max
        cd = cd0 + cd_k * cl * cl
        w2 = (v + va) ** 2 + (omega * rs - vt) ** 2
        cn = cl * np.cos(phi) - cd * np.sin(phi)
        ct = cl * np.sin(phi) + cd * np.cos(phi)
        f_arg = np.exp(-nb * (radius - rs) / (2 * rs * np.maximum(np.sin(phi), 1e-3)))
        loss = np.maximum(2 / math.pi * np.arccos(np.clip(f_arg, 0, 1)), 1e-3)
        dt = 0.5 * r_air * w2 * nb * chords * cn                 # thrust per unit radius
        dq = 0.5 * r_air * w2 * nb * chords * ct * rs            # torque per unit radius
        new_va = -v / 2 + np.sqrt(v * v / 4 + np.maximum(dt, 0) / (4 * math.pi * rs * r_air * loss))
        new_vt = dq / (4 * math.pi * rs ** 2 * r_air * loss * np.maximum(v + new_va, 1e-6))
        if np.max(np.abs(new_va - va)) < 1e-6 and np.max(np.abs(new_vt - vt)) < 1e-6:
            va, vt = new_va, new_vt
            break
        va, vt = 0.6 * va + 0.4 * new_va, 0.6 * vt + 0.4 * new_vt
    thrust = float(np.sum(dt * dr))
    torque = float(np.sum(dq * dr))
    power = torque * omega
    n = omega / (2 * math.pi)
    out: dict[str, Any] = {"thrust_N": thrust, "thrust_kgf": thrust / G0, "torque_Nm": torque, "power_W": power,
                           "CT": thrust / (r_air * n * n * d ** 4), "CP": power / (r_air * n ** 3 * d ** 5),
                           "advance_ratio_J": v / (n * d), "stalled_fraction_of_span": float(stalled.mean()),
                           "assumptions": "blade-element momentum, Prandtl tip loss, linear lift to cl_max, "
                                          "parabolic drag, no compressibility, no hub / body interference"}
    area = math.pi * radius ** 2
    if v > 0 and thrust > 0:
        eta = thrust * v / power
        ideal = 2 / (1 + math.sqrt(1 + thrust / (0.5 * r_air * v * v * area)))
        out["efficiency"] = eta
        out["check"] = {"method": "momentum theory: efficiency below the ideal actuator-disc value",
                        "value": eta, "reference": ideal, "agrees": bool(eta <= ideal + 1e-9)}
    elif thrust > 0:
        fm = thrust ** 1.5 / math.sqrt(2 * r_air * area) / power
        out["figure_of_merit"] = fm
        out["check"] = {"method": "momentum theory: static figure of merit below 1", "value": fm, "reference": 1.0,
                        "agrees": bool(fm <= 1.0)}
    if thrust <= 0:
        out["warning"] = "no positive thrust: the blades are windmilling at this speed / pitch"
    if out["stalled_fraction_of_span"] > 0.2:
        out["note"] = "much of the blade is stalled (typical of high-pitch props at low speed): the result is rough"
    out["_r"], out["_dT"] = rs, dt
    return out


# --------------------------------------------------------------------------- #
# Gas turbines
# --------------------------------------------------------------------------- #

def _cycle(altitude: Any, mach: float, overall_pressure_ratio: float, turbine_inlet_temperature: Any,
           bypass_ratio: float, fan_pressure_ratio: float, eta_c: float, eta_f: float, eta_t: float, eta_b: float,
           eta_m: float, eta_n: float, pi_d: float, pi_b: float, heating_value: Any, gamma_c: float, cp_c: float,
           gamma_t: float, cp_t: float) -> dict:
    h = q(altitude, "length", "altitude")
    s = state(h)
    t0, p0 = s["T"], s["p"]
    v0 = float(mach) * s["a"]
    hpr = q(heating_value, "specific_energy", "heating_value")
    tt4 = q(turbine_inlet_temperature, "temperature", "turbine_inlet_temperature")
    kc, kt = (gamma_c - 1) / gamma_c, (gamma_t - 1) / gamma_t
    tt0 = t0 * (1 + (gamma_c - 1) / 2 * mach ** 2)
    pt0 = p0 * (tt0 / t0) ** (1 / kc)
    tt2, pt2 = tt0, pt0 * pi_d
    pc = float(overall_pressure_ratio)
    if pc <= 1 or tt4 <= tt0:
        raise AeroError("pressure ratio above 1 and the turbine inlet temperature above the inlet temperature")
    tt3 = tt2 * (1 + (pc ** kc - 1) / eta_c)
    pt3 = pt2 * pc
    f = (cp_t * tt4 - cp_c * tt3) / (eta_b * hpr - cp_t * tt4)
    if f <= 0:
        raise AeroError("no fuel needed: the turbine inlet temperature is below the compressor exit")
    pt4 = pt3 * pi_b
    alpha = float(bypass_ratio)
    tt13 = tt2 * (1 + (fan_pressure_ratio ** kc - 1) / eta_f) if alpha else tt2
    work = cp_c * (tt3 - tt2) + alpha * cp_c * (tt13 - tt2)
    tt5 = tt4 - work / ((1 + f) * cp_t * eta_m)
    if tt5 <= 0:
        raise AeroError("the turbine cannot drive the compressor and fan: raise the turbine inlet temperature")
    pt5 = pt4 * (1 - (1 - tt5 / tt4) / eta_t) ** (1 / kt)
    if pt5 <= p0:
        raise AeroError("no expansion left for the core nozzle (pt5 <= p0)")
    t9 = tt5 * (1 - eta_n * (1 - (p0 / pt5) ** kt))
    v9 = math.sqrt(2 * cp_t * (tt5 - t9))
    out: dict[str, Any] = {"T0_K": t0, "p0_Pa": p0, "flight_speed_m_s": v0, "Tt2_K": tt2, "Tt3_K": tt3,
                           "pt3_kPa": pt3 / 1e3, "Tt4_K": tt4, "Tt5_K": tt5, "pt5_kPa": pt5 / 1e3,
                           "core_exhaust_velocity_m_s": v9, "fuel_air_ratio": f}
    thrust_core = (1 + f) * v9 - v0
    kinetic = (1 + f) * v9 ** 2 / 2 - v0 ** 2 / 2
    thrust_fan = 0.0
    if alpha:
        pt13 = pt2 * fan_pressure_ratio
        t19 = tt13 * (1 - eta_n * (1 - (p0 / pt13) ** kc))
        v19 = math.sqrt(2 * cp_c * (tt13 - t19))
        thrust_fan = alpha * (v19 - v0)
        kinetic += alpha * (v19 ** 2 - v0 ** 2) / 2
        out.update({"Tt13_K": tt13, "fan_exhaust_velocity_m_s": v19})
    specific = thrust_core + thrust_fan                           # per unit core mass flow
    if specific <= 0:
        raise AeroError("no net thrust at this flight condition")
    tsfc = f / specific                                           # kg/(N·s)
    out.update({"specific_thrust_N_s_kg": specific / (1 + alpha), "specific_thrust_per_core_flow_N_s_kg": specific,
                "TSFC_mg_N_s": tsfc * 1e6, "TSFC_kg_N_h": tsfc * 3600, "TSFC_lb_lbf_h": tsfc * 3600 * G0,
                "thermal_efficiency": kinetic / (f * hpr),
                "propulsive_efficiency": specific * v0 / kinetic if v0 > 0 else 0.0,
                "overall_efficiency": specific * v0 / (f * hpr) if v0 > 0 else 0.0,
                "nozzle_pressure_ratio": pt5 / p0})
    if pt5 / p0 > ((gamma_t + 1) / 2) ** (1 / kt):
        out["note"] = ("the core nozzle pressure ratio exceeds the critical value: full expansion assumes a "
                       "convergent-divergent nozzle (a convergent one gives slightly less thrust)")
    ideal = (eta_c == eta_f == eta_t == eta_b == eta_m == eta_n == 1.0 and pi_d == pi_b == 1.0
             and gamma_c == gamma_t and cp_c == cp_t and not alpha)
    from engine.domains.engineering.mechanics.thermo import brayton

    reference = brayton(pressure_ratio=(pt0 / p0) * pc, T1=f"{t0} K", T3=f"{tt4} K", p1=f"{p0} Pa",
                        gamma=gamma_c, cp=cp_c)["efficiency"]
    out["ideal_brayton_efficiency"] = reference
    if ideal:
        out["check"] = check("ideal cycle: thermal efficiency = Brayton 1 - 1/(τr·τc) (Mechanics agent's "
                             "brayton; fuel mass neglected there)", out["thermal_efficiency"], reference,
                             rel_tol=0.03)
    elif out["thermal_efficiency"] > reference + 1e-6:
        out["warning"] = "thermal efficiency above the ideal Brayton cycle: check the inputs"
    if tt4 > 2000:
        out["warning"] = "turbine inlet temperature above 2000 K: beyond today's materials and cooling"
    return out


def turbojet(altitude: Any = 0, mach: float = 0.0, pressure_ratio: float = 10.0,
             turbine_inlet_temperature: Any = "1400 K", eta_c: float = 0.86, eta_t: float = 0.89,
             eta_b: float = 0.99, eta_m: float = 0.99, eta_n: float = 0.97, pi_d: float = 0.97, pi_b: float = 0.95,
             heating_value: Any = "43 MJ/kg", gamma_c: float = 1.4, cp_c: float = 1004.0, gamma_t: float = 1.33,
             cp_t: float = 1156.0) -> dict:
    out = _cycle(altitude, mach, pressure_ratio, turbine_inlet_temperature, 0.0, 1.0, eta_c, 1.0, eta_t, eta_b,
                 eta_m, eta_n, pi_d, pi_b, heating_value, gamma_c, cp_c, gamma_t, cp_t)
    out["method"] = "turbojet cycle with component efficiencies (Mattingly), full expansion"
    return out


def turbofan(altitude: Any = 0, mach: float = 0.0, overall_pressure_ratio: float = 30.0,
             fan_pressure_ratio: float = 1.6, bypass_ratio: float = 5.0, turbine_inlet_temperature: Any = "1600 K",
             eta_c: float = 0.86, eta_f: float = 0.89, eta_t: float = 0.89, eta_b: float = 0.99, eta_m: float = 0.99,
             eta_n: float = 0.97, pi_d: float = 0.98, pi_b: float = 0.95, heating_value: Any = "43 MJ/kg",
             gamma_c: float = 1.4, cp_c: float = 1004.0, gamma_t: float = 1.33, cp_t: float = 1156.0) -> dict:
    out = _cycle(altitude, mach, overall_pressure_ratio, turbine_inlet_temperature, bypass_ratio,
                 fan_pressure_ratio, eta_c, eta_f, eta_t, eta_b, eta_m, eta_n, pi_d, pi_b, heating_value, gamma_c,
                 cp_c, gamma_t, cp_t)
    out["method"] = ("separate-exhaust turbofan cycle with component efficiencies (Mattingly), full expansion; "
                     "specific thrust per unit of total air flow")
    return out


def piston_lapse(power: Any, altitude: Any, delta_T: Any = None, critical_altitude: Any = None) -> dict:
    p0 = q(power, "power", "power")
    h = q(altitude, "length", "altitude")
    rho = density(altitude, delta_T)
    sigma = rho / RHO0
    crit = q_opt(critical_altitude, "length", "critical_altitude")
    if crit is not None and h <= crit:
        ratio = 1.0
        method = "turbocharged / supercharged: sea-level power up to the critical altitude"
    else:
        sigma_eff = sigma if crit is None else sigma / (density(crit) / RHO0)
        ratio = max(sigma_eff - (1 - sigma_eff) / 7.55, 0.0)
        method = "Gagg-Ferrar: P/P0 = σ - (1 - σ)/7.55" + (" above the critical altitude" if crit is not None else "")
    out = {"power_W": p0 * ratio, "power_ratio": ratio, "density_ratio_sigma": sigma, "method": method}
    if crit is None or h > crit:
        # the linear fit 1.132σ - 0.132 is the same law written differently, evaluated on the effective density ratio
        sigma_ref = sigma if crit is None else sigma_eff
        out["check"] = check("Gagg-Ferrar equivalent form 1.132σ - 0.132", ratio, max(1.1325 * sigma_ref - 0.1325, 0),
                             rel_tol=0.01, abs_tol=0.005)
    return out


def electric_motor(kv: float, resistance: Any, no_load_current: Any, voltage: Any, current: Any = None,
                   torque: Any = None) -> dict:
    """Kv in rpm/V; give the current drawn or the load torque."""
    kv_rad = float(kv) * 2 * math.pi / 60                         # rad/s per V
    rm = q(resistance, "resistance", "resistance")
    i0 = q(no_load_current, "current", "no_load_current")
    u = q(voltage, "voltage", "voltage")
    if current is not None:
        i = q(current, "current", "current")
    elif torque is not None:
        i = q(torque, "torque", "torque") * kv_rad + i0
    else:
        raise AeroError("give current (A) or torque")
    back_emf = u - i * rm
    if back_emf <= 0:
        raise AeroError("the current exceeds the stall current V/R: the motor does not turn")
    omega = back_emf * kv_rad
    shaft_torque = (i - i0) / kv_rad
    p_in = u * i
    p_out = shaft_torque * omega
    out = {"rpm": omega * 60 / (2 * math.pi), "torque_Nm": shaft_torque, "input_power_W": p_in,
           "shaft_power_W": p_out, "efficiency": p_out / p_in if p_in else 0.0,
           "copper_loss_W": i * i * rm, "iron_loss_W": back_emf * i0,
           "current_for_max_efficiency_A": math.sqrt(i0 * u / rm) if rm else None,
           "stall_current_A": u / rm if rm else None,
           # the losses add up to the input by the motor model's own equations: not a verification
           "check": unverified_check("first-order DC motor model (Kv, R, I0); no second method")}
    if out["efficiency"] < 0.6:
        out["note"] = "efficiency below 60 %: the motor works far from its best point"
    return out


def battery(cells_series: int, capacity: Any, chemistry: str = "lipo", cells_parallel: int = 1,
            c_rating: float | None = None, usable_fraction: float = 0.8, specific_energy: Any = None) -> dict:
    chem = str(chemistry).lower()
    if chem not in CELL_VOLTAGE:
        raise AeroError(f"chemistry: {', '.join(CELL_VOLTAGE)}")
    nominal, full, empty = CELL_VOLTAGE[chem]
    cap_c = q(capacity, "charge", "capacity") * int(cells_parallel)
    ah = cap_c / 3600
    v = nominal * int(cells_series)
    energy_wh = v * ah
    e_star = (q(specific_energy, "specific_energy", "specific_energy") / 3600 if specific_energy is not None
              else CELL_ENERGY_WH_KG[chem])
    out = {"pack": f"{int(cells_series)}S{int(cells_parallel)}P {chem}", "nominal_voltage_V": v,
           "full_voltage_V": full * int(cells_series), "empty_voltage_V": empty * int(cells_series),
           "capacity_Ah": ah, "energy_Wh": energy_wh, "usable_energy_Wh": energy_wh * float(usable_fraction),
           "estimated_mass_kg": energy_wh / e_star, "specific_energy_Wh_kg": e_star}
    if c_rating:
        out["max_continuous_current_A"] = float(c_rating) * ah
        out["max_power_W"] = out["max_continuous_current_A"] * v
    out["note"] = ("nominal values; real capacity drops with high current, cold and ageing; the mass is estimated "
                   "from a typical specific energy unless given")
    if energy_wh > 100:
        out["transport_note"] = "above 100 Wh: airline / shipping limits apply to lithium batteries (IATA)"
    return out
