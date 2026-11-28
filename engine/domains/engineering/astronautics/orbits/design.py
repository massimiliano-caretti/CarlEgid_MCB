"""
Orbits and transfers (Hohmann, bi-elliptic, Lambert), J2 rates, sun-synchronous, repeat tracks, synchronous,
Molniya, eclipses, phasing, CW rendezvous.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from engine.domains.engineering.astronautics import AstronauticsError
from engine.domains.engineering.astronautics.bodies import (BODIES, DAY, EARTH_ROTATION, SIDEREAL_DAY, SUN_SYNC_RATE,
                                        Body)
from engine.domains.engineering.astronautics.quantities import deg, qty, vector

from engine.domains.engineering.astronautics.orbits.common import (
    TWO_BODY_NOTE,
    TWO_PI,
    _body,
    _deg_out,
    _radius,
    _state_out,
    _warnings,
)
from engine.domains.engineering.astronautics.orbits.mechanics import (
    eccentric_from_true,
    elements_to_state,
    kepler_E,
    lambert_solve,
    propagate_universal,
    state_to_elements,
    true_from_eccentric,
)


def j2_rates(mu: float, radius: float, j2: float, a: float, e: float, inc: float) -> dict:
    """Secular rates (rad/s) of RAAN, argument of periapsis and mean anomaly due to J2."""
    n = math.sqrt(mu / a ** 3)
    p = a * (1 - e * e)
    k = 1.5 * n * j2 * (radius / p) ** 2
    return {"raan": -k * math.cos(inc), "argp": k * (2 - 2.5 * math.sin(inc) ** 2),
            "mean_anomaly": k * math.sqrt(1 - e * e) * (1 - 1.5 * math.sin(inc) ** 2), "n": n}


def _elements_in(b: Body, args: dict) -> tuple[float, float, float, float, float, float]:
    """a, e, i, raan, argp, nu from keyword arguments (a or altitude / perigee+apogee; anomalies in degrees)."""
    e = float(args.get("e") or 0.0)
    if args.get("a") is not None:
        a = qty(args["a"], "length", "a")
    elif args.get("perigee_altitude") is not None and args.get("apogee_altitude") is not None:
        rp = b.radius + qty(args["perigee_altitude"], "length", "perigee_altitude")
        ra = b.radius + qty(args["apogee_altitude"], "length", "apogee_altitude")
        rp, ra = min(rp, ra), max(rp, ra)
        a, e = (rp + ra) / 2, (ra - rp) / (ra + rp)
    else:
        a = _radius(b, args.get("altitude"), args.get("radius"))
    if not 0 <= e:
        raise AstronauticsError("eccentricity must be >= 0")
    if e >= 1 and a > 0:
        a = -abs(a)
    inc = deg(args.get("i", args.get("inclination", 0.0)), "i")
    raan = deg(args.get("raan", 0.0), "raan")
    argp = deg(args.get("argp", 0.0), "argp")
    if args.get("nu") is not None:
        nu = deg(args["nu"], "nu")
    elif args.get("mean_anomaly") is not None:
        if e >= 1:
            raise AstronauticsError("mean_anomaly is for elliptic orbits: give the true anomaly nu")
        nu = true_from_eccentric(kepler_E(deg(args["mean_anomaly"], "mean_anomaly"), e), e)
    else:
        nu = 0.0
    return a, e, inc, raan, argp, nu


# --------------------------------------------------------------------------- #
# Operations
# --------------------------------------------------------------------------- #

def orbit(body: str = "earth", altitude: Any = None, radius: Any = None, perigee_altitude: Any = None,
          apogee_altitude: Any = None, a: Any = None, e: float | None = None, period: Any = None,
          inclination: Any = None) -> dict:
    """Everything about an orbit given by an altitude (circular), perigee + apogee, a + e, or a period."""
    b = _body(body)
    if period is not None:
        t = qty(period, "time", "period")
        a_val = (b.gm * (t / TWO_PI) ** 2) ** (1 / 3)
        ecc = float(e or 0.0)
    elif perigee_altitude is not None and apogee_altitude is not None:
        rp = b.radius + qty(perigee_altitude, "length", "perigee_altitude")
        ra = b.radius + qty(apogee_altitude, "length", "apogee_altitude")
        rp, ra = min(rp, ra), max(rp, ra)
        a_val, ecc = (rp + ra) / 2, (ra - rp) / (ra + rp)
    elif a is not None:
        a_val, ecc = qty(a, "length", "a"), float(e or 0.0)
    else:
        a_val, ecc = _radius(b, altitude, radius), float(e or 0.0)
    if not 0 <= ecc < 1:
        raise AstronauticsError("this operation describes closed orbits (0 <= e < 1); for escape use 'hyperbola' "
                                "data from elements_from_state")
    rp, ra = a_val * (1 - ecc), a_val * (1 + ecc)
    t = TWO_PI * math.sqrt(a_val ** 3 / b.gm)
    vp = math.sqrt(b.gm * (2 / rp - 1 / a_val))
    va = math.sqrt(b.gm * (2 / ra - 1 / a_val))
    h = math.sqrt(b.gm * a_val * (1 - ecc * ecc))
    data = {"body": b.name, "a_km": a_val / 1e3, "e": ecc, "perigee_altitude_km": (rp - b.radius) / 1e3,
            "apogee_altitude_km": (ra - b.radius) / 1e3, "period_s": t, "period_min": t / 60,
            "revolutions_per_day": DAY / t, "v_periapsis_km_s": vp / 1e3, "v_apoapsis_km_s": va / 1e3,
            "v_circular_at_periapsis_km_s": math.sqrt(b.gm / rp) / 1e3,
            "v_escape_at_periapsis_km_s": math.sqrt(2 * b.gm / rp) / 1e3,
            "specific_energy_MJ_kg": -b.gm / (2 * a_val) / 1e6, "angular_momentum_km2_s": h / 1e6,
            "method": TWO_BODY_NOTE,
            # independent check: angular momentum conservation between periapsis and apoapsis
            "check": {"method": "rp·vp = ra·va (angular momentum)", "rp_vp": rp * vp, "ra_va": ra * va,
                      "agrees": math.isclose(rp * vp, ra * va, rel_tol=1e-9)}}
    if inclination is not None and b.j2:
        rates = j2_rates(b.gm, b.radius, b.j2, a_val, ecc, deg(inclination, "inclination"))
        data["j2_raan_drift_deg_day"] = math.degrees(rates["raan"]) * DAY
        data["j2_argp_drift_deg_day"] = math.degrees(rates["argp"]) * DAY
    if b.key == "earth" and ecc < 0.01:
        data["eclipse"] = _eclipse(b, a_val, 0.0)
    data["warnings"] = _warnings(b, rp)
    return data


def state_from_elements(body: str = "earth", **elements: Any) -> dict:
    """Position and velocity from classical elements (a or altitude / perigee+apogee, e, i, raan, argp, nu)."""
    b = _body(body)
    a, e, inc, raan, argp, nu = _elements_in(b, elements)
    r, v = elements_to_state(b.gm, a, e, inc, raan, argp, nu)
    back = state_to_elements(b.gm, r, v)
    data = {"body": b.name, **_state_out(r, v), "frame": "body-centred inertial (equatorial for the Earth)"}
    data["check"] = {"method": "elements recovered from the state", "a_km": back["a"] / 1e3, "e": back["e"],
                     "agrees": math.isclose(back["a"], a, rel_tol=1e-8) and abs(back["e"] - e) < 1e-8}
    return data


def elements_from_state(r: Any, v: Any, body: str = "earth") -> dict:
    """Classical elements from a state vector (r in km, v in km/s when bare)."""
    b = _body(body)
    rv, vv = vector(r, "length", "r"), vector(v, "velocity", "v")
    el = state_to_elements(b.gm, rv, vv)
    data = {"body": b.name, "a_km": el["a"] / 1e3, "e": el["e"], "i_deg": _deg_out(el["i"]),
            "raan_deg": _deg_out(el["raan"]), "argp_deg": _deg_out(el["argp"]), "nu_deg": _deg_out(el["nu"]),
            "specific_energy_MJ_kg": el["energy"] / 1e6, "kind": ("circular" if el["e"] < 1e-6 else "elliptic"
                                                                  if el["e"] < 1 else "parabolic" if
                                                                  abs(el["e"] - 1) < 1e-9 else "hyperbolic")}
    if el["e"] < 1:
        data["period_min"] = TWO_PI * math.sqrt(el["a"] ** 3 / b.gm) / 60
        rp = el["a"] * (1 - el["e"])
        data["perigee_altitude_km"] = (rp - b.radius) / 1e3
        data["apogee_altitude_km"] = (el["a"] * (1 + el["e"]) - b.radius) / 1e3
        data["warnings"] = _warnings(b, rp)
    else:
        data["v_infinity_km_s"] = math.sqrt(max(0.0, 2 * el["energy"])) / 1e3
    if el["e"] > 1e-10 and el["e"] != 1:
        r2, v2 = elements_to_state(b.gm, el["a"], el["e"], el["i"], el["raan"], el["argp"], el["nu"])
        data["check"] = {"method": "state rebuilt from the elements", "position_error_m":
                         float(np.linalg.norm(r2 - rv)), "agrees": float(np.linalg.norm(r2 - rv)) <
                         1e-6 * float(np.linalg.norm(rv)) + 1e-3}
    return data


def kepler(e: float, mean_anomaly: Any = None, true_anomaly: Any = None, eccentric_anomaly: Any = None,
           period: Any = None) -> dict:
    """Mean / eccentric / true anomalies converted (elliptic orbits), and the time since periapsis if a period."""
    ecc = float(e)
    if not 0 <= ecc < 1:
        raise AstronauticsError("Kepler's equation here is for elliptic orbits (0 <= e < 1)")
    if mean_anomaly is not None:
        m = deg(mean_anomaly, "mean_anomaly")
        big_e = kepler_E(m, ecc)
    elif eccentric_anomaly is not None:
        big_e = deg(eccentric_anomaly, "eccentric_anomaly")
    elif true_anomaly is not None:
        big_e = eccentric_from_true(deg(true_anomaly, "true_anomaly"), ecc)
    else:
        raise AstronauticsError("give mean_anomaly, eccentric_anomaly or true_anomaly")
    m = (big_e - ecc * math.sin(big_e)) % TWO_PI
    nu = true_from_eccentric(big_e, ecc) % TWO_PI
    data = {"e": ecc, "mean_anomaly_deg": math.degrees(m), "eccentric_anomaly_deg": math.degrees(big_e % TWO_PI),
            "true_anomaly_deg": math.degrees(nu), "r_over_a": 1 - ecc * math.cos(big_e),
            "check": {"method": "r/a from the true anomaly", "r_over_a": (1 - ecc * ecc) / (1 + ecc * math.cos(nu)),
                      "agrees": math.isclose(1 - ecc * math.cos(big_e), (1 - ecc * ecc) / (1 + ecc * math.cos(nu)),
                                             rel_tol=1e-9)}}
    if period is not None:
        data["time_since_periapsis_s"] = m / TWO_PI * qty(period, "time", "period")
    return data


def hohmann(body: str = "earth", altitude_1: Any = None, altitude_2: Any = None, radius_1: Any = None,
            radius_2: Any = None) -> dict:
    """Hohmann transfer between two coplanar circular orbits."""
    b = _body(body)
    r1 = _radius(b, altitude_1, radius_1, "altitude_1")
    r2 = _radius(b, altitude_2, radius_2, "altitude_2")
    at = (r1 + r2) / 2
    v1, v2 = math.sqrt(b.gm / r1), math.sqrt(b.gm / r2)
    vt1, vt2 = math.sqrt(b.gm * (2 / r1 - 1 / at)), math.sqrt(b.gm * (2 / r2 - 1 / at))
    dv1, dv2 = abs(vt1 - v1), abs(v2 - vt2)
    tof = math.pi * math.sqrt(at ** 3 / b.gm)
    # independent check: the textbook closed form of each burn
    c1 = v1 * abs(math.sqrt(2 * r2 / (r1 + r2)) - 1)
    c2 = v2 * abs(1 - math.sqrt(2 * r1 / (r1 + r2)))
    data = {"body": b.name, "dv1_km_s": dv1 / 1e3, "dv2_km_s": dv2 / 1e3, "dv_total_km_s": (dv1 + dv2) / 1e3,
            "transfer_time_s": tof, "transfer_time_h": tof / 3600, "transfer_a_km": at / 1e3,
            "transfer_e": abs(r2 - r1) / (r1 + r2), "v_circular_1_km_s": v1 / 1e3, "v_circular_2_km_s": v2 / 1e3,
            "phase_angle_at_departure_deg": math.degrees(math.pi * (1 - (at / r2) ** 1.5)) % 360,
            "method": "impulsive burns, " + TWO_BODY_NOTE,
            "check": {"method": "closed-form Hohmann burns", "dv_total_km_s": (c1 + c2) / 1e3,
                      "agrees": math.isclose(c1 + c2, dv1 + dv2, rel_tol=1e-9)}}
    ratio = max(r1, r2) / min(r1, r2)
    if ratio > 11.94:
        data["note"] = ("radius ratio above 11.94: a bi-elliptic transfer can need less delta-v (at a longer "
                        "time): compare with the bielliptic operation")
    return data


def bielliptic(body: str = "earth", altitude_1: Any = None, altitude_2: Any = None, altitude_b: Any = None,
               radius_1: Any = None, radius_2: Any = None, radius_b: Any = None) -> dict:
    """Bi-elliptic transfer through an intermediate apoapsis rb, compared with the Hohmann transfer."""
    b = _body(body)
    r1 = _radius(b, altitude_1, radius_1, "altitude_1")
    r2 = _radius(b, altitude_2, radius_2, "altitude_2")
    rb = _radius(b, altitude_b, radius_b, "altitude_b")
    if rb < max(r1, r2):
        raise AstronauticsError("the intermediate radius must be above both orbits")
    mu = b.gm
    a1, a2 = (r1 + rb) / 2, (r2 + rb) / 2
    dv1 = math.sqrt(mu * (2 / r1 - 1 / a1)) - math.sqrt(mu / r1)
    dv2 = math.sqrt(mu * (2 / rb - 1 / a2)) - math.sqrt(mu * (2 / rb - 1 / a1))
    dv3 = math.sqrt(mu * (2 / r2 - 1 / a2)) - math.sqrt(mu / r2)
    total = abs(dv1) + abs(dv2) + abs(dv3)
    tof = math.pi * (math.sqrt(a1 ** 3 / mu) + math.sqrt(a2 ** 3 / mu))
    ref = hohmann(body=body, radius_1=f"{r1} m", radius_2=f"{r2} m")
    return {"body": b.name, "dv_km_s": [abs(dv1) / 1e3, abs(dv2) / 1e3, abs(dv3) / 1e3], "dv_total_km_s": total / 1e3,
            "transfer_time_h": tof / 3600, "hohmann_dv_total_km_s": ref["dv_total_km_s"],
            "hohmann_time_h": ref["transfer_time_h"], "saves_km_s": ref["dv_total_km_s"] - total / 1e3,
            "method": "impulsive burns, " + TWO_BODY_NOTE}


def plane_change(delta_i: Any, velocity: Any = None, altitude: Any = None, body: str = "earth",
                 velocity_2: Any = None) -> dict:
    """Δv of a pure plane change (same speed), or combined with a speed change (velocity -> velocity_2)."""
    b = _body(body)
    di = deg(delta_i, "delta_i")
    v1 = qty(velocity, "velocity", "velocity") if velocity is not None else math.sqrt(b.gm / _radius(b, altitude))
    if velocity_2 is None:
        dv = 2 * v1 * math.sin(di / 2)
        check = math.sqrt(2 * v1 * v1 * (1 - math.cos(di)))
        return {"dv_km_s": dv / 1e3, "velocity_km_s": v1 / 1e3, "fraction_of_velocity": dv / v1,
                "check": {"method": "law of cosines", "dv_km_s": check / 1e3,
                          "agrees": math.isclose(dv, check, rel_tol=1e-9, abs_tol=1e-9)},
                "note": "plane changes are cheapest where the speed is lowest (apoapsis) and at the nodes"}
    v2 = qty(velocity_2, "velocity", "velocity_2")
    dv = math.sqrt(v1 * v1 + v2 * v2 - 2 * v1 * v2 * math.cos(di))
    separate = abs(v2 - v1) + 2 * min(v1, v2) * math.sin(di / 2)
    return {"dv_combined_km_s": dv / 1e3, "dv_separate_km_s": separate / 1e3, "saves_km_s": (separate - dv) / 1e3}


def lambert(r1: Any, r2: Any, tof: Any, body: str = "earth", prograde: bool = True) -> dict:
    """Lambert's problem: the conic from r1 to r2 in a time of flight (zero revolutions), with a propagation check."""
    b = _body(body)
    p1, p2 = vector(r1, "length", "r1"), vector(r2, "length", "r2")
    t = qty(tof, "time", "tof")
    v1, v2 = lambert_solve(b.gm, p1, p2, t, bool(prograde))
    el = state_to_elements(b.gm, p1, v1)
    reached, _ = propagate_universal(b.gm, p1, v1, t)
    miss = float(np.linalg.norm(reached - p2))
    return {"body": b.name, "v1_km_s": (v1 / 1e3).tolist(), "v2_km_s": (v2 / 1e3).tolist(),
            "a_km": el["a"] / 1e3, "e": el["e"], "i_deg": math.degrees(el["i"]),
            "method": "universal-variable Lambert solver, zero revolutions",
            "check": {"method": "r1, v1 propagated for the time of flight", "miss_distance_m": miss,
                      "agrees": miss < 1e-6 * float(np.linalg.norm(p2)) + 1.0}}


