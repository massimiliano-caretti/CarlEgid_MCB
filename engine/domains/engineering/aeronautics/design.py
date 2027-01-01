"""
Conceptual aircraft design: the first numbers of a new aircraft or drone, with the textbook methods named.

  constraint_diagram   thrust-to-weight (or power-to-weight) needed vs wing loading for stall, take-off, climb,
                       cruise, sustained turn and service ceiling (Gudmundsson, "General Aviation Aircraft Design",
                       ch. 3; Raymer ch. 5): the envelope and the design point with the lowest thrust or power
  weight_sizing        take-off mass from payload and mission: Raymer's empty-weight fraction regression (table 3.1,
                       W0 in lb) + mission-segment fuel fractions with Breguet cruise / loiter, iterated to
                       convergence; or a battery-electric aircraft (battery fraction from range, L/D, specific energy)
  tail_sizing          horizontal and vertical tail areas from tail volume coefficients (Raymer table 6.4)
  centre_of_gravity    mass items -> CG, CG in % of the MAC, inside / outside the given limits
  static_margin        neutral point from the wing and the tail (downwash 2·CLα_w/(π·AR)) and the static margin

Everything is a first estimate for study: the method and its assumptions are in each result.
"""

from __future__ import annotations

import itertools
import math
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.aeronautics import AeroError, check
from engine.domains.engineering.aeronautics.atmosphere import RHO0, density, state
from engine.domains.engineering.mechanics.units import G0, q, q_opt

LB = 0.45359237
# Raymer table 3.1: We/W0 = A · W0^C · Kvs (W0 in lb)
EMPTY_WEIGHT = {"sailplane": (0.86, -0.05), "powered_sailplane": (0.91, -0.05), "homebuilt_metal": (1.19, -0.09),
                "homebuilt_composite": (1.15, -0.09), "general_aviation_single": (2.36, -0.18),
                "general_aviation_twin": (1.51, -0.10), "agricultural": (0.74, -0.03),
                "twin_turboprop": (0.96, -0.05), "flying_boat": (1.09, -0.05), "jet_trainer": (1.59, -0.10),
                "jet_fighter": (2.34, -0.13), "military_cargo": (0.93, -0.07), "jet_transport": (1.02, -0.06)}
# Raymer table 6.4: horizontal and vertical tail volume coefficients
TAIL_VOLUME = {"sailplane": (0.50, 0.02), "homebuilt": (0.50, 0.04), "general_aviation_single": (0.70, 0.04),
               "general_aviation_twin": (0.80, 0.07), "agricultural": (0.50, 0.04), "twin_turboprop": (0.90, 0.08),
               "flying_boat": (0.70, 0.06), "jet_trainer": (0.70, 0.06), "jet_fighter": (0.40, 0.07),
               "military_cargo": (1.00, 0.08), "jet_transport": (1.00, 0.09)}
# Raymer table 3.2 (historical mission-segment weight fractions)
SEGMENT_FRACTIONS = {"warmup_takeoff": 0.970, "climb": 0.985, "landing": 0.995}


def _k(aspect_ratio: float | None, oswald: float | None, k: float | None) -> float:
    if k is not None:
        return float(k)
    if not aspect_ratio or not oswald:
        raise AeroError("give k, or aspect_ratio and oswald (e)")
    return 1 / (math.pi * float(aspect_ratio) * float(oswald))


