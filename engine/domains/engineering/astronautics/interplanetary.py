"""
Interplanetary mission design with patched conics: planet positions (JPL approximate elements, bodies.py),
Hohmann-type transfers between planets with the departure and capture burns, launch windows from the planets'
actual positions, porkchop grids (Lambert's problem over departure dates x times of flight), gravity assists,
spheres of influence, escape and capture burns, and the Earth-Moon transfer.

Accuracy: mission-design level (planet positions to a few arcminutes, zero-revolution Lambert arcs, impulsive
burns, spheres of influence of zero size). Precise trajectories need SPICE kernels (spiceypy), Orekit or GMAT —
said in every result.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from engine.core.checks import unverified_check
from engine.domains.engineering.astronautics import AstronauticsError
from engine.domains.engineering.astronautics import bodies as _bodies
from engine.domains.engineering.astronautics.bodies import (AU, BODIES, DAY, MOON_DISTANCE, OBLIQUITY_J2000, SOURCES, body,
                                        heliocentric, iso_date, julian_date, planet_table)
from engine.domains.engineering.astronautics.orbits import lambert_solve
from engine.domains.engineering.astronautics.quantities import qty

PATCHED_CONICS = ("patched conics, impulsive burns, planets on JPL approximate elements (Standish): mission-design "
                  "accuracy; precise trajectories need SPICE / Orekit / GMAT")
MU_SUN = BODIES["sun"].gm


def _planet(name: str):
    b = body(name)
    if not b.sun_distance:
        raise AstronauticsError(f"{b.name} is not a planet with a heliocentric orbit here")
    return b


def _ecliptic_to_equatorial(vector: np.ndarray) -> np.ndarray:
    c, s = math.cos(OBLIQUITY_J2000), math.sin(OBLIQUITY_J2000)
    return np.array([vector[0], c * vector[1] - s * vector[2], s * vector[1] + c * vector[2]])


def _astropy_check(planet: str, jd: float, r_ecl: np.ndarray) -> dict | None:
    """Independent position from astropy's built-in ephemeris (VSOP87 / erfa), when astropy is importable."""
    try:
        from astropy.coordinates import get_body_barycentric
        from astropy.time import Time
    except Exception:
        return None
    try:
        when = Time(jd, format="jd", scale="tdb")
        name = "earth-moon-barycenter" if planet == "earth" else planet
        if planet == "earth":
            earth = get_body_barycentric("earth", when)
            moon = get_body_barycentric("moon", when)
            ratio = BODIES["moon"].gm / (BODIES["earth"].gm + BODIES["moon"].gm)
            target = earth.xyz.to_value("m") * (1 - ratio) + moon.xyz.to_value("m") * ratio
        else:
            target = get_body_barycentric(name, when).xyz.to_value("m")
        sun = get_body_barycentric("sun", when).xyz.to_value("m")
        other = np.asarray(target) - np.asarray(sun)
    except Exception:
        return None
    mine = _ecliptic_to_equatorial(r_ecl)
    angle = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(mine, other)) /
                                                 (np.linalg.norm(mine) * np.linalg.norm(other))))))
    return {"method": "astropy built-in ephemeris (independent)", "angle_difference_deg": angle,
            "distance_difference_AU": float(abs(np.linalg.norm(mine) - np.linalg.norm(other)) / AU),
            "agrees": angle < 0.5}


def planet_position(planet: str = "mars", date: Any = None) -> dict:
    """Heliocentric position and velocity of a planet at a date (ecliptic J2000), with an astropy check."""
    b = _planet(planet)
    jd = julian_date(date or "2000-01-01T12:00:00Z")
    r, v = heliocentric(b.key, jd)
    data = {"planet": b.name, "date": iso_date(jd), "r_AU": (r / AU).tolist(), "distance_AU": float(np.linalg.norm(r)
                                                                                                  / AU),
            "v_km_s": (v / 1e3).tolist(), "speed_km_s": float(np.linalg.norm(v) / 1e3),
            "ecliptic_longitude_deg": math.degrees(math.atan2(r[1], r[0])) % 360,
            "frame": "heliocentric ecliptic, mean equinox J2000", "source": SOURCES["elements"]}
    if b.key == "earth":
        data["note"] = "Earth = the Earth-Moon barycentre in these elements"
    check = _astropy_check(b.key, jd, r)
    if check:
        data["check"] = check
    return data


