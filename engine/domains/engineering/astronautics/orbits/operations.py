"""Propagation, ground tracks, coverage, Walker constellations, decay, station keeping, solar pressure."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from engine.domains.engineering.astronautics import AstronauticsError
from engine.domains.engineering.astronautics.bodies import (BODIES, DAY, EARTH_ROTATION, SOLAR_CONSTANT, Body, iso_date, julian_date)
from engine.domains.engineering.astronautics.quantities import deg, qty

from engine.domains.engineering.astronautics.orbits.common import (
    DRAG_NOTE,
    LIGHT_SPEED,
    TWO_BODY_NOTE,
    TWO_PI,
    _body,
    _radius,
)
from engine.domains.engineering.astronautics.orbits.mechanics import (
    density,
    eccentric_from_true,
    eci_to_geodetic,
    elements_to_state,
    kepler_E,
    true_from_eccentric,
)
from engine.domains.engineering.astronautics.orbits.design import _elements_in, j2_rates


def _secular_states(b: Body, a: float, e: float, inc: float, raan: float, argp: float, m0: float, times: np.ndarray,
                    use_j2: bool) -> list[tuple[np.ndarray, np.ndarray]]:
    rates = j2_rates(b.gm, b.radius, b.j2, a, e, inc) if (use_j2 and b.j2) else \
        {"raan": 0.0, "argp": 0.0, "mean_anomaly": 0.0, "n": math.sqrt(b.gm / a ** 3)}
    out = []
    for t in times:
        m = m0 + (rates["n"] + rates["mean_anomaly"]) * t
        nu = true_from_eccentric(kepler_E(m, e), e)
        out.append(elements_to_state(b.gm, a, e, inc, raan + rates["raan"] * t, argp + rates["argp"] * t, nu))
    return out


def _orbit_input(args: dict, b: Body) -> tuple[float, float, float, float, float, float, float]:
    """(a, e, i, raan, argp, M0, epoch JD) from a TLE or from elements + epoch."""
    if args.get("tle"):
        from engine.domains.engineering.astronautics.formats import parse_tle

        sat = parse_tle(str(args["tle"]))[0]
        n = sat["mean_motion_rev_day"] * TWO_PI / DAY
        a = (b.gm / n ** 2) ** (1 / 3)
        return (a, sat["e"], math.radians(sat["i_deg"]), math.radians(sat["raan_deg"]),
                math.radians(sat["argp_deg"]), math.radians(sat["mean_anomaly_deg"]), sat["epoch_jd"])
    a, e, inc, raan, argp, nu = _elements_in(b, args)
    if e >= 1:
        raise AstronauticsError("propagation of closed orbits only (e < 1)")
    big_e = eccentric_from_true(nu, e)
    m0 = big_e - e * math.sin(big_e)
    epoch = julian_date(args.get("epoch") or "2000-01-01T12:00:00Z")
    return a, e, inc, raan, argp, m0, epoch


def _times(duration: Any, step: Any, period: float, default_orbits: float = 1.0,
           max_points: int = 20000) -> np.ndarray:
    total = qty(duration, "time", "duration") if duration is not None else default_orbits * period
    dt = qty(step, "time", "step") if step is not None else max(1.0, period / 180)
    if total <= 0 or dt <= 0:
        raise AstronauticsError("duration and step must be positive")
    count = int(total / dt) + 1
    if count > max_points:
        raise AstronauticsError(f"{count} points: use a larger step (at most {max_points} points)")
    return np.linspace(0.0, (count - 1) * dt, count)


def propagate(body: str = "earth", duration: Any = None, step: Any = None, j2: bool = True, tle: str = "",
              epoch: Any = None, **elements: Any) -> dict:
    """States over time from elements or a TLE: two-body + secular J2 (mean elements), sampled."""
    b = _body(body)
    a, e, inc, raan, argp, m0, jd0 = _orbit_input({**elements, "tle": tle, "epoch": epoch}, b)
    period = TWO_PI * math.sqrt(a ** 3 / b.gm)
    times = _times(duration, step, period)
    states = _secular_states(b, a, e, inc, raan, argp, m0, times, bool(j2))
    rows = [{"t_s": float(t), "time": iso_date(jd0 + t / DAY), "r_km": (r / 1e3).tolist(), "v_km_s": (v / 1e3).tolist()}
            for t, (r, v) in zip(times, states)]
    shown = rows if len(rows) <= 40 else rows[:: max(1, len(rows) // 40)]
    return {"body": b.name, "points": len(rows), "epoch": iso_date(jd0), "period_min": period / 60,
            "states_sample": shown, "_rows": rows, "_times": times, "_states": states, "_jd0": jd0,
            "method": ("two-body + secular J2 on mean elements" if j2 and b.j2 else TWO_BODY_NOTE) +
                      (" (from a TLE: SGP4 is the consistent propagator for TLEs — use run_python with sgp4 for "
                       "precision; this approximation drifts by km per day)" if tle else "")}


def ground_track(duration: Any = None, step: Any = None, tle: str = "", epoch: Any = None, j2: bool = True,
                 **elements: Any) -> dict:
    """Latitude / longitude of the sub-satellite point over time (Earth orbits)."""
    b = BODIES["earth"]
    prop = propagate("earth", duration if duration is not None else None, step, j2, tle, epoch, **elements)
    jd0 = prop["_jd0"]
    points = []
    for t, (r, _v) in zip(prop["_times"], prop["_states"]):
        lat, lon, height = eci_to_geodetic(r, jd0 + t / DAY)
        points.append({"t_s": float(t), "time": iso_date(jd0 + t / DAY), "lat_deg": lat, "lon_deg": lon,
                       "altitude_km": height / 1e3})
    a = (b.gm * (prop["period_min"] * 60 / TWO_PI) ** 2) ** (1 / 3)
    shift = math.degrees(EARTH_ROTATION * prop["period_min"] * 60)
    shown = points if len(points) <= 30 else points[:: max(1, len(points) // 30)]
    return {"points": len(points), "epoch": prop["epoch"], "period_min": prop["period_min"],
            "westward_shift_per_orbit_deg": shift, "max_latitude_deg": max(abs(p["lat_deg"]) for p in points),
            "track_sample": shown, "_points": points, "a_km": a / 1e3, "method": prop["method"] +
            "; Earth rotation from GMST (IAU 1982), WGS 84 geodetic latitude"}


def coverage(altitude: Any, min_elevation: Any = 10.0, body: str = "earth") -> dict:
    """Footprint of a satellite: Earth central angle, nadir angle, swath, maximum slant range, area (spherical)."""
    b = _body(body)
    r = _radius(b, altitude)
    eps = deg(min_elevation, "min_elevation")
    rho = math.asin(b.radius / r)                       # angular radius of the body seen from the satellite
    eta = math.asin(math.cos(eps) * math.sin(rho))       # nadir angle
    lam = math.pi / 2 - eps - eta                         # Earth central angle
    slant = b.radius * math.sin(lam) / math.sin(eta) if eta > 0 else r - b.radius
    area = TWO_PI * b.radius ** 2 * (1 - math.cos(lam))
    # check: law of cosines in the triangle centre - satellite - target
    check = math.sqrt(b.radius ** 2 + r * r - 2 * b.radius * r * math.cos(lam))
    return {"earth_central_angle_deg": math.degrees(lam), "nadir_angle_deg": math.degrees(eta),
            "swath_width_km": 2 * lam * b.radius / 1e3, "max_slant_range_km": slant / 1e3,
            "footprint_area_km2": area / 1e6, "fraction_of_surface": area / (4 * math.pi * b.radius ** 2),
            "horizon_angular_radius_deg": math.degrees(rho), "method": "spherical body (SMAD ch. 5)",
            "check": {"method": "law of cosines", "slant_range_km": check / 1e3,
                      "agrees": math.isclose(check, slant, rel_tol=1e-9)}}


def walker(total: int, planes: int, phasing: int, inclination: Any, altitude: Any) -> dict:
    """Walker delta constellation i: T/P/F — right ascension and mean anomaly of every satellite."""
    t, p, f = int(total), int(planes), int(phasing)
    if t <= 0 or p <= 0 or t % p:
        raise AstronauticsError("total must be a positive multiple of planes")
    if not 0 <= f < p:
        raise AstronauticsError("phasing F must be 0 .. planes-1")
    per_plane = t // p
    inc = deg(inclination, "inclination")
    b = BODIES["earth"]
    r = _radius(b, altitude)
    sats = []
    for plane in range(p):
        for k in range(per_plane):
            sats.append({"plane": plane + 1, "slot": k + 1, "raan_deg": 360.0 * plane / p,
                         "mean_anomaly_deg": (360.0 * k / per_plane + 360.0 * f * plane / t) % 360})
    period = TWO_PI * math.sqrt(r ** 3 / b.gm)
    return {"pattern": f"{math.degrees(inc):.4g}°: {t}/{p}/{f}", "satellites_per_plane": per_plane,
            "period_min": period / 60, "in_plane_spacing_deg": 360.0 / per_plane,
            "inter_plane_phase_deg": 360.0 * f / t, "satellites": sats,
            "coverage_10deg": coverage(altitude=f"{(r - b.radius) / 1e3} km", min_elevation=10.0)}


def decay(altitude: Any = None, perigee_altitude: Any = None, apogee_altitude: Any = None, mass: Any = None,
          area: Any = None, cd: float = 2.2, ballistic_coefficient: Any = None, max_years: float = 200.0) -> dict:
    """Orbital lifetime estimate (circularised orbit, drag only, exponential static atmosphere)."""
    b = BODIES["earth"]
    if ballistic_coefficient is not None:
        bc = float(str(ballistic_coefficient).split()[0])          # kg/m²
    else:
        if mass is None or area is None:
            raise AstronauticsError("give mass and area (and cd, default 2.2) or ballistic_coefficient m/(Cd·A) "
                                    "in kg/m²")
        bc = qty(mass, "mass", "mass") / (float(cd) * qty(area, "area", "area"))
    if perigee_altitude is not None and apogee_altitude is not None:
        h0 = (qty(perigee_altitude, "length", "perigee_altitude") + qty(apogee_altitude, "length",
                                                                        "apogee_altitude")) / 2
    elif altitude is not None:
        h0 = qty(altitude, "length", "altitude")
    else:
        raise AstronauticsError("give altitude (circular) or perigee_altitude + apogee_altitude")
    a = b.radius + h0
    t = 0.0
    history = [(0.0, h0)]
    limit = float(max_years) * 365.25 * DAY
    while a - b.radius > 120e3 and t < limit:
        h = a - b.radius
        rate = -math.sqrt(b.gm * a) * density(h) / bc       # da/dt for a circular orbit
        dt = min(max(abs(0.002 * h / rate), 60.0), 30 * DAY)   # at most 0.2 % of the altitude per step
        a += rate * dt
        t += dt
        if not history or t - history[-1][0] > max(DAY, t / 200):
            history.append((t, a - b.radius))
    history.append((t, a - b.radius))
    reentered = a - b.radius <= 120e3
    years = t / (365.25 * DAY)
    data = {"initial_altitude_km": h0 / 1e3, "ballistic_coefficient_kg_m2": bc,
            "lifetime_days": t / DAY if reentered else None, "lifetime_years": years if reentered else None,
            "reenters": reentered, "method": DRAG_NOTE + "; circularised orbit (mean altitude); re-entry taken at "
            "120 km", "_history": history}
    if not reentered:
        data["note"] = f"still above 120 km after {max_years:g} years (the limit of this estimate)"
    elif years > 25:
        data["warnings"] = ["lifetime above 25 years: does not meet the IADC / ISO 24113 25-year guideline (the "
                            "ESA Zero Debris approach and the FCC 5-year rule are stricter): plan a deorbit"]
    elif years > 5:
        data["note"] = "lifetime above 5 years: check the FCC 5-year rule (US licences) and ESA's Zero Debris rules"
    return data


def station_keeping(altitude: Any, mass: Any, area: Any, cd: float = 2.2, years: float = 1.0,
                    isp: Any = None) -> dict:
    """Δv per year to hold a circular orbit against drag (and propellant mass when isp is given)."""
    b = BODIES["earth"]
    r = _radius(b, altitude)
    m = qty(mass, "mass", "mass")
    a_area = qty(area, "area", "area")
    v = math.sqrt(b.gm / r)
    acc = 0.5 * density(r - b.radius) * v * v * float(cd) * a_area / m
    dv_year = acc * 365.25 * DAY
    data = {"drag_acceleration_m_s2": acc, "dv_per_year_m_s": dv_year, "dv_total_m_s": dv_year * float(years),
            "decay_rate_km_per_day_uncorrected": (2 * acc * r / v) * DAY / 1e3, "method": DRAG_NOTE}
    if isp is not None:
        ve = qty(isp, "time", "isp") * 9.80665
        data["propellant_kg"] = m * (1 - math.exp(-dv_year * float(years) / ve))
    return data


def solar_pressure(area: Any, mass: Any, reflectivity: float = 0.3, distance_au: float = 1.0) -> dict:
    """Solar radiation pressure acceleration on a flat plate facing the Sun (cannonball approximation)."""
    pressure = SOLAR_CONSTANT / LIGHT_SPEED / float(distance_au) ** 2
    acc = pressure * (1 + float(reflectivity)) * qty(area, "area", "area") / qty(mass, "mass", "mass")
    return {"pressure_N_m2": pressure, "acceleration_m_s2": acc, "dv_per_year_m_s": acc * 365.25 * DAY,
            "note": "upper bound (Sun-facing, no eclipses); real attitude and eclipses reduce it"}