def j2(body: str = "earth", altitude: Any = None, a: Any = None, e: float = 0.0, inclination: Any = 0.0) -> dict:
    """Secular J2 drift of the node, the periapsis and the mean anomaly."""
    b = _body(body)
    if not b.j2:
        raise AstronauticsError(f"no J2 value for {b.name}")
    a_val = qty(a, "length", "a") if a is not None else _radius(b, altitude)
    inc = deg(inclination, "inclination")
    rates = j2_rates(b.gm, b.radius, b.j2, a_val, float(e), inc)
    return {"body": b.name, "j2": b.j2, "raan_drift_deg_day": math.degrees(rates["raan"]) * DAY,
            "argp_drift_deg_day": math.degrees(rates["argp"]) * DAY,
            "mean_anomaly_correction_deg_day": math.degrees(rates["mean_anomaly"]) * DAY,
            "critical_inclinations_deg": [63.4349, 116.5651],
            "note": "secular first-order J2 rates; argp is frozen at the critical inclinations (Molniya)"}


def sun_synchronous(altitude: Any = None, a: Any = None, e: float = 0.0, local_time: str = "") -> dict:
    """Inclination of a sun-synchronous Earth orbit (node precessing 360° per tropical year)."""
    b = BODIES["earth"]
    a_val = qty(a, "length", "a") if a is not None else _radius(b, altitude)
    n = math.sqrt(b.gm / a_val ** 3)
    p = a_val * (1 - float(e) ** 2)
    cos_i = -SUN_SYNC_RATE / (1.5 * n * b.j2 * (b.radius / p) ** 2)
    if not -1 <= cos_i <= 1:
        raise AstronauticsError("no sun-synchronous inclination at this altitude (too high for the Earth's J2)")
    inc = math.acos(cos_i)
    rates = j2_rates(b.gm, b.radius, b.j2, a_val, float(e), inc)
    data = {"inclination_deg": math.degrees(inc), "altitude_km": (a_val - b.radius) / 1e3,
            "period_min": TWO_PI / n / 60, "required_node_rate_deg_day": math.degrees(SUN_SYNC_RATE) * DAY,
            "check": {"method": "J2 node rate at this inclination", "raan_drift_deg_day":
                      math.degrees(rates["raan"]) * DAY, "agrees": math.isclose(rates["raan"], SUN_SYNC_RATE,
                                                                                rel_tol=1e-9)}}
    if local_time:
        data["local_time_of_node"] = str(local_time)
        data["note"] = "the local time of the node stays fixed; the beta angle and eclipses follow the seasons"
    return data