def planets(date: Any = None) -> dict:
    jd = julian_date(date or "2000-01-01T12:00:00Z")
    return {"date": iso_date(jd), "planets": planet_table(jd), "source": SOURCES["elements"]}


def _burn_from_orbit(mu: float, radius: float, v_inf: float) -> float:
    """Δv from a circular orbit of radius to a hyperbola with excess speed v_inf (or the reverse, capture)."""
    return math.sqrt(v_inf * v_inf + 2 * mu / radius) - math.sqrt(mu / radius)


def transfer(departure: str = "earth", arrival: str = "mars", parking_altitude: Any = 300,
             capture_altitude: Any = None, capture_apoapsis_altitude: Any = None, date: Any = None) -> dict:
    """Hohmann transfer between two planets (circular coplanar mean orbits): v-infinity, C3, burns, time, window."""
    p1, p2 = _planet(departure), _planet(arrival)
    if p1.key == p2.key:
        raise AstronauticsError("departure and arrival are the same planet")
    r1, r2 = p1.sun_distance, p2.sun_distance
    at = (r1 + r2) / 2
    v1, v2 = math.sqrt(MU_SUN / r1), math.sqrt(MU_SUN / r2)
    vinf1 = abs(math.sqrt(MU_SUN * (2 / r1 - 1 / at)) - v1)
    vinf2 = abs(v2 - math.sqrt(MU_SUN * (2 / r2 - 1 / at)))
    tof = math.pi * math.sqrt(at ** 3 / MU_SUN)
    rp1 = p1.radius + qty(parking_altitude, "length", "parking_altitude")
    dv_dep = _burn_from_orbit(p1.gm, rp1, vinf1)
    t1, t2 = 2 * math.pi * math.sqrt(r1 ** 3 / MU_SUN), 2 * math.pi * math.sqrt(r2 ** 3 / MU_SUN)
    synodic = 1 / abs(1 / t1 - 1 / t2)
    phase = math.pi - (2 * math.pi / t2) * tof               # arrival planet ahead of departure planet at launch
    data = {"departure": p1.name, "arrival": p2.name, "transfer_time_days": tof / DAY,
            "v_infinity_departure_km_s": vinf1 / 1e3, "c3_km2_s2": (vinf1 / 1e3) ** 2,
            "dv_departure_from_parking_km_s": dv_dep / 1e3, "parking_orbit_altitude_km": (rp1 - p1.radius) / 1e3,
            "v_infinity_arrival_km_s": vinf2 / 1e3, "synodic_period_days": synodic / DAY,
            "phase_angle_at_launch_deg": math.degrees(phase) % 360, "method": PATCHED_CONICS}
    if capture_altitude is not None:
        rp2 = p2.radius + qty(capture_altitude, "length", "capture_altitude")
        if capture_apoapsis_altitude is not None:
            ra2 = p2.radius + qty(capture_apoapsis_altitude, "length", "capture_apoapsis_altitude")
            a_cap = (rp2 + ra2) / 2
            dv_cap = math.sqrt(vinf2 ** 2 + 2 * p2.gm / rp2) - math.sqrt(p2.gm * (2 / rp2 - 1 / a_cap))
        else:
            dv_cap = _burn_from_orbit(p2.gm, rp2, vinf2)
        data["dv_capture_km_s"] = dv_cap / 1e3
        data["dv_total_km_s"] = (dv_dep + dv_cap) / 1e3
    if date is not None:
        data["next_window"] = _window(p1.key, p2.key, julian_date(date), phase, synodic)
    return data