def constraint_diagram(CD0: float, aspect_ratio: float | None = None, oswald: float | None = 0.8,
                       k: float | None = None, stall_speed: Any = None, CL_max: float | None = None,
                       takeoff_distance: Any = None, CL_takeoff: float = 0.5, CD_takeoff: float | None = None,
                       friction: float = 0.04, climb_rate: Any = None, climb_speed: Any = None,
                       cruise_speed: Any = None, cruise_altitude: Any = 0, turn_load_factor: float | None = None,
                       turn_speed: Any = None, turn_altitude: Any = 0, ceiling: Any = None,
                       ceiling_climb_rate: Any = "0.508 m/s", field_altitude: Any = 0,
                       propeller_efficiency: float | None = None, wing_loading_range: Sequence[Any] = ("200 Pa",
                                                                                                  "3000 Pa"),
                       points: int = 120) -> dict:
    """T/W vs W/S (thrust lapse not modelled: T/W at sea level static = at the condition). Optional P/W (W/N)."""
    kk = _k(aspect_ratio, oswald, k)
    lo, hi = (q(v, "stress", "wing_loading") for v in wing_loading_range)
    if not 0 < lo < hi:
        raise AeroError("wing_loading_range: two positive values, low < high ('200 Pa', '40 kgf/m2', '10 psf')")
    ws = np.linspace(lo, hi, max(20, min(int(points), 400)))
    rho_field = density(field_altitude)
    curves: dict[str, np.ndarray] = {}
    speeds: dict[str, float] = {}
    limits: dict[str, float] = {}
    if stall_speed is not None and CL_max:
        vs = q(stall_speed, "velocity", "stall_speed")
        limits["stall"] = 0.5 * rho_field * vs * vs * float(CL_max)
    if takeoff_distance is not None:
        sg = q(takeoff_distance, "length", "takeoff_distance")
        if not CL_max:
            raise AeroError("take-off constraint needs CL_max (lift-off at 1.1 Vstall)")
        v_lof = 1.1 * np.sqrt(2 * ws / (rho_field * float(CL_max)))
        qq = 0.5 * rho_field * (v_lof / math.sqrt(2)) ** 2
        cd_to = float(CD_takeoff) if CD_takeoff is not None else CD0 + kk * CL_takeoff ** 2
        curves["takeoff"] = v_lof ** 2 / (2 * G0 * sg) + qq * cd_to / ws + friction * (1 - qq * CL_takeoff / ws)
        speeds["takeoff"] = float(np.mean(v_lof / math.sqrt(2)))
    if climb_rate is not None:
        vv = q(climb_rate, "velocity", "climb_rate")
        if climb_speed is not None:
            v = np.full_like(ws, q(climb_speed, "velocity", "climb_speed"))
        else:
            v = np.sqrt(2 * ws / rho_field * math.sqrt(kk / (3 * CD0)))     # best rate of climb (props)
        qq = 0.5 * rho_field * v ** 2
        curves["climb"] = vv / v + qq * CD0 / ws + kk * ws / qq
        speeds["climb"] = float(np.mean(v))
    if cruise_speed is not None:
        v = q(cruise_speed, "velocity", "cruise_speed")
        rho = density(cruise_altitude)
        qq = 0.5 * rho * v * v
        curves["cruise"] = qq * CD0 / ws + kk * ws / qq
        speeds["cruise"] = v
    if turn_load_factor:
        v = q(turn_speed, "velocity", "turn_speed")
        rho = density(turn_altitude)
        qq = 0.5 * rho * v * v
        n = float(turn_load_factor)
        curves["turn"] = qq * (CD0 / ws + kk * (n / qq) ** 2 * ws)
        speeds["turn"] = v
    if ceiling is not None:
        rho = density(ceiling)
        vv = q(ceiling_climb_rate, "velocity", "ceiling_climb_rate")
        v = np.sqrt(2 * ws / rho * math.sqrt(kk / (3 * CD0)))
        curves["ceiling"] = vv / v + 4 * math.sqrt(kk * CD0 / 3)
        speeds["ceiling"] = float(np.mean(v))
    if not curves and not limits:
        raise AeroError("give at least one requirement: stall, takeoff_distance, climb_rate, cruise_speed, "
                        "turn_load_factor or ceiling")
    allowed = ws <= limits.get("stall", float("inf"))
    envelope = np.max(np.vstack(list(curves.values())), axis=0) if curves else np.zeros_like(ws)
    out: dict[str, Any] = {"k": kk, "CD0": CD0, "wing_loading_limits_Pa": limits,
                           "requirements": sorted(curves), "_ws": ws, "_curves": curves, "_envelope": envelope}
    if curves and allowed.any():
        index = int(np.argmin(np.where(allowed, envelope, np.inf)))
        tw = float(envelope[index])
        point = {"wing_loading_Pa": float(ws[index]), "wing_loading_kg_m2": float(ws[index] / G0),
                 "thrust_to_weight": tw, "driving_requirement": max(curves, key=lambda key: curves[key][index])}
        if propeller_efficiency:
            v_ref = max(speeds.values()) if speeds else 30.0
            point["power_to_weight_W_N"] = tw * v_ref / float(propeller_efficiency)
            point["power_to_weight_W_kg"] = point["power_to_weight_W_N"] * G0
            point["power_note"] = (f"P/W = T/W · V / ηp at the fastest constraint speed ({v_ref:.3g} m/s): a "
                                   "first estimate (each constraint has its own speed)")
        out["design_point"] = point
        cruise_q = 0.5 * density(cruise_altitude) * speeds["cruise"] ** 2 if "cruise" in curves else None
        if cruise_q and lo < cruise_q * math.sqrt(CD0 / kk) < hi:
            out["check"] = check("analytic minimum of the cruise curve T/W = 2·√(k·CD0) at W/S = q·√(CD0/k)",
                                 float(curves["cruise"].min()), 2 * math.sqrt(kk * CD0), rel_tol=0.01)
        else:
            out["check"] = check("the envelope at the design point equals the driving requirement",
                                 tw, float(curves[point["driving_requirement"]][index]), rel_tol=1e-9)
    elif curves:
        out["warning"] = "no wing loading in the range satisfies the stall limit: widen wing_loading_range"
    out["method"] = "Gudmundsson ch. 3 constraint equations; T/W referred to the condition, no thrust lapse"
    out["table"] = [{"W_S_Pa": float(ws[i]), **{key: float(c[i]) for key, c in curves.items()}}
                    for i in range(0, len(ws), max(1, len(ws) // 12))]
    return out


def weight_sizing(payload: Any, crew: Any = "0 kg", aircraft_type: str = "general_aviation_single",
                  range: Any = None, endurance: Any = None, cruise_speed: Any = None, L_D: float = 10.0,
                  sfc: Any = None, bsfc: Any = None, propeller_efficiency: float = 0.8, reserve_fuel: float = 0.06,
                  kvs: float = 1.0, electric: bool = False, battery_specific_energy: Any = "200 Wh/kg",
                  powertrain_efficiency: float = 0.7, battery_reserve: float = 0.2,
                  empty_fraction: float | None = None, guess: Any = None) -> dict:
    """
    Fuel: give sfc (jets, '0.5 lb/(lbf·h)') or bsfc (propellers, '250 g/kWh') with range / endurance; electric=true
    uses the battery fraction R·g/(e*·η·L/D). empty_fraction overrides Raymer's regression (e.g. for drones).
    """
    w_fixed = q(payload, "mass", "payload") + q(crew, "mass", "crew")
    if aircraft_type not in EMPTY_WEIGHT and empty_fraction is None:
        raise AeroError(f"aircraft_type: one of {', '.join(EMPTY_WEIGHT)} (or give empty_fraction)")
    a, c = EMPTY_WEIGHT.get(aircraft_type, (None, None))
    r = q_opt(range, "length", "range")
    e_time = q_opt(endurance, "time", "endurance")
    segments: list[dict] = []
    if electric:
        e_star = q(battery_specific_energy, "specific_energy", "battery_specific_energy")
        if r is None and e_time is None:
            raise AeroError("electric sizing needs range (or endurance with cruise_speed)")
        dist = r if r is not None else e_time * q(cruise_speed, "velocity", "cruise_speed")
        battery_fraction = dist * G0 / (e_star * float(powertrain_efficiency) * float(L_D)) / (1 - battery_reserve)
        fuel_fraction = battery_fraction
        segments.append({"segment": "battery", "fraction_of_W0": battery_fraction,
                         "note": f"R·g/(e*·η·L/D), {battery_reserve:.0%} of the energy kept in reserve"})
    else:
        mff = 1.0
        for name, value in SEGMENT_FRACTIONS.items():
            if name != "landing":
                mff *= value
                segments.append({"segment": name, "fraction": value})
        if r is not None:
            v = q(cruise_speed, "velocity", "cruise_speed") if cruise_speed is not None else None
            if sfc is not None:
                ct = q(sfc, "tsfc", "sfc")
                if v is None:
                    raise AeroError("jet cruise needs cruise_speed")
                cruise = math.exp(-r * ct / (v * float(L_D)))
            elif bsfc is not None:
                cbar = q(bsfc, "bsfc", "bsfc") * G0
                cruise = math.exp(-r * cbar / (float(propeller_efficiency) * float(L_D)))
            else:
                raise AeroError("give sfc (jet) or bsfc (propeller)")
            mff *= cruise
            segments.append({"segment": "cruise (Breguet)", "fraction": cruise})
        if e_time is not None:
            if sfc is not None:
                loiter = math.exp(-e_time * q(sfc, "tsfc", "sfc") / float(L_D))
            elif bsfc is not None:
                v = q(cruise_speed, "velocity", "cruise_speed")
                cbar = q(bsfc, "bsfc", "bsfc") * G0
                loiter = math.exp(-e_time * v * cbar / (float(propeller_efficiency) * float(L_D)))
            else:
                raise AeroError("give sfc (jet) or bsfc (propeller)")
            mff *= loiter
            segments.append({"segment": "loiter (Breguet endurance)", "fraction": loiter})
        mff *= SEGMENT_FRACTIONS["landing"]
        segments.append({"segment": "landing", "fraction": SEGMENT_FRACTIONS["landing"]})
        fuel_fraction = (1 + reserve_fuel) * (1 - mff)
    w0 = q(guess, "mass", "guess") if guess is not None else w_fixed * 5
    history = []
    for _ in itertools.repeat(None, 200):          # 'range' is the mission range here
        empty = float(empty_fraction) if empty_fraction is not None else a * (w0 / LB) ** c * kvs
        remaining = 1 - empty - fuel_fraction
        if remaining <= 0.02:
            raise AeroError(f"no feasible aircraft: empty {empty:.2f} + fuel/battery {fuel_fraction:.2f} of the "
                            "take-off mass leave nothing for the payload (shorter mission, better L/D or sfc)")
        new = w_fixed / remaining
        history.append(new)
        if abs(new - w0) < 1e-6 * new:
            w0 = new
            break
        w0 = new
    empty = float(empty_fraction) if empty_fraction is not None else a * (w0 / LB) ** c * kvs
    out = {"takeoff_mass_kg": w0, "empty_mass_kg": empty * w0, "empty_fraction": empty,
           ("battery_mass_kg" if electric else "fuel_mass_kg"): fuel_fraction * w0,
           ("battery_fraction" if electric else "fuel_fraction"): fuel_fraction, "payload_and_crew_kg": w_fixed,
           "segments": segments, "iterations": len(history),
           "method": ("Raymer ch. 3: We/W0 = A·W0^C·Kvs (table 3.1, W0 in lb) + mission fuel fractions" if not electric
                      else "battery-electric sizing: Wb/W0 = R·g/(e*·η·L/D) (no mass change in flight)")
           + ("; empty fraction given" if empty_fraction is not None else "")}
    out["check"] = check("mass balance W0 = payload + empty + fuel/battery", w0,
                         w_fixed + empty * w0 + fuel_fraction * w0, rel_tol=1e-6)
    return out


def tail_sizing(wing_area: Any, mac: Any, span: Any, h_tail_arm: Any, v_tail_arm: Any = None,
                aircraft_type: str = "general_aviation_single", h_volume: float | None = None,
                v_volume: float | None = None) -> dict:
    s = q(wing_area, "area", "wing_area")
    c = q(mac, "length", "mac")
    b = q(span, "length", "span")
    lh = q(h_tail_arm, "length", "h_tail_arm")
    lv = q(v_tail_arm, "length", "v_tail_arm") if v_tail_arm is not None else lh
    if aircraft_type not in TAIL_VOLUME and (h_volume is None or v_volume is None):
        raise AeroError(f"aircraft_type: one of {', '.join(TAIL_VOLUME)} (or give h_volume and v_volume)")
    vh, vv = TAIL_VOLUME.get(aircraft_type, (None, None))
    vh = float(h_volume) if h_volume is not None else vh
    vv = float(v_volume) if v_volume is not None else vv
    sh, sv = vh * s * c / lh, vv * s * b / lv
    return {"horizontal_tail_area_m2": sh, "vertical_tail_area_m2": sv, "h_volume_coefficient": vh,
            "v_volume_coefficient": vv, "h_tail_area_ratio": sh / s, "v_tail_area_ratio": sv / s,
            "method": "tail volume coefficients VH = Sh·lh/(S·c), VV = Sv·lv/(S·b) (Raymer table 6.4)",
            "note": "arms from the wing's quarter-MAC to the tails' quarter-MAC; verify with the static margin"}


def centre_of_gravity(items: Sequence[dict], mac_le: Any = None, mac: Any = None,
                      limits_percent_mac: Sequence[float] | None = None) -> dict:
    """items [{name, mass, x, (y, z)}] with x from the same datum."""
    if not items:
        raise AeroError("give the mass items [{name, mass, x}]")
    masses = np.array([q(item["mass"], "mass", item.get("name", "mass")) for item in items])
    xs = np.array([q(item.get("x", 0), "length", f"x of {item.get('name', 'item')}") for item in items])
    zs = np.array([q(item.get("z", 0), "length", "z") for item in items])
    total = float(masses.sum())
    if total <= 0:
        raise AeroError("the total mass must be positive")
    xcg = float(np.dot(masses, xs) / total)
    out: dict[str, Any] = {"total_mass_kg": total, "x_cg_m": xcg, "z_cg_m": float(np.dot(masses, zs) / total),
                           "moment_kg_m": float(np.dot(masses, xs))}
    if mac_le is not None and mac is not None:
        le, c = q(mac_le, "length", "mac_le"), q(mac, "length", "mac")
        pct = (xcg - le) / c * 100
        out["cg_percent_mac"] = pct
        if limits_percent_mac:
            lo, hi = (float(v) for v in limits_percent_mac)
            out["within_limits"] = lo <= pct <= hi
            if not out["within_limits"]:
                out["warning"] = f"CG at {pct:.1f} % MAC is OUTSIDE the limits {lo:g}..{hi:g} % MAC"
    out["check"] = check("moment sum about the CG is zero", float(np.dot(masses, xs - xcg)), 0.0, abs_tol=1e-6 * total)
    return out


def static_margin(wing_area: Any, mac: Any, aspect_ratio: float, x_cg: Any, x_ac_wing: Any, tail_area: Any,
                  x_ac_tail: Any, wing_lift_slope: float | None = None, tail_lift_slope: float | None = None,
                  tail_aspect_ratio: float | None = None, tail_efficiency: float = 0.9,
                  downwash_gradient: float | None = None, x_mac_le: Any = 0) -> dict:
    """Neutral point of a wing + horizontal tail (x positive aft, one datum); fuselage effects not included."""
    from engine.domains.engineering.aeronautics.wings import helmbold_slope

    s, c = q(wing_area, "area", "wing_area"), q(mac, "length", "mac")
    sh = q(tail_area, "area", "tail_area")
    xcg, xw, xt = (q(v, "length", name) for v, name in ((x_cg, "x_cg"), (x_ac_wing, "x_ac_wing"),
                                                         (x_ac_tail, "x_ac_tail")))
    le = q(x_mac_le, "length", "x_mac_le")
    aw = float(wing_lift_slope) if wing_lift_slope else helmbold_slope(float(aspect_ratio))
    at = float(tail_lift_slope) if tail_lift_slope else helmbold_slope(float(tail_aspect_ratio or 4.0))
    de = float(downwash_gradient) if downwash_gradient is not None else 2 * aw / (math.pi * float(aspect_ratio))
    ratio = float(tail_efficiency) * sh / s * at / aw * (1 - de)
    x_np = (xw + ratio * xt) / (1 + ratio)
    margin = (x_np - xcg) / c
    out = {"neutral_point_x_m": x_np, "neutral_point_percent_mac": (x_np - le) / c * 100,
           "cg_percent_mac": (xcg - le) / c * 100, "static_margin_percent_mac": margin * 100,
           "wing_lift_slope_per_rad": aw, "tail_lift_slope_per_rad": at, "downwash_gradient": de,
           "Cm_alpha_per_rad": -aw * (1 + ratio) * margin,
           "method": "x_np = (x_w + r·x_t)/(1 + r), r = ηt·(St/S)·(at/aw)·(1 - dε/dα); Cmα = -CLα,total·SM"}
    # independent check: the pitching-moment slope about the neutral point vanishes
    moment_np = aw * (xw - x_np) + float(tail_efficiency) * sh / s * at * (1 - de) * (xt - x_np)
    out["check"] = check("dCm/dα about the neutral point = 0", moment_np, 0.0, abs_tol=1e-9)
    if margin < 0:
        out["warning"] = "NEGATIVE static margin: statically UNSTABLE in pitch (move the CG forward or enlarge the tail)"
    elif margin < 0.05:
        out["warning"] = "static margin below 5 % MAC: very light stability, check with the fuselage effect included"
    elif margin > 0.35:
        out["warning"] = "static margin above 35 % MAC: very nose-heavy, large elevator forces to flare"
    return out


def lift_coefficient_needed(mass: Any, area: Any, speed: Any, altitude: Any = 0) -> dict:
    """Lift coefficient for level flight (shared by performance and design questions)."""
    m, s, v = q(mass, "mass", "mass"), q(area, "area", "area"), q(speed, "velocity", "speed")
    rho = density(altitude)
    cl = 2 * m * G0 / (rho * v * v * s)
    return {"CL": cl, "density_kg_m3": rho, "sigma": rho / RHO0, "dynamic_pressure_Pa": 0.5 * rho * v * v,
            "speed_of_sound_m_s": state(q(altitude, "length", "altitude"))["a"]}
