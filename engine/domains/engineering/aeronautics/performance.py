"""
Aircraft performance with a parabolic drag polar CD = CD0 + k·CL² (k = 1/(π·AR·e)), ISA densities.

  drag_polar      best L/D and its speed, minimum power speed, stall speed
  level_flight    CL, drag, power required (and available) over a speed range: the power curve
  range_endurance Breguet range / endurance for jets (TSFC) and propellers (BSFC), battery-electric range and
                  endurance (check: the fuel burn integrated step by step)
  takeoff         ground roll integrated in time with thrust, drag and rolling friction (check: the closed form with
                  constant thrust); landing: ground roll with braking
  climb           rate and angle of climb vs speed (Vy, Vx), and the service / absolute ceilings with the engine
                  lapse (piston Gagg-Ferrar, turbofan σ^0.7, electric none)
  glide           best glide ratio, distance from a height, minimum sink
  turn            radius, rate, load factor and stall speed in a level turn
  vn_diagram      the classic FAR / CS-23 manoeuvring and gust envelope (Pratt gust formula)
  wing_beam       the half wing as a cantilever loaded by an elliptic lift distribution at a load factor (the beam
                  solver of engine.domains.engineering.mechanics; check: the closed-form root bending moment)
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.core.checks import unverified_check
from engine.domains.engineering.aeronautics import AeroError, check
from engine.domains.engineering.aeronautics.atmosphere import RHO0, density, standard
from engine.domains.engineering.mechanics.units import G0, q, q_opt

KT = 1852 / 3600
FT = 0.3048
LB = 0.45359237


def _polar(CD0: float, k: float | None, aspect_ratio: float | None, oswald: float | None,
           default_k: float | None = None) -> tuple[float, float]:
    if CD0 is None or float(CD0) <= 0:
        raise AeroError("CD0 must be positive")
    if k is None and not aspect_ratio and default_k is not None:
        return float(CD0), default_k
    if k is None:
        if not aspect_ratio or not oswald:
            raise AeroError("give k, or aspect_ratio and oswald (e)")
        k = 1 / (math.pi * float(aspect_ratio) * float(oswald))
    return float(CD0), float(k)


def drag_polar(mass: Any, area: Any, CD0: float, k: float | None = None, aspect_ratio: float | None = None,
               oswald: float | None = 0.8, CL_max: float | None = None, altitude: Any = 0) -> dict:
    cd0, kk = _polar(CD0, k, aspect_ratio, oswald)
    w, s, rho = q(mass, "mass", "mass") * G0, q(area, "area", "area"), density(altitude)
    cl_md = math.sqrt(cd0 / kk)
    cl_mp = math.sqrt(3 * cd0 / kk)
    out = {"L_D_max": 1 / (2 * math.sqrt(kk * cd0)), "CL_best_L_D": cl_md,
           "V_best_L_D_m_s": math.sqrt(2 * w / (rho * s * cl_md)), "CL_min_power": cl_mp,
           "V_min_power_m_s": math.sqrt(2 * w / (rho * s * cl_mp)), "L_D_at_min_power": cl_mp / (4 * cd0),
           "max_CL32_CD": cl_mp ** 1.5 / (4 * cd0), "k": kk, "density_kg_m3": rho}
    out["V_best_L_D_kt"] = out["V_best_L_D_m_s"] / KT
    out["V_min_power_kt"] = out["V_min_power_m_s"] / KT
    out["check"] = check("V_min_power = V_best_L_D / 3^(1/4)", out["V_min_power_m_s"],
                         out["V_best_L_D_m_s"] / 3 ** 0.25, rel_tol=1e-9)
    if CL_max:
        vs = math.sqrt(2 * w / (rho * s * float(CL_max)))
        out.update({"V_stall_m_s": vs, "V_stall_kt": vs / KT})
        if out["V_min_power_m_s"] < 1.1 * vs:
            out["note"] = "the minimum-power speed is close to the stall: fly faster in practice"
    return out


def level_flight(mass: Any, area: Any, CD0: float, k: float | None = None, aspect_ratio: float | None = None,
                 oswald: float | None = 0.8, altitude: Any = 0, speed: Any = None,
                 speed_range: Sequence[Any] | None = None, power_available: Any = None,
                 propeller_efficiency: float = 0.8, thrust_available: Any = None, CL_max: float | None = None,
                 points: int = 60) -> dict:
    cd0, kk = _polar(CD0, k, aspect_ratio, oswald)
    w, s, rho = q(mass, "mass", "mass") * G0, q(area, "area", "area"), density(altitude)

    def at(v):
        cl = 2 * w / (rho * v * v * s)
        drag = 0.5 * rho * v * v * s * (cd0 + kk * cl * cl)
        return cl, drag, drag * v

    out: dict[str, Any] = {"density_kg_m3": rho}
    if speed is not None:
        v = q(speed, "velocity", "speed")
        cl, drag, power = at(v)
        out.update({"speed_m_s": v, "CL": cl, "CD": cd0 + kk * cl * cl, "L_D": cl / (cd0 + kk * cl * cl),
                    "drag_N": drag, "power_required_W": power,
                    "shaft_power_required_W": power / float(propeller_efficiency)})
        if CL_max and cl > float(CL_max):
            out["warning"] = f"CL {cl:.2f} above CL_max {CL_max}: below the stall speed"
    lo, hi = (q(v, "velocity", "speed_range") for v in (speed_range or ("15 m/s", "90 m/s")))
    vs = np.linspace(max(lo, 1.0), hi, max(10, min(int(points), 300)))
    cls, drags, powers = (np.array(values) for values in zip(*(at(v) for v in vs)))
    out["_v"], out["_power"], out["_drag"] = vs, powers, drags
    pa = q_opt(power_available, "power", "power_available")
    ta = q_opt(thrust_available, "force", "thrust_available")
    if pa is not None or ta is not None:
        available = (np.full_like(vs, pa * float(propeller_efficiency)) if pa is not None else ta * vs)
        out["_available"] = available
        excess = available - powers
        flyable = excess >= 0
        if CL_max:
            flyable &= cls <= float(CL_max)
        if flyable.any():
            out["max_level_speed_m_s"] = float(vs[flyable].max())
            out["min_level_speed_m_s"] = float(vs[flyable].min())
            out["max_level_speed_kt"] = out["max_level_speed_m_s"] / KT
        else:
            out["warning"] = "no level flight possible in this speed range with the available power / thrust"
    out["table"] = [{"V_m_s": float(v), "V_kt": float(v / KT), "CL": float(c), "drag_N": float(d),
                     "power_required_kW": float(p / 1e3)} for v, c, d, p in
                    list(zip(vs, cls, drags, powers))[::max(1, len(vs) // 12)]]
    return out


def range_endurance(mass_start: Any, mass_end: Any = None, fuel: Any = None, L_D: float | None = None,
                    speed: Any = None, sfc: Any = None, bsfc: Any = None, propeller_efficiency: float = 0.8,
                    CL: float | None = None, CD: float | None = None, area: Any = None, altitude: Any = 0,
                    battery_energy: Any = None, usable_fraction: float = 0.8, powertrain_efficiency: float = 0.7,
                    power: Any = None) -> dict:
    """
    Jets: sfc (TSFC) + L_D + speed. Propellers: bsfc + propeller_efficiency + L_D (range) and CL, CD, area,
    altitude (endurance). Electric: battery_energy ('500 Wh') + L_D (range) or power (endurance).
    """
    w1 = q(mass_start, "mass", "mass_start") * G0
    if battery_energy is not None:
        energy = q(battery_energy, "energy", "battery_energy") * float(usable_fraction)
        out: dict[str, Any] = {"usable_energy_Wh": energy / 3600, "kind": "battery-electric (mass constant)"}
        if L_D:
            out["range_km"] = energy * float(powertrain_efficiency) * float(L_D) / w1 / 1e3
        p = q_opt(power, "power", "power")
        if p:
            out["endurance_min"] = energy / p / 60
            out["power_note"] = "power = electrical power drawn from the battery"
        if L_D and speed is not None:
            v = q(speed, "velocity", "speed")
            needed = w1 * v / (float(L_D) * float(powertrain_efficiency))
            out["electrical_power_for_L_D_and_speed_W"] = needed
            out["check"] = check("range = (usable energy / power needed) · speed", out["range_km"],
                                 energy / needed * v / 1e3, rel_tol=1e-6)
            if p and abs(needed - p) > 0.25 * p:
                out["warning"] = (f"the given power ({p:.0f} W) and the power implied by L/D and speed "
                                  f"({needed:.0f} W) differ: one of the inputs is inconsistent")
        if "range_km" not in out and "endurance_min" not in out:
            raise AeroError("electric: give L_D (range) and / or power (endurance)")
        return out
    if mass_end is not None:
        w2 = q(mass_end, "mass", "mass_end") * G0
    elif fuel is not None:
        w2 = w1 - q(fuel, "mass", "fuel") * G0
    else:
        raise AeroError("give mass_end or fuel")
    if not 0 < w2 < w1:
        raise AeroError("the final mass must be positive and below the initial mass")
    ratio = math.log(w1 / w2)
    out = {"fuel_kg": (w1 - w2) / G0, "fuel_fraction": 1 - w2 / w1}
    if sfc is not None:
        ct = q(sfc, "tsfc", "sfc")
        if not L_D:
            raise AeroError("jets: give L_D")
        out["endurance_h"] = float(L_D) / ct * ratio / 3600
        if speed is not None:
            v = q(speed, "velocity", "speed")
            out["range_km"] = v / ct * float(L_D) * ratio / 1e3
            # check: fuel burn integrated in 2000 steps at constant L/D and speed
            w, x, dt = w1, 0.0, out["endurance_h"] * 3600 / 2000
            for _ in range(2000):
                w -= ct * w / float(L_D) * dt
                x += v * dt
            out["check"] = check("fuel burn integrated step by step", out["range_km"], x / 1e3, rel_tol=0.01)
        out["method"] = "Breguet (jet): R = (V/ct)(L/D) ln(Wi/Wf), E = (1/ct)(L/D) ln(Wi/Wf); constant L/D and speed"
    elif bsfc is not None:
        c = q(bsfc, "bsfc", "bsfc") * G0                         # 1/m (weight of fuel per unit of shaft energy)
        eta = float(propeller_efficiency)
        if L_D:
            out["range_km"] = eta / c * float(L_D) * ratio / 1e3
        if CL and CD and area is not None:
            s, rho = q(area, "area", "area"), density(altitude)
            out["endurance_h"] = (eta / c * float(CL) ** 1.5 / float(CD) * math.sqrt(2 * rho * s)
                                  * (w2 ** -0.5 - w1 ** -0.5) / 3600)
        if "range_km" not in out and "endurance_h" not in out:
            raise AeroError("propellers: give L_D (range) and / or CL, CD, area (endurance)")
        if "range_km" in out:
            w, x, steps = w1, 0.0, 2000
            dw = (w1 - w2) / steps
            for _ in range(steps):
                wm = w - dw / 2
                x += eta * float(L_D) / c * dw / wm
                w -= dw
            out["check"] = check("fuel burn integrated step by step", out["range_km"], x / 1e3, rel_tol=0.01)
        out["method"] = ("Breguet (propeller): R = (ηp/c)(L/D) ln(Wi/Wf); E = (ηp/c)(CL^1.5/CD)√(2ρS)(Wf^-½ - Wi^-½)"
                         "; c = BSFC·g")
    else:
        raise AeroError("give sfc (jet), bsfc (propeller) or battery_energy (electric)")
    out["note"] = "no climb, descent, wind or reserves: subtract them for a real flight plan"
    return out


def _thrust_at(v: float, static_thrust: float, thrust_at_liftoff: float | None, v_lof: float) -> float:
    if thrust_at_liftoff is None:
        return static_thrust
    return static_thrust + (thrust_at_liftoff - static_thrust) * min(v / v_lof, 1.0)


def takeoff(mass: Any, area: Any, CL_max: float, thrust: Any = None, power: Any = None,
            propeller_efficiency: float = 0.7, thrust_at_liftoff: Any = None, CD0: float = 0.03,
            k: float | None = None, aspect_ratio: float | None = None, oswald: float | None = 0.8,
            CL_ground: float = 0.4, friction: float = 0.04, altitude: Any = 0, delta_T: Any = None,
            headwind: Any = "0 m/s", liftoff_factor: float = 1.1, slope: float = 0.0) -> dict:
    """Ground roll to lift-off at liftoff_factor·Vstall (power: thrust = ηp·P/V, capped at the static thrust)."""
    cd0, kk = _polar(CD0, k, aspect_ratio, oswald, default_k=0.045)
    w, s = q(mass, "mass", "mass") * G0, q(area, "area", "area")
    rho = density(altitude, delta_T)
    vs = math.sqrt(2 * w / (rho * s * float(CL_max)))
    v_lof = float(liftoff_factor) * vs
    wind = q(headwind, "velocity", "headwind")
    cd_g = cd0 + kk * CL_ground ** 2
    if thrust is not None:
        t0 = q(thrust, "force", "thrust")
        t1 = q_opt(thrust_at_liftoff, "force", "thrust_at_liftoff")

        def thrust_of(v):
            return _thrust_at(v, t0, t1, v_lof)
    elif power is not None:
        p = q(power, "power", "power") * float(propeller_efficiency)
        static = p / max(0.2 * v_lof, 1.0)                     # ηp·P/V is capped at low speed

        def thrust_of(v):
            return min(static, p / max(v, 1e-6))
    else:
        raise AeroError("give thrust (N) or power (shaft power, with propeller_efficiency)")
    # integrate in time on the airspeed; the ground distance uses the ground speed (airspeed - headwind)
    dt, t, v_air, x = 0.01, 0.0, max(wind, 0.0), 0.0
    while v_air < v_lof:
        a = G0 / w * (thrust_of(v_air) - 0.5 * rho * v_air ** 2 * s * cd_g
                      - friction * (w - 0.5 * rho * v_air ** 2 * s * CL_ground)) - G0 * float(slope)
        if a <= 0:
            raise AeroError(f"no acceleration at {v_air:.1f} m/s: thrust too low for this take-off")
        x += max(v_air - wind, 0.0) * dt + 0.5 * a * dt * dt
        v_air += a * dt
        t += dt
        if t > 600:
            raise AeroError("take-off longer than 10 minutes: check the inputs")
    out = {"ground_roll_m": x, "ground_roll_ft": x / FT, "time_s": t, "liftoff_speed_m_s": v_lof,
           "liftoff_speed_kt": v_lof / KT, "stall_speed_m_s": vs, "density_kg_m3": rho,
           "note": "ground roll only (rotation and the climb to 15 m / 50 ft add typically 30-60 %); hard dry "
                   "surface friction 0.04, grass 0.08-0.10"}
    if thrust is not None and thrust_at_liftoff is None and not wind and not slope:
        ka = rho / (2 * w / s) * (friction * CL_ground - cd_g)
        kt = q(thrust, "force", "thrust") / w - friction
        closed = 1 / (2 * G0 * ka) * math.log(1 + ka / kt * v_lof ** 2)
        out["check"] = check("closed form s = ln(1 + K_A·V²/K_T)/(2g·K_A) (Anderson)", x, closed, rel_tol=0.01)
    return out


def landing(mass: Any, area: Any, CL_max: float, CD0: float = 0.05, k: float | None = None,
            aspect_ratio: float | None = None, oswald: float | None = 0.8, CL_ground: float = 0.3,
            braking: float = 0.4, reverse_thrust: Any = "0 N", altitude: Any = 0, delta_T: Any = None,
            headwind: Any = "0 m/s", touchdown_factor: float = 1.15) -> dict:
    cd0, kk = _polar(CD0, k, aspect_ratio, oswald, default_k=0.045)
    w, s = q(mass, "mass", "mass") * G0, q(area, "area", "area")
    rho = density(altitude, delta_T)
    vs = math.sqrt(2 * w / (rho * s * float(CL_max)))
    v_td = float(touchdown_factor) * vs
    wind = q(headwind, "velocity", "headwind")
    rev = q(reverse_thrust, "force", "reverse_thrust")
    cd_g = cd0 + kk * CL_ground ** 2
    if braking <= 0 and rev <= 0:
        raise AeroError("give a positive braking coefficient (or reverse thrust): with drag alone the roll never ends")
    dt, v, x, t = 0.01, v_td, 0.0, 0.0
    while v > wind:
        decel = G0 / w * (rev + 0.5 * rho * v * v * s * cd_g + braking * (w - 0.5 * rho * v * v * s * CL_ground))
        if decel <= 0:
            raise AeroError(f"no deceleration at {v:.1f} m/s: the ground lift exceeds the weight (check CL_ground)")
        x += max(v - wind, 0.0) * dt
        v -= decel * dt
        t += dt
        if t > 600:
            raise AeroError("landing roll longer than 10 minutes: check the inputs")
    out = {"ground_roll_m": x, "ground_roll_ft": x / FT, "time_s": t, "touchdown_speed_m_s": v_td,
           "touchdown_speed_kt": v_td / KT, "stall_speed_m_s": vs, "density_kg_m3": rho,
           "note": "ground roll only, no free-roll delay; the flare from 15 m / 50 ft adds to it; the flight "
                   "manual's figures (with their factors) rule"}
    if not wind:
        # V dV/dx = -g (K_T + K_A V²): x = ln(1 + K_A·V²/K_T) / (2g·K_A)
        ka = rho / (2 * w / s) * (cd_g - braking * CL_ground)
        kt = rev / w + braking
        closed = (math.log(1 + ka * v_td ** 2 / kt) / (2 * G0 * ka)) if abs(ka) > 1e-12 else v_td ** 2 / (2 * G0 * kt)
        out["check"] = check("closed form with constant coefficients (Anderson)", x, closed, rel_tol=0.02)
    return out


def _lapse(engine: str, sigma: float) -> float:
    if engine == "piston":
        return max(sigma - (1 - sigma) / 7.55, 0.0)             # Gagg-Ferrar
    if engine == "turbofan":
        return sigma ** 0.7
    if engine == "turbojet":
        return sigma
    if engine == "electric":
        return 1.0
    raise AeroError("engine: piston, turbofan, turbojet or electric")


def climb(mass: Any, area: Any, CD0: float, k: float | None = None, aspect_ratio: float | None = None,
          oswald: float | None = 0.8, power: Any = None, thrust: Any = None, propeller_efficiency: float = 0.8,
          engine: str = "piston", altitude: Any = 0, CL_max: float | None = None, points: int = 200) -> dict:
    """Rate of climb vs speed at an altitude, the best-rate and best-angle speeds, and the ceilings."""
    cd0, kk = _polar(CD0, k, aspect_ratio, oswald)
    w, s = q(mass, "mass", "mass") * G0, q(area, "area", "area")
    p0 = q_opt(power, "power", "power")
    t0 = q_opt(thrust, "force", "thrust")
    if p0 is None and t0 is None:
        raise AeroError("give power (shaft, with propeller_efficiency) or thrust")
    assumed_cl = CL_max is None
    CL_max = 1.4 if assumed_cl else CL_max

    def best(h: float) -> tuple[float, float, float, float, np.ndarray, np.ndarray]:
        t_std, p_std = standard(h)
        rho = p_std / (287.05287 * t_std)
        lapse = _lapse(engine, rho / RHO0)
        v_min = math.sqrt(2 * w / (rho * s * float(CL_max)))
        vs = np.linspace(max(v_min, 1.0), 4 * math.sqrt(2 * w / (rho * s * math.sqrt(cd0 / kk))), int(points))
        cl = 2 * w / (rho * vs ** 2 * s)
        p_req = 0.5 * rho * vs ** 3 * s * (cd0 + kk * cl ** 2)
        p_av = (np.full_like(vs, p0 * lapse * float(propeller_efficiency)) if p0 is not None else t0 * lapse * vs)
        roc = (p_av - p_req) / w
        i = int(np.argmax(roc))
        gamma = np.arcsin(np.clip(roc / vs, -1, 1))
        j = int(np.argmax(gamma))
        return float(roc[i]), float(vs[i]), float(vs[j]), float(np.degrees(gamma[j])), vs, roc

    h = q(altitude, "length", "altitude")
    roc, vy, vx, angle, vs, rocs = best(h)
    out: dict[str, Any] = {"altitude_m": h, "max_rate_of_climb_m_s": roc, "max_rate_of_climb_ft_min": roc / FT * 60,
                           "Vy_m_s": vy, "Vy_kt": vy / KT, "Vx_m_s": vx, "Vx_kt": vx / KT,
                           "max_climb_angle_deg": angle, "engine_lapse": engine, "_v": vs, "_roc": rocs}

    def ceiling(target: float) -> float | None:
        if best(0.0)[0] < target:
            return None
        lo, hi = 0.0, 30_000.0
        if best(hi)[0] >= target:
            return hi
        for _ in range(40):
            mid = (lo + hi) / 2
            if best(mid)[0] >= target:
                lo = mid
            else:
                hi = mid
        return lo

    service = ceiling(0.508)                                      # 100 ft/min
    absolute = ceiling(1e-3)
    out.update({"service_ceiling_m": service, "service_ceiling_ft": service / FT if service is not None else None,
                "absolute_ceiling_m": absolute})
    if p0 is not None and engine == "electric":
        # check: with constant power the best rate of climb is at the minimum-power speed
        rho = density(altitude)
        v_mp = math.sqrt(2 * w / (rho * s * math.sqrt(3 * cd0 / kk)))
        if v_mp > math.sqrt(2 * w / (rho * s * float(CL_max))):
            out["check"] = check("constant power: Vy = minimum-power speed", vy, v_mp, rel_tol=0.03)
    out["note"] = ("steady climb, small angles in the power balance; piston lapse Gagg-Ferrar (no turbo), turbofan "
                   "thrust ∝ σ^0.7, electric no lapse (propeller and cooling losses at altitude are not modelled: "
                   "ceilings far above a few km are model artefacts)")
    if assumed_cl:
        out["note"] += "; CL_max 1.4 assumed (give CL_max)"
    if roc <= 0:
        out["warning"] = "no climb possible at this altitude and mass"
    elif angle > 20:
        out["warning"] = "climb angle above 20°: the small-angle power balance overestimates it (steep climb)"
    return out


def glide(mass: Any, area: Any, CD0: float, k: float | None = None, aspect_ratio: float | None = None,
          oswald: float | None = 0.8, height: Any = None, altitude: Any = 0, headwind: Any = "0 m/s") -> dict:
    cd0, kk = _polar(CD0, k, aspect_ratio, oswald)
    w, s, rho = q(mass, "mass", "mass") * G0, q(area, "area", "area"), density(altitude)
    ld = 1 / (2 * math.sqrt(kk * cd0))
    cl_bg = math.sqrt(cd0 / kk)
    v_bg = math.sqrt(2 * w / (rho * s * cl_bg))
    cl_ms = math.sqrt(3 * cd0 / kk)
    v_ms = math.sqrt(2 * w / (rho * s * cl_ms))
    sink = v_ms * (cd0 + kk * cl_ms ** 2) / cl_ms
    out = {"best_glide_ratio": ld, "best_glide_speed_m_s": v_bg, "best_glide_speed_kt": v_bg / KT,
           "min_sink_speed_m_s": v_ms, "min_sink_rate_m_s": sink, "sink_at_best_glide_m_s": v_bg / ld}
    if height is not None:
        hgt = q(height, "length", "height")
        wind = q(headwind, "velocity", "headwind")
        out["still_air_distance_km"] = hgt * ld / 1e3
        out["time_at_min_sink_min"] = hgt / sink / 60
        if wind:
            out["distance_with_wind_km"] = hgt * ld * (v_bg - wind) / v_bg / 1e3
            out["note"] = "in a headwind fly faster than the still-air best glide speed (speed-to-fly)"
    # V·CD/CL at the best-glide CL is V/(L/D) by definition: not a verification
    out["check"] = unverified_check("parabolic drag polar closed forms; no second method")
    return out


def turn(speed: Any, bank_deg: float | None = None, load_factor: float | None = None, stall_speed: Any = None) -> dict:
    v = q(speed, "velocity", "speed")
    if bank_deg is not None:
        phi = math.radians(float(bank_deg))
        n = 1 / math.cos(phi)
    elif load_factor:
        n = float(load_factor)
        if n < 1:
            raise AeroError("a level turn needs a load factor >= 1")
        phi = math.acos(1 / n)
    else:
        raise AeroError("give bank_deg or load_factor")
    radius = v * v / (G0 * math.tan(phi)) if phi else float("inf")
    rate = math.degrees(G0 * math.tan(phi) / v)
    out = {"bank_deg": math.degrees(phi), "load_factor": n, "radius_m": radius, "turn_rate_deg_s": rate,
           "time_360_s": 360 / rate if rate else None,
           "check": check("radius = V/ω", radius, v / math.radians(rate), rel_tol=1e-9) if rate else None}
    if stall_speed is not None:
        vs = q(stall_speed, "velocity", "stall_speed")
        out["stall_speed_in_turn_m_s"] = vs * math.sqrt(n)
        if v < vs * math.sqrt(n):
            out["warning"] = "the speed is BELOW the stall speed in this turn: the wing stalls"
    if rate:
        out["standard_rate_bank_deg"] = math.degrees(math.atan(v * math.radians(3) / G0))
    return out


def vn_diagram(mass: Any, area: Any, CL_max: float, cruise_speed: Any, dive_speed: Any = None,
               category: str = "normal", CL_max_negative: float | None = None, lift_slope_per_rad: float = 5.0,
               mac: Any = None, altitude: Any = 0) -> dict:
    """FAR / CS-23 (pre-amendment-5) limit loads, manoeuvring speed, gust lines (Pratt formula, EAS)."""
    m, s = q(mass, "mass", "mass"), q(area, "area", "area")
    w = m * G0
    vc = q(cruise_speed, "velocity", "cruise_speed")
    vd = q_opt(dive_speed, "velocity", "dive_speed") or 1.25 * vc
    weight_lb = m / LB
    if category == "normal":
        n_pos = min(max(2.1 + 24000 / (weight_lb + 10000), 2.5), 3.8)
        n_neg = -0.4 * n_pos
    elif category == "utility":
        n_pos, n_neg = 4.4, -0.4 * 4.4
    elif category == "acrobatic":
        n_pos, n_neg = 6.0, -0.5 * 6.0
    else:
        raise AeroError("category: normal, utility or acrobatic")
    ws = w / s
    vs = math.sqrt(2 * ws / (RHO0 * float(CL_max)))
    va = vs * math.sqrt(n_pos)
    cl_neg = abs(float(CL_max_negative)) if CL_max_negative else 0.8 * float(CL_max)
    vs_neg = math.sqrt(2 * ws / (RHO0 * cl_neg))
    rho = density(altitude)
    c = q(mac, "length", "mac") if mac is not None else math.sqrt(s / 7.0)
    a = float(lift_slope_per_rad)
    mu = 2 * ws / (rho * c * a * G0)
    kg = 0.88 * mu / (5.3 + mu)
    gusts = {"Vc": (vc, 15.24), "Vd": (vd, 7.62)}
    gust_loads = {}
    for name, (v, u) in gusts.items():
        dn = kg * RHO0 * u * v * a / (2 * ws)
        gust_loads[name] = {"speed_EAS_m_s": v, "gust_m_s": u, "n_up": 1 + dn, "n_down": 1 - dn}
    out = {"category": category, "n_limit_positive": n_pos, "n_limit_negative": n_neg,
           "stall_speed_EAS_m_s": vs, "manoeuvring_speed_VA_m_s": va, "VA_kt": va / KT, "VC_m_s": vc, "VD_m_s": vd,
           "negative_stall_speed_m_s": vs_neg, "gust_mass_ratio_mu": mu, "gust_alleviation_Kg": kg,
           "gust_loads": gust_loads, "n_design_positive": max(n_pos, gust_loads["Vc"]["n_up"]),
           "n_ultimate_positive": 1.5 * max(n_pos, gust_loads["Vc"]["n_up"]),
           "method": "FAR 23.333-23.341 / CS-23 before amendment 5 (now ASTM F3116): limit loads, Pratt gust "
                     "formula Δn = Kg·ρ0·Ude·V·a/(2W/S), Ude 50 ft/s at VC, 25 ft/s at VD; speeds EAS",
           "check": check("VA = Vs·√n_limit", va, vs * math.sqrt(n_pos), rel_tol=1e-9)}
    if gust_loads["Vc"]["n_up"] > n_pos:
        out["note"] = "the gust load at VC exceeds the manoeuvre limit: the gust case sizes the structure"
    out["_curve"] = {"vs": vs, "va": va, "vc": vc, "vd": vd, "n_pos": n_pos, "n_neg": n_neg, "vs_neg": vs_neg,
                     "gust": gust_loads}
    return out


def wing_beam(mass: Any, span: Any, load_factor: float = 1.0, wing_mass: Any = "0 kg", E: Any = "70 GPa",
              I: Any = None, segments: int = 40, fuselage_width: Any = "0 m") -> dict:
    """Half wing as a cantilever at the root: elliptic lift (n·W/2) minus the wing's own weight (uniform)."""
    from engine.domains.engineering.mechanics.structures import beam

    w = q(mass, "mass", "mass") * G0 * float(load_factor)
    b = q(span, "length", "span")
    semi = b / 2 - q(fuselage_width, "length", "fuselage_width") / 2
    if semi <= 0:
        raise AeroError("the span must be larger than the fuselage width")
    relief = q(wing_mass, "mass", "wing_mass") * G0 * float(load_factor) / 2 / semi
    half_lift = w / 2
    w0 = 4 * half_lift / (math.pi * semi)
    n = max(10, min(int(segments), 200))
    edges = np.linspace(0, semi, n + 1)
    shape = w0 * np.sqrt(np.clip(1 - (edges / semi) ** 2, 0, None))
    # lift is upward: negative in the beam convention (positive downward)
    loads = [{"type": "linear", "from": float(edges[i]), "to": float(edges[i + 1]),
              "w1": float(-shape[i] + relief), "w2": float(-shape[i + 1] + relief)} for i in range(n)]
    result = beam(semi, [{"at": 0, "type": "fixed"}], loads, E=E, I=I if I is not None else "1 m4")
    root_moment = abs(float(result["reactions"][0]["M_kNm"])) * 1e3
    closed = half_lift * 4 * semi / (3 * math.pi) - relief * semi ** 2 / 2
    out = {"half_span_m": semi, "half_wing_lift_N": half_lift, "root_bending_moment_Nm": root_moment,
           "root_shear_N": abs(float(result["reactions"][0]["R_kN (up +)"])) * 1e3, "load_factor": load_factor,
           "check": check("closed form: (n·W/2)·4s/(3π) - w_wing·s²/2", root_moment, abs(closed), rel_tol=0.01),
           "method": "beam solver of the Mechanics agent (engine.mechanics.structures.beam), elliptic lift in "
                     f"{n} linear pieces"}
    if I is not None:
        out["tip_deflection_mm"] = abs(float(result["deflection_max_mm"]))
    else:
        out["note"] = "give I (second moment of the spar section) for the tip deflection"
    out["_diagram"] = result.get("diagram")
    return out


def vn_series(curve: dict) -> list[dict]:
    """The chart series of a V-n diagram (vn_diagram's `_curve`): manoeuvre envelope and gust lines."""
    vs, va, vc, vd = curve["vs"], curve["va"], curve["vc"], curve["vd"]
    n_pos, n_neg, vs_neg = curve["n_pos"], curve["n_neg"], curve["vs_neg"]
    v_up = np.linspace(0, va, 60)
    upper = (v_up / vs) ** 2
    v_low = np.linspace(0, vs_neg * np.sqrt(abs(n_neg)), 60)
    lower = -(v_low / vs_neg) ** 2
    series = [{"x": list(v_up) + [vd, vd], "y": list(upper) + [n_pos, 0.0], "label": "manoeuvre envelope"},
              {"x": list(v_low) + [vc, vd], "y": list(lower) + [n_neg, 0.0], "label": ""}]
    gust = curve["gust"]
    for name in ("Vc", "Vd"):
        g = gust[name]
        series.append({"x": [0, g["speed_EAS_m_s"]], "y": [1, g["n_up"]], "label": f"gust at {name}"})
        series.append({"x": [0, g["speed_EAS_m_s"]], "y": [1, g["n_down"]], "label": ""})
    return series