def _window(k1: str, k2: str, jd0: float, phase: float, synodic: float) -> dict:
    """First date after jd0 when the actual phase angle (ecliptic longitudes) reaches the Hohmann phase."""
    def error(jd: float) -> float:
        r1, _ = heliocentric(k1, jd)
        r2, _ = heliocentric(k2, jd)
        diff = math.atan2(r2[1], r2[0]) - math.atan2(r1[1], r1[0]) - phase
        return (diff + math.pi) % (2 * math.pi) - math.pi

    step = 2.0
    jd = jd0
    previous = error(jd)
    end = jd0 + synodic / DAY * 1.05
    while jd < end:
        nxt = error(jd + step)
        if previous < 0 <= nxt or (previous > 0 >= nxt and abs(previous - nxt) < math.pi):
            low, high = jd, jd + step
            for _ in range(40):
                mid = (low + high) / 2
                if (error(low) < 0) == (error(mid) < 0):
                    low = mid
                else:
                    high = mid
            return {"launch_date": iso_date((low + high) / 2), "method": "Hohmann phase angle reached by the "
                    "planets' actual positions (real windows differ by weeks: check with a porkchop plot)"}
        previous, jd = nxt, jd + step
    return {"launch_date": None, "note": "no window found within one synodic period"}


def porkchop(departure: str = "earth", arrival: str = "mars", departure_start: Any = None,
             departure_end: Any = None, tof_min: Any = "120 d", tof_max: Any = "360 d", steps: int = 40) -> dict:
    """Grid of Lambert transfers: C3 at departure and v-infinity at arrival per departure date and flight time."""
    p1, p2 = _planet(departure), _planet(arrival)
    if not departure_start or not departure_end:
        raise AstronauticsError("give departure_start and departure_end (ISO dates)")
    jd_a, jd_b = julian_date(departure_start), julian_date(departure_end)
    t_a, t_b = qty(tof_min, "time", "tof_min"), qty(tof_max, "time", "tof_max")
    if jd_b <= jd_a or t_b <= t_a:
        raise AstronauticsError("the departure interval and the flight-time interval must be increasing")
    n = max(5, min(int(steps), 120))
    departures = np.linspace(jd_a, jd_b, n)
    flights = np.linspace(t_a, t_b, n)
    c3 = np.full((n, n), np.nan)
    vinf_arr = np.full((n, n), np.nan)
    for i, jd in enumerate(departures):
        r1, v1p = heliocentric(p1.key, jd)
        for j, tof in enumerate(flights):
            r2, v2p = heliocentric(p2.key, jd + tof / DAY)
            try:
                v1, v2 = lambert_solve(MU_SUN, r1, r2, tof, True)
            except AstronauticsError:
                continue
            c3[j, i] = float(np.linalg.norm(v1 - v1p)) ** 2 / 1e6
            vinf_arr[j, i] = float(np.linalg.norm(v2 - v2p)) / 1e3
    if np.all(np.isnan(c3)):
        raise AstronauticsError("no transfer found in this grid")
    j, i = np.unravel_index(np.nanargmin(c3), c3.shape)
    total = np.sqrt(c3) + vinf_arr
    jt, it = np.unravel_index(np.nanargmin(total), total.shape)
    return {"departure": p1.name, "arrival": p2.name, "grid": f"{n} x {n}",
            "min_c3": {"departure_date": iso_date(departures[i]), "flight_days": flights[j] / DAY,
                       "arrival_date": iso_date(departures[i] + flights[j] / DAY), "c3_km2_s2": float(c3[j, i]),
                       "v_infinity_arrival_km_s": float(vinf_arr[j, i])},
            "min_total_v_infinity": {"departure_date": iso_date(departures[it]), "flight_days": flights[jt] / DAY,
                                     "c3_km2_s2": float(c3[jt, it]),
                                     "v_infinity_arrival_km_s": float(vinf_arr[jt, it])},
            "method": "zero-revolution prograde Lambert arcs; " + PATCHED_CONICS,
            "_departures": departures, "_flights": flights, "_c3": c3, "_vinf": vinf_arr}