def repeat_ground_track(revolutions: int, days: int, inclination: Any = None, e: float = 0.0,
                        sun_synchronous: bool = False) -> dict:
    """Altitude of an Earth orbit whose ground track repeats after `revolutions` in `days` (J2 included)."""
    b = BODIES["earth"]
    revs, nd = int(revolutions), int(days)
    if revs <= 0 or nd <= 0:
        raise AstronauticsError("revolutions and days must be positive integers")
    ecc = float(e)
    inc = deg(inclination, "inclination") if inclination is not None else math.radians(98.0)
    a_val = (b.gm * (nd * SIDEREAL_DAY / revs / TWO_PI) ** 2) ** (1 / 3)
    for _ in range(100):
        if sun_synchronous:
            n0 = math.sqrt(b.gm / a_val ** 3)
            p = a_val * (1 - ecc * ecc)
            inc = math.acos(max(-1.0, min(1.0, -SUN_SYNC_RATE / (1.5 * n0 * b.j2 * (b.radius / p) ** 2))))
        rates = j2_rates(b.gm, b.radius, b.j2, a_val, ecc, inc)
        # repeat condition: revs nodal periods = nd days of the Earth relative to the node
        earth_rel = EARTH_ROTATION - rates["raan"]
        needed = revs * earth_rel / nd
        n_new = needed - rates["argp"] - rates["mean_anomaly"]
        a_new = (b.gm / n_new ** 2) ** (1 / 3)
        if abs(a_new - a_val) < 1e-4:
            a_val = a_new
            break
        a_val = a_new
    rates = j2_rates(b.gm, b.radius, b.j2, a_val, ecc, inc)
    nodal_rate = rates["n"] + rates["argp"] + rates["mean_anomaly"]
    nodal_period = TWO_PI / nodal_rate
    shift = (EARTH_ROTATION - rates["raan"]) * nodal_period
    return {"altitude_km": (a_val - b.radius) / 1e3, "inclination_deg": math.degrees(inc),
            "nodal_period_min": nodal_period / 60, "equator_shift_per_rev_km": shift * b.radius / 1e3,
            "ground_track_spacing_km": TWO_PI * b.radius / revs / 1e3,
            "check": {"method": "revolutions x nodal period vs days of the Earth relative to the node",
                      "repeat_days": revs * nodal_period * (EARTH_ROTATION - rates["raan"]) / TWO_PI,
                      "agrees": math.isclose(revs * nodal_period * (EARTH_ROTATION - rates["raan"]) / TWO_PI, nd,
                                             rel_tol=1e-6)}}


