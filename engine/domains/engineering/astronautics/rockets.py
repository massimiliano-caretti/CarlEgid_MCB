"""
Launchers and rockets: the rocket equation, staging (given stages, or the optimum split of a Δv), ideal nozzle
performance, a 2D ascent with gravity turn and drag, and amateur rocketry (Barrowman stability, a vertical flight
with a motor's thrust curve, recovery). Propellant thermochemistry (chamber temperature, molar mass, gamma of a
propellant pair) is NOT tabulated here: it comes from NASA CEA through rocketcea in run_python when installed, or
from the user.

Sources: Sutton & Biblarz, "Rocket Propulsion Elements" (ideal rocket, nozzle flow); Curtis, "Orbital Mechanics for
Engineering Students" ch. 11 (staging, Lagrange multipliers, gravity turn); Barrowman, "The Practical Calculation of
the Aerodynamic Characteristics of Slender Finned Vehicles" (1967); NAR / NFPA 1122 motor classes.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from engine.core.checks import unverified_check
from engine.domains.engineering.astronautics import AstronauticsError
from engine.domains.engineering.astronautics.bodies import BODIES, G0
from engine.domains.engineering.astronautics.orbits import density
from engine.domains.engineering.astronautics.quantities import opt, qty

R_GAS = 8.314462618                 # J/(mol·K), CODATA 2018 (exact)
AMATEUR_NOTE = ("amateur rocketry: follow the NAR / Tripoli safety codes and, in Italy, the ENAC rules for "
                "launches in airspace (authorisation / NOTAM for high-power flights); only certified motors")


def rocket_equation(dv: Any = None, isp: Any = None, exhaust_velocity: Any = None, m0: Any = None, mf: Any = None,
                    propellant_mass: Any = None) -> dict:
    """Tsiolkovsky: Δv = ve·ln(m0/mf). Give any three of Δv, Isp (or ve), m0, mf (or propellant_mass)."""
    ve = qty(isp, "time", "isp") * G0 if isp is not None else opt(exhaust_velocity, "velocity", "exhaust_velocity")
    m_0 = opt(m0, "mass", "m0")
    m_f = opt(mf, "mass", "mf")
    mp = opt(propellant_mass, "mass", "propellant_mass")
    if m_f is None and m_0 is not None and mp is not None:
        m_f = m_0 - mp
    if m_0 is None and m_f is not None and mp is not None:
        m_0 = m_f + mp
    v = opt(dv, "velocity", "dv")
    if v is None:
        if ve is None or m_0 is None or m_f is None:
            raise AstronauticsError("give three of: dv, isp (or exhaust_velocity), m0, mf (or propellant_mass)")
        v = ve * math.log(m_0 / m_f)
    elif ve is None:
        if m_0 is None or m_f is None:
            raise AstronauticsError("give three of: dv, isp, m0, mf")
        ve = v / math.log(m_0 / m_f)
    elif m_0 is None:
        if m_f is None:
            raise AstronauticsError("give m0 or mf")
        m_0 = m_f * math.exp(v / ve)
    elif m_f is None:
        m_f = m_0 / math.exp(v / ve)
    if m_f <= 0 or m_0 <= m_f:
        raise AstronauticsError("the final mass must be positive and below the initial mass")
    return {"dv_km_s": v / 1e3, "isp_s": ve / G0, "exhaust_velocity_km_s": ve / 1e3, "m0_kg": m_0, "mf_kg": m_f,
            "propellant_kg": m_0 - m_f, "mass_ratio": m_0 / m_f, "propellant_fraction": (m_0 - m_f) / m_0,
            # the masses come from the rocket equation itself: recomputing Δv from them proves nothing
            "check": unverified_check("Tsiolkovsky rocket equation; no second method")}


def staging(stages: list[dict], payload: Any = 0, gravity: Any = None) -> dict:
    """
    Δv of a stack, stage by stage (first stage first). Each stage: propellant_mass, dry_mass, isp (vacuum) and
    optionally isp_sl and thrust (then burn time and thrust-to-weight at ignition).
    """
    if not stages:
        raise AstronauticsError("give stages [{propellant_mass, dry_mass, isp, thrust?}]")
    g = qty(gravity, "acceleration", "gravity") if gravity is not None else G0
    pay = qty(payload, "mass", "payload")
    parsed = []
    for k, stage in enumerate(stages, 1):
        parsed.append({"mp": qty(stage.get("propellant_mass"), "mass", f"stage{k}.propellant_mass"),
                       "md": qty(stage.get("dry_mass"), "mass", f"stage{k}.dry_mass"),
                       "isp": qty(stage.get("isp"), "time", f"stage{k}.isp"),
                       "thrust": opt(stage.get("thrust"), "force", f"stage{k}.thrust")})
    rows, total, product = [], 0.0, 1.0
    for k, st in enumerate(parsed):
        above = pay + sum(s["mp"] + s["md"] for s in parsed[k + 1:])
        m0 = above + st["mp"] + st["md"]
        mf = m0 - st["mp"]
        dv = st["isp"] * G0 * math.log(m0 / mf)
        total += dv
        product *= m0 / mf
        row = {"stage": k + 1, "m0_kg": m0, "mf_kg": mf, "dv_km_s": dv / 1e3, "mass_ratio": m0 / mf,
               "structural_ratio": st["md"] / (st["md"] + st["mp"])}
        if st["thrust"]:
            mdot = st["thrust"] / (st["isp"] * G0)
            row.update({"burn_time_s": st["mp"] / mdot, "thrust_to_weight_ignition": st["thrust"] / (m0 * g),
                        "thrust_to_weight_burnout": st["thrust"] / (mf * g)})
        rows.append(row)
    lift_off = rows[0].get("thrust_to_weight_ignition")
    warnings = []
    if lift_off is not None and lift_off <= 1.0:
        warnings.append("first-stage thrust-to-weight <= 1: the vehicle does not lift off")
    elif lift_off is not None and lift_off < 1.15:
        warnings.append("first-stage thrust-to-weight below ~1.15: large gravity losses")
    gross = pay + sum(s["mp"] + s["md"] for s in parsed)
    return {"stages": rows, "dv_total_km_s": total / 1e3, "gross_mass_kg": gross,
            "payload_fraction": pay / gross if gross else 0.0, "warnings": warnings,
            "note": "ideal Δv (vacuum Isp, no gravity / drag / steering losses: an Earth launch to LEO typically "
                    "needs 9.3-10 km/s of ideal Δv for ~7.8 km/s of orbital speed)"}


def optimal_staging(dv: Any, isps: list, structural_ratios: list, payload: Any = 1000) -> dict:
    """Optimum mass split of a serial stack for a Δv (Lagrange multipliers; structural ratio ε = md / (md + mp))."""
    target = qty(dv, "velocity", "dv")
    ve = [qty(v, "time", "isp") * G0 for v in isps]
    eps = [float(e) for e in structural_ratios]
    if len(ve) != len(eps) or not ve:
        raise AstronauticsError("isps and structural_ratios must have one value per stage")
    if any(not 0 < e < 1 for e in eps):
        raise AstronauticsError("structural ratios must be between 0 and 1")

    def dv_of(eta: float) -> float:
        return sum(v * math.log((eta * v - 1) / (eta * v * e)) for v, e in zip(ve, eps))

    low = max(1 / v for v in ve) * (1 + 1e-12)
    high = low * 2
    while dv_of(high) < target:
        high *= 2
        if high > 1e6:
            raise AstronauticsError("this Δv cannot be reached with these stages (structural ratios too high)")
    for _ in range(200):
        mid = (low + high) / 2
        if dv_of(mid) < target:
            low = mid
        else:
            high = mid
    eta = (low + high) / 2
    ratios = [(eta * v - 1) / (eta * v * e) for v, e in zip(ve, eps)]
    if any(n <= 1 for n in ratios):
        raise AstronauticsError("no feasible optimum (a mass ratio below 1)")
    pay = qty(payload, "mass", "payload")
    masses, above = [], pay
    for n, e in reversed(list(zip(ratios, eps))):
        m0 = above * (n - 1) / (1 - n * e)
        if m0 <= 0:
            raise AstronauticsError("this Δv is beyond what these stages can give (a stage would need negative "
                                    "mass)")
        stage = m0                         # mass of this stage (propellant + structure)
        masses.append({"stage_mass_kg": stage, "propellant_kg": stage * (1 - e), "dry_kg": stage * e})
        above += stage
    masses.reverse()
    rows = []
    reached = 0.0
    for k, (n, v, m) in enumerate(zip(ratios, ve, masses), 1):
        reached += v * math.log(n)
        rows.append({"stage": k, "mass_ratio": n, "dv_km_s": v * math.log(n) / 1e3, **m})
    return {"stages": rows, "gross_mass_kg": above, "payload_fraction": pay / above,
            "method": "Lagrange multiplier optimum for serial staging (Curtis 11.6)",
            "check": {"method": "Δv of the optimum stages", "dv_km_s": reached / 1e3,
                      "agrees": math.isclose(reached, target, rel_tol=1e-6)}}


def nozzle(chamber_pressure: Any, chamber_temperature: Any, gamma: float, molar_mass: Any,
           exit_pressure: Any = None, area_ratio: float | None = None, ambient_pressure: Any = 0,
           throat_area: Any = None) -> dict:
    """Ideal rocket: c*, exit Mach, thrust coefficient, Isp (vacuum and at ambient pressure), exit velocity."""
    pc = qty(chamber_pressure, "stress", "chamber_pressure")
    tc = qty(chamber_temperature, "temperature", "chamber_temperature")
    k = float(gamma)
    mm = float(str(molar_mass).split()[0])           # kg/kmol (g/mol)
    pa = qty(ambient_pressure, "stress", "ambient_pressure")
    if not 1 < k < 1.7 or not 1 < mm < 100:
        raise AstronauticsError("gamma must be 1..1.7 and molar_mass in kg/kmol (g/mol), e.g. 22")
    r = R_GAS * 1000 / mm
    gfun = math.sqrt(k) * (2 / (k + 1)) ** ((k + 1) / (2 * (k - 1)))
    cstar = math.sqrt(r * tc) / gfun

    def ratio_of_mach(m: float) -> float:
        return (1 / m) * ((2 / (k + 1)) * (1 + (k - 1) / 2 * m * m)) ** ((k + 1) / (2 * (k - 1)))

    if exit_pressure is not None:
        pe = qty(exit_pressure, "stress", "exit_pressure")
        me = math.sqrt(2 / (k - 1) * ((pc / pe) ** ((k - 1) / k) - 1))
        eps = ratio_of_mach(me)
    elif area_ratio is not None:
        eps = float(area_ratio)
        low, high = 1.0, 50.0
        for _ in range(200):
            mid = (low + high) / 2
            if ratio_of_mach(mid) < eps:
                low = mid
            else:
                high = mid
        me = (low + high) / 2
        pe = pc * (1 + (k - 1) / 2 * me * me) ** (-k / (k - 1))
    else:
        raise AstronauticsError("give exit_pressure or area_ratio")
    ve = math.sqrt(2 * k / (k - 1) * r * tc * (1 - (pe / pc) ** ((k - 1) / k)))
    cf_vac = ve / cstar + pe / pc * eps
    cf = cf_vac - pa / pc * eps
    data = {"c_star_m_s": cstar, "exit_mach": me, "area_ratio": eps, "exit_pressure_kPa": pe / 1e3,
            "exit_velocity_m_s": ve, "cf_vacuum": cf_vac, "cf_ambient": cf, "isp_vacuum_s": cstar * cf_vac / G0,
            "isp_ambient_s": cstar * cf / G0, "method": "ideal rocket (frozen, isentropic, 1D): real engines give "
            "~92-98 % of these values; propellant data from NASA CEA (rocketcea) for real pairs",
            # c*·Cf_vac is ve + pe·ε·c*/pc by the definition of Cf: not a verification
            "check": unverified_check("ideal rocket closed forms; compare with NASA CEA for real propellants")}
    if throat_area is not None:
        at = qty(throat_area, "area", "throat_area")
        data["thrust_vacuum_N"] = cf_vac * pc * at
        data["thrust_ambient_N"] = cf * pc * at
        data["mass_flow_kg_s"] = pc * at / cstar
    warnings = []
    if pa > 0 and pe < 0.35 * pa:
        warnings.append("exit pressure below ~35-40 % of ambient: flow separation in the nozzle is likely "
                        "(Summerfield criterion)")
    data["warnings"] = warnings
    return data


def ascent(stages: list[dict], payload: Any = 0, diameter: Any = None, cd: float = 0.3, kick_speed: Any = "60 m/s",
           kick_angle: Any = 1.0, step: Any = "0.5 s", launch_altitude: Any = 0) -> dict:
    """
    2D ascent over a spherical non-rotating Earth: vertical rise, a pitch kick at kick_speed, then a gravity turn
    (zero angle of attack); thrust and Isp per stage (isp_sl at sea level blends to isp in vacuum with pressure),
    drag with the exponential atmosphere. Reports burnout altitude, speed, flight-path angle and the losses.
    """
    earth = BODIES["earth"]
    parsed = []
    for k, stage in enumerate(stages, 1):
        thrust = qty(stage.get("thrust"), "force", f"stage{k}.thrust")
        isp_vac = qty(stage.get("isp"), "time", f"stage{k}.isp")
        isp_sl = qty(stage.get("isp_sl", stage.get("isp")), "time", f"stage{k}.isp_sl")
        parsed.append({"mp": qty(stage.get("propellant_mass"), "mass", f"stage{k}.propellant_mass"),
                       "md": qty(stage.get("dry_mass"), "mass", f"stage{k}.dry_mass"), "thrust": thrust,
                       "isp": isp_vac, "isp_sl": isp_sl})
    if not parsed:
        raise AstronauticsError("give stages [{thrust, isp, isp_sl?, propellant_mass, dry_mass}]")
    pay = qty(payload, "mass", "payload")
    d = qty(diameter, "length_m", "diameter") if diameter is not None else 3.0
    area = math.pi * d * d / 4
    v_kick = qty(kick_speed, "velocity_m", "kick_speed")
    kick = math.radians(float(str(kick_angle).split()[0]))
    dt = qty(step, "time", "step")
    h = qty(launch_altitude, "length", "launch_altitude")
    v, gamma, x, t = 0.1, math.pi / 2, 0.0, 0.0
    kicked = False
    gravity_loss = drag_loss = 0.0
    max_q, events = 0.0, []
    for k, st in enumerate(parsed):
        mass = pay + sum(s["mp"] + s["md"] for s in parsed[k:])
        burn_end = mass - st["mp"]
        while mass > burn_end + 1e-9:
            r = earth.radius + h
            g = earth.gm / r ** 2
            rho = density(h)
            pressure_share = min(1.0, rho / 1.225)
            isp = st["isp"] * (1 - pressure_share) + st["isp_sl"] * pressure_share
            mdot = st["thrust"] / (st["isp"] * G0)
            thrust = isp * G0 * mdot
            step_dt = min(dt, (mass - burn_end) / mdot)
            drag = 0.5 * rho * v * v * float(cd) * area
            max_q = max(max_q, 0.5 * rho * v * v)
            if not kicked and v >= v_kick:
                gamma -= kick
                kicked = True
            dv = thrust / mass - drag / mass - g * math.sin(gamma)
            dgamma = -(g / v - v / r) * math.cos(gamma) if kicked else 0.0
            gravity_loss += g * math.sin(gamma) * step_dt
            drag_loss += drag / mass * step_dt
            v += dv * step_dt
            gamma += dgamma * step_dt
            h += v * math.sin(gamma) * step_dt
            x += earth.radius / r * v * math.cos(gamma) * step_dt
            mass -= mdot * step_dt
            t += step_dt
            if h < 0:
                raise AstronauticsError(f"the vehicle falls back (stage {k + 1}, t = {t:.0f} s): more thrust, or a "
                                        "later / smaller pitch kick")
            if len(events) < 2000 and (not events or t - events[-1]["t_s"] >= 5):
                events.append({"t_s": t, "altitude_km": h / 1e3, "speed_km_s": v / 1e3,
                               "flight_path_deg": math.degrees(gamma), "downrange_km": x / 1e3})
        events.append({"t_s": t, "altitude_km": h / 1e3, "speed_km_s": v / 1e3,
                       "flight_path_deg": math.degrees(gamma), "downrange_km": x / 1e3, "event": f"stage {k + 1} "
                       "burnout"})
    ideal = sum(s["isp"] * G0 * math.log((pay + sum(p["mp"] + p["md"] for p in parsed[k:])) /
                                         (pay + sum(p["mp"] + p["md"] for p in parsed[k:]) - s["mp"]))
                for k, s in enumerate(parsed))
    r = earth.radius + h
    v_circ = math.sqrt(earth.gm / r)
    return {"burnout": {"t_s": t, "altitude_km": h / 1e3, "speed_km_s": v / 1e3,
                        "flight_path_deg": math.degrees(gamma), "downrange_km": x / 1e3,
                        "circular_speed_here_km_s": v_circ / 1e3},
            "ideal_dv_km_s": ideal / 1e3, "gravity_loss_km_s": gravity_loss / 1e3, "drag_loss_km_s": drag_loss / 1e3,
            "max_dynamic_pressure_kPa": max_q / 1e3, "trajectory_sample": events[:: max(1, len(events) // 40)],
            "_events": events, "orbit_reached": v >= v_circ * 0.999 and abs(math.degrees(gamma)) < 2,
            "method": "2D gravity turn, spherical non-rotating Earth (the eastward rotation adds up to 0.46 km/s), "
                      "exponential atmosphere, explicit integration; a design sketch, not a trajectory "
                      "optimisation (use GMAT / Orekit / OpenMDAO for that)",
            "check": {"method": "speed vs ideal Δv minus the losses", "speed_budget_km_s":
                      (ideal - gravity_loss - drag_loss) / 1e3,
                      "agrees": abs((ideal - gravity_loss - drag_loss) - v) < 0.02 * ideal + 50}}


# --------------------------------------------------------------------------- #
# Amateur rocketry
# --------------------------------------------------------------------------- #

MOTOR_CLASSES = "ABCDEFGHIJKLMNO"


def motor_class(total_impulse: float) -> str:
    """NAR / NFPA 1122-1127 letter of a total impulse (N·s): A up to 2.5, each next letter doubles."""
    if total_impulse <= 0.3125:
        return "1/8A"
    if total_impulse <= 0.625:
        return "1/4A"
    if total_impulse <= 1.25:
        return "1/2A"
    index = max(0, math.ceil(math.log2(total_impulse / 2.5)))
    return MOTOR_CLASSES[min(index, len(MOTOR_CLASSES) - 1)]


def barrowman(diameter: Any, nose_length: Any, nose_shape: str = "ogive", body_length: Any = None,
              fin_root_chord: Any = None, fin_tip_chord: Any = None, fin_semi_span: Any = None,
              fin_sweep: Any = 0, fin_count: int = 3, fin_position: Any = None, cg: Any = None,
              transitions: list | None = None) -> dict:
    """
    Barrowman centre of pressure of a finned rocket (subsonic, small angle of attack): nose cone, conical
    transitions, a fin set; with the centre of gravity, the static margin in calibers. Lengths from the nose tip
    (bare numbers in mm).
    """
    d = qty(diameter, "length_mm", "diameter")
    ln = qty(nose_length, "length_mm", "nose_length")
    factors = {"cone": 2 / 3, "conical": 2 / 3, "ogive": 0.466, "tangent_ogive": 0.466, "parabolic": 0.5,
               "elliptical": 1 / 3, "haack": 0.437, "von_karman": 0.437}
    shape = str(nose_shape or "ogive").lower().replace(" ", "_").replace("-", "_")
    if shape not in factors:
        raise AstronauticsError(f"nose_shape one of {', '.join(factors)}")
    parts = [("nose", 2.0, factors[shape] * ln)]
    for k, tr in enumerate(transitions or [], 1):
        df = qty(tr.get("front_diameter"), "length_mm", f"transition{k}.front_diameter")
        dr = qty(tr.get("rear_diameter"), "length_mm", f"transition{k}.rear_diameter")
        lt = qty(tr.get("length"), "length_mm", f"transition{k}.length")
        xp = qty(tr.get("position"), "length_mm", f"transition{k}.position")
        cn = 2 * ((dr / d) ** 2 - (df / d) ** 2)
        xt = xp + lt / 3 * (1 + (1 - df / dr) / (1 - (df / dr) ** 2)) if dr != df else xp + lt / 2
        parts.append((f"transition {k}", cn, xt))
    if fin_root_chord is not None:
        cr = qty(fin_root_chord, "length_mm", "fin_root_chord")
        ct = qty(fin_tip_chord, "length_mm", "fin_tip_chord")
        s = qty(fin_semi_span, "length_mm", "fin_semi_span")
        xr = qty(fin_sweep, "length_mm", "fin_sweep")
        xb = qty(fin_position, "length_mm", "fin_position")
        n = int(fin_count)
        if n not in (3, 4):
            raise AstronauticsError("Barrowman's fin formula is for 3 or 4 fins (for more, use OpenRocket / "
                                    "RocketPy in run_python)")
        lf = math.sqrt(s * s + (xr + ct / 2 - cr / 2) ** 2)          # mid-chord line length
        radius = d / 2
        interference = 1 + radius / (s + radius)
        cn_f = interference * (4 * n * (s / d) ** 2) / (1 + math.sqrt(1 + (2 * lf / (cr + ct)) ** 2))
        xf = xb + xr * (cr + 2 * ct) / (3 * (cr + ct)) + (cr + ct - cr * ct / (cr + ct)) / 6
        parts.append(("fins", cn_f, xf))
    total = sum(cn for _, cn, _ in parts)
    xcp = sum(cn * x for _, cn, x in parts) / total
    data = {"components": [{"part": name, "cn_alpha": cn, "x_mm": x * 1e3} for name, cn, x in parts],
            "cn_alpha_total": total, "cp_from_nose_mm": xcp * 1e3,
            "method": "Barrowman equations (subsonic, small angles; body lift neglected)", "safety": AMATEUR_NOTE}
    if body_length is not None:
        data["length_mm"] = qty(body_length, "length_mm", "body_length") * 1e3
    if cg is not None:
        xcg = qty(cg, "length_mm", "cg")
        margin = (xcp - xcg) / d
        data["cg_from_nose_mm"] = xcg * 1e3
        data["stability_margin_calibers"] = margin
        if margin < 1:
            data["warnings"] = ["static margin below 1 caliber: UNSTABLE or marginal — move the CG forward (nose "
                                "weight) or enlarge the fins; do not fly it"]
        elif margin > 3:
            data["warnings"] = ["static margin above ~3 calibers: over-stable, it will weathercock into the wind"]
    return data


def _thrust_curve(points: list) -> tuple[np.ndarray, np.ndarray]:
    pts = sorted((float(t), float(f)) for t, f in points)
    if not pts or pts[0][0] > 0:
        pts = [(0.0, 0.0)] + pts
    return np.array([p[0] for p in pts]), np.array([p[1] for p in pts])


def model_rocket_flight(mass: Any, diameter: Any, motor: dict | None = None, eng: str = "", cd: float = 0.75,
                        parachute_diameter: Any = None, parachute_cd: float = 1.5, rod_length: Any = "1 m",
                        step: float = 0.005) -> dict:
    """
    Vertical flight of a model / high-power rocket: thrust curve from a RASP .eng text or {thrust_curve [[t, F]],
    propellant_mass, motor_mass} or {total_impulse, burn_time, propellant_mass, motor_mass}; mass WITHOUT the
    motor, drag with the exponential atmosphere. Apogee, maximum speed and acceleration, rod exit speed, the best
    ejection delay, descent rate under the parachute; a half-step run checks the integration.
    """
    from engine.domains.engineering.astronautics.formats import parse_eng

    if eng:
        parsed = parse_eng(eng)[0]
        times, forces = _thrust_curve(parsed["points"])
        mp, motor_mass, name = parsed["propellant_mass_kg"], parsed["total_mass_kg"], parsed["designation"]
    elif motor:
        name = str(motor.get("name") or "motor")
        mp = qty(motor.get("propellant_mass"), "mass", "propellant_mass")
        motor_mass = qty(motor.get("motor_mass", motor.get("propellant_mass")), "mass", "motor_mass")
        if motor.get("thrust_curve"):
            times, forces = _thrust_curve(motor["thrust_curve"])
        else:
            impulse = float(str(motor.get("total_impulse")).split()[0])
            burn = qty(motor.get("burn_time"), "time", "burn_time")
            times, forces = np.array([0.0, 0.0001, burn, burn + 0.0001]), np.array([0.0, impulse / burn,
                                                                                     impulse / burn, 0.0])
    else:
        raise AstronauticsError("give eng (the RASP .eng text) or motor {...}")
    dry = qty(mass, "mass", "mass")
    d = qty(diameter, "length_mm", "diameter")
    area = math.pi * d * d / 4
    rod = qty(rod_length, "length_m", "rod_length")
    # cumulative impulse: the propellant burns in proportion to it
    cumulative = np.concatenate([[0.0], np.cumsum(np.diff(times) * (forces[1:] + forces[:-1]) / 2)])
    impulse = float(cumulative[-1])
    if impulse <= 0:
        raise AstronauticsError("the thrust curve has no impulse")
    burn_time = float(times[-1])

    def fly(dt: float) -> dict:
        h = v = t = 0.0
        vmax = amax = rod_speed = 0.0
        while True:
            f = float(np.interp(t, times, forces, right=0.0))
            burnt = mp * float(np.interp(t, times, cumulative, right=impulse)) / impulse
            m = dry + motor_mass - burnt
            drag = 0.5 * density(h) * v * abs(v) * float(cd) * area
            a = (f - drag) / m - G0
            if h <= 0 and a < 0 and t < burn_time:
                a = 0.0                                  # still on the pad
            v += a * dt
            h += v * dt
            t += dt
            amax = max(amax, a)
            vmax = max(vmax, v)
            if not rod_speed and h >= rod:
                rod_speed = v
            if v <= 0 and t > burn_time and h > 0:
                return {"apogee_m": h, "time_to_apogee_s": t, "max_speed_m_s": vmax, "max_acceleration_g": amax / G0,
                        "rod_exit_speed_m_s": rod_speed, "burnout_mass_kg": m}
            if t > 600 or (h < 0 and t > burn_time):
                raise AstronauticsError("the rocket does not climb: thrust too low for its mass")

    result = fly(float(step))
    finer = fly(float(step) / 2)
    data = {"motor": name, "motor_class": motor_class(impulse), "total_impulse_Ns": impulse,
            "burn_time_s": burn_time, "average_thrust_N": impulse / burn_time if burn_time else 0.0,
            "liftoff_mass_kg": dry + motor_mass, **result,
            "best_ejection_delay_s": result["time_to_apogee_s"] - burn_time,
            "thrust_to_weight": float(forces.max()) / ((dry + motor_mass) * G0),
            "method": "1D vertical flight, drag with the exponential atmosphere, no wind, no weathercocking",
            "check": {"method": "same flight with half the time step", "apogee_m": finer["apogee_m"],
                      "agrees": math.isclose(finer["apogee_m"], result["apogee_m"], rel_tol=0.01)},
            "safety": AMATEUR_NOTE}
    warnings = []
    if result["rod_exit_speed_m_s"] and result["rod_exit_speed_m_s"] < 15:
        warnings.append("rod exit speed below ~15 m/s: unstable off the rod — use a longer rod or a stronger motor")
    if data["thrust_to_weight"] < 5:
        warnings.append("thrust-to-weight below 5: below the usual safety-code minimum for a safe lift-off")
    if parachute_diameter is not None:
        pd = qty(parachute_diameter, "length_mm", "parachute_diameter")
        m_land = result["burnout_mass_kg"]
        descent = math.sqrt(2 * m_land * G0 / (1.225 * float(parachute_cd) * math.pi * pd * pd / 4))
        data["descent_rate_m_s"] = descent
        if descent > 6:
            warnings.append("descent faster than ~4-6 m/s: risk of damage on landing, use a larger parachute")
    data["warnings"] = warnings
    return data