def flyby(planet: str, v_infinity: Any, periapsis_altitude: Any) -> dict:
    """Gravity assist: turn angle and the maximum velocity change of the hyperbolic flyby."""
    b = body(planet)
    vinf = qty(v_infinity, "velocity", "v_infinity")
    rp = b.radius + qty(periapsis_altitude, "length", "periapsis_altitude")
    e = 1 + rp * vinf * vinf / b.gm
    delta = 2 * math.asin(1 / e)
    dv = 2 * vinf * math.sin(delta / 2)
    return {"planet": b.name, "turn_angle_deg": math.degrees(delta), "dv_max_km_s": dv / 1e3, "e": e,
            "v_periapsis_km_s": math.sqrt(vinf * vinf + 2 * b.gm / rp) / 1e3,
            # 2 v∞ sin(δ/2) is 2 v∞ / e because sin(δ/2) = 1/e: the same formula
            "check": unverified_check("patched-conic hyperbola closed forms; no second method"),
            "warnings": ["the periapsis is below the surface"] if rp < b.radius else [],
            "note": "the heliocentric gain depends on the geometry: at most dv_max, in the plane of the flyby"}


def sphere_of_influence(planet: str) -> dict:
    """Laplace sphere of influence and Hill sphere of a planet (or of the Moon around the Earth)."""
    b = body(planet)
    if b.key == "moon":
        a, big = MOON_DISTANCE, BODIES["earth"].gm
    elif b.sun_distance:
        a, big = b.sun_distance, MU_SUN
    else:
        raise AstronauticsError("a planet or the Moon")
    return {"body": b.name, "soi_km": a * (b.gm / big) ** 0.4 / 1e3, "hill_km": a * (b.gm / (3 * big)) ** (1 / 3) / 1e3,
            "soi_in_radii": a * (b.gm / big) ** 0.4 / b.radius}


def escape(body: str = "earth", altitude: Any = 300, v_infinity: Any = None, c3: float | None = None) -> dict:
    """Δv from a circular parking orbit to escape with a given v-infinity or C3 (km²/s²); 0 = parabolic."""
    b = _bodies.body(body)
    r = b.radius + qty(altitude, "length", "altitude")
    if c3 is not None:
        vinf = math.sqrt(max(0.0, float(c3))) * 1e3
    elif v_infinity is not None:
        vinf = qty(v_infinity, "velocity", "v_infinity")
    else:
        vinf = 0.0
    dv = _burn_from_orbit(b.gm, r, vinf)
    return {"body": b.name, "dv_km_s": dv / 1e3, "v_circular_km_s": math.sqrt(b.gm / r) / 1e3,
            "v_escape_km_s": math.sqrt(2 * b.gm / r) / 1e3, "c3_km2_s2": (vinf / 1e3) ** 2,
            "v_periapsis_hyperbola_km_s": math.sqrt(vinf ** 2 + 2 * b.gm / r) / 1e3}


def moon_transfer(parking_altitude: Any = 300, lunar_orbit_altitude: Any = 100) -> dict:
    """Earth-Moon Hohmann-type transfer with patched conics: TLI, flight time, lunar orbit insertion."""
    earth, moon = BODIES["earth"], BODIES["moon"]
    r1 = earth.radius + qty(parking_altitude, "length", "parking_altitude")
    rm = MOON_DISTANCE
    at = (r1 + rm) / 2
    tli = math.sqrt(earth.gm * (2 / r1 - 1 / at)) - math.sqrt(earth.gm / r1)
    v_apogee = math.sqrt(earth.gm * (2 / rm - 1 / at))
    v_moon = math.sqrt((earth.gm + moon.gm) / rm)
    vinf = abs(v_moon - v_apogee)
    rlo = moon.radius + qty(lunar_orbit_altitude, "length", "lunar_orbit_altitude")
    loi = _burn_from_orbit(moon.gm, rlo, vinf)
    tof = math.pi * math.sqrt(at ** 3 / earth.gm)
    return {"tli_dv_km_s": tli / 1e3, "flight_time_days": tof / DAY, "v_infinity_at_moon_km_s": vinf / 1e3,
            "loi_dv_km_s": loi / 1e3, "dv_total_km_s": (tli + loi) / 1e3,
            "method": "Hohmann to the Moon's mean distance + capture into a circular lunar orbit (patched conics, "
                      "the Moon's gravity ignored before its sphere of influence): real TLI ~3.1 km/s, LOI depends "
                      "on the trajectory (free return, NRHO...)"}