def synchronous(body: str = "earth") -> dict:
    """Synchronous (GEO for the Earth) orbit radius: period = sidereal rotation."""
    b = _body(body)
    if not b.rotation:
        raise AstronauticsError(f"no rotation rate for {b.name}")
    w = abs(b.rotation)
    a = (b.gm / w ** 2) ** (1 / 3)
    return {"body": b.name, "radius_km": a / 1e3, "altitude_km": (a - b.radius) / 1e3,
            "velocity_km_s": math.sqrt(b.gm / a) / 1e3, "period_s": TWO_PI / w,
            "check": {"method": "Kepler's third law", "period_s": TWO_PI * math.sqrt(a ** 3 / b.gm),
                      "agrees": math.isclose(TWO_PI * math.sqrt(a ** 3 / b.gm), TWO_PI / w, rel_tol=1e-9)}}


def molniya(perigee_altitude: Any = 500, period: Any = None) -> dict:
    """Molniya-type orbit: half a sidereal day, critical inclination 63.4° (argument of perigee frozen)."""
    b = BODIES["earth"]
    t = qty(period, "time", "period") if period is not None else SIDEREAL_DAY / 2
    a = (b.gm * (t / TWO_PI) ** 2) ** (1 / 3)
    rp = b.radius + qty(perigee_altitude, "length", "perigee_altitude")
    e = 1 - rp / a
    if e <= 0:
        raise AstronauticsError("the perigee is above the semi-major axis of this period")
    data = orbit(a=f"{a} m", e=e, inclination="63.4349 deg")
    data.update({"inclination_deg": 63.4349, "argument_of_perigee_deg": 270.0,
                 "note": "apogee over the northern hemisphere (argp 270°); about 2/3 of the period near apogee"})
    return data


def _eclipse(b: Body, r: float, beta: float) -> dict:
    beta_star = math.asin(b.radius / r)
    period = TWO_PI * math.sqrt(r ** 3 / b.gm)
    if abs(beta) >= beta_star:
        fraction = 0.0
    else:
        h = r - b.radius
        fraction = math.acos(math.sqrt(h * h + 2 * b.radius * h) / (r * math.cos(beta))) / math.pi
    return {"beta_deg": math.degrees(beta), "eclipse_fraction": fraction, "eclipse_min": fraction * period / 60,
            "sunlit_min": (1 - fraction) * period / 60, "beta_no_eclipse_deg": math.degrees(beta_star),
            "method": "cylindrical shadow, circular orbit"}


def eclipse(altitude: Any = None, radius: Any = None, beta: Any = 0.0, body: str = "earth") -> dict:
    """Eclipse duration per orbit of a circular orbit for a solar beta angle (cylindrical shadow)."""
    b = _body(body)
    r = _radius(b, altitude, radius)
    data = _eclipse(b, r, deg(beta, "beta"))
    data["max_eclipse_min"] = _eclipse(b, r, 0.0)["eclipse_min"]
    return data


def phasing(altitude: Any, phase_angle: Any, revolutions: int = 1, body: str = "earth") -> dict:
    """Co-orbital rendezvous: phasing orbit to catch (or wait for) a target ahead by phase_angle on a circle."""
    b = _body(body)
    r = _radius(b, altitude)
    phi = deg(phase_angle, "phase_angle")
    k = max(1, int(revolutions))
    t_target = TWO_PI * math.sqrt(r ** 3 / b.gm)
    t_phase = t_target * (k * TWO_PI - phi) / (k * TWO_PI)
    a_ph = (b.gm * (t_phase / TWO_PI) ** 2) ** (1 / 3)
    v_c = math.sqrt(b.gm / r)
    v_ph = math.sqrt(b.gm * (2 / r - 1 / a_ph))
    other = 2 * a_ph - r
    data = {"phasing_period_min": t_phase / 60, "phasing_a_km": a_ph / 1e3, "dv_each_burn_km_s": abs(v_ph - v_c) / 1e3,
            "dv_total_km_s": 2 * abs(v_ph - v_c) / 1e3, "time_s": k * t_phase,
            "other_apsis_altitude_km": (other - b.radius) / 1e3,
            "note": "target ahead (positive phase angle): a lower, faster phasing orbit"}
    data["warnings"] = _warnings(b, min(r, other))
    return data


def _cw_matrix(n: float, t: float) -> np.ndarray:
    s, c = math.sin(n * t), math.cos(n * t)
    return np.array([
        [4 - 3 * c, 0, 0, s / n, 2 * (1 - c) / n, 0],
        [6 * (s - n * t), 1, 0, -2 * (1 - c) / n, (4 * s - 3 * n * t) / n, 0],
        [0, 0, c, 0, 0, s / n],
        [3 * n * s, 0, 0, c, 2 * s, 0],
        [-6 * n * (1 - c), 0, 0, -2 * s, 4 * c - 3, 0],
        [0, 0, -n * s, 0, 0, c]])


def cw_rendezvous(target_altitude: Any, position: Any, time: Any, velocity: Any = None, body: str = "earth") -> dict:
    """
    Clohessy-Wiltshire (Hill) relative motion about a circular target orbit, frame x radial, y along-track,
    z cross-track (bare numbers: metres and m/s): the two burns that bring the chaser
    to the target in `time`, and its free drift if velocity is given.
    """
    b = _body(body)
    r = _radius(b, target_altitude, None, "target_altitude")
    n = math.sqrt(b.gm / r ** 3)
    x0 = vector(position, "length_m", "position")
    v0 = vector(velocity, "velocity_m", "velocity") if velocity is not None else np.zeros(3)
    t = qty(time, "time", "time")
    phi = _cw_matrix(n, t)
    rr, rv, vr, vv = phi[:3, :3], phi[:3, 3:], phi[3:, :3], phi[3:, 3:]
    if abs(np.linalg.det(rv)) < 1e-12:
        raise AstronauticsError("singular transfer time (a multiple of the orbital period): choose another time")
    v_needed = np.linalg.solve(rv, -rr @ x0)
    v_arrival = vr @ x0 + vv @ v_needed
    dv1 = v_needed - v0
    final = phi @ np.concatenate([x0, v_needed])
    drift = phi @ np.concatenate([x0, v0])
    return {"target_period_min": TWO_PI / n / 60, "mean_motion_rad_s": n,
            "dv1_m_s": dv1.tolist(), "dv1_norm_m_s": float(np.linalg.norm(dv1)),
            "dv2_m_s": (-v_arrival).tolist(), "dv2_norm_m_s": float(np.linalg.norm(v_arrival)),
            "dv_total_m_s": float(np.linalg.norm(dv1) + np.linalg.norm(v_arrival)),
            "free_drift_position_after_m": drift[:3].tolist(),
            "frame": "x radial (up), y along-track, z cross-track (LVLH / Hill), metres",
            "method": "Clohessy-Wiltshire equations (circular target, close range, linear)",
            "check": {"method": "state transition of the solution reaches the target", "miss_m":
                      float(np.linalg.norm(final[:3])), "agrees": float(np.linalg.norm(final[:3])) < 1e-6 *
                      max(1.0, float(np.linalg.norm(x0)))},
            "warnings": (["the separation exceeds ~1% of the orbit radius: the linear CW model loses accuracy"]
                         if float(np.linalg.norm(x0)) > 0.01 * r else [])}
