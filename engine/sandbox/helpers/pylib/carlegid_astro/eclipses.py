"""
carlegid_astro eclipses: solar and lunar eclipses found from the shadow axis, the central line, local
circumstances and obscuration.
"""

from __future__ import annotations

import math

import numpy as np

from carlegid_astro.bodies import moon_phases
from carlegid_astro.core import (
    EARTH_RADIUS_KM,
    K_PENUMBRA,
    K_UMBRA,
    SUN_RADIUS_KM,
    WGS84_A,
    WGS84_B,
    AstroError,
    Place,
    _times,
    duration,
    iso_utc,
    note,
    parse_time,
    stamp,
)
from carlegid_astro.sky import _crossings, _minimum, altaz

# --------------------------------------------------------------------------- #
# Eclipses
# --------------------------------------------------------------------------- #

def _geocentric_km(name: str, times) -> np.ndarray:
    import astropy.units as u
    from astropy.coordinates import get_body
    return np.atleast_2d(get_body(name, times).cartesian.xyz.to_value(u.km).T)


def _shadow_axis(times):
    """Sun and Moon geocentric vectors (km) and the axis of the Moon's shadow (unit vector Sun -> Moon)."""
    sun, moon = _geocentric_km("sun", times), _geocentric_km("moon", times)
    axis = moon - sun
    axis /= np.linalg.norm(axis, axis=1)[:, None]
    return sun, moon, axis


def _axis_distance(times) -> np.ndarray:
    """Distance (Earth radii) of the Earth's centre from the shadow axis (gamma, without sign)."""
    sun, moon, axis = _shadow_axis(times)
    foot = moon - np.sum(moon * axis, axis=1)[:, None] * axis
    return np.linalg.norm(foot, axis=1) / EARTH_RADIUS_KM


def solar_eclipse_at(t_conjunction, place: Place | None = None) -> dict | None:
    """The solar eclipse around a new moon (None when there is none): type, greatest eclipse, gamma, magnitude."""
    import astropy.units as u
    from astropy.coordinates import GCRS, ITRS, CartesianRepresentation, EarthLocation

    t, gamma_abs = _minimum(_axis_distance, t_conjunction - 5 * u.hour, t_conjunction + 5 * u.hour, 10.0)
    sun, moon, axis = _shadow_axis(t)
    sun, moon, axis = sun[0], moon[0], axis[0]
    s = -float(np.dot(moon, axis))                      # Moon -> fundamental plane along the axis (km)
    foot = moon + s * axis
    sign = 1 if foot[2] >= 0 else -1
    gamma = sign * gamma_abs
    d_sm = float(np.linalg.norm(moon - sun))
    tan_f1 = math.tan(math.asin((SUN_RADIUS_KM + K_PENUMBRA * EARTH_RADIUS_KM) / d_sm))
    tan_f2 = math.tan(math.asin((SUN_RADIUS_KM - K_UMBRA * EARTH_RADIUS_KM) / d_sm))
    l1 = (K_PENUMBRA * EARTH_RADIUS_KM + s * tan_f1) / EARTH_RADIUS_KM      # penumbra radius on the plane (Earth radii)
    l2 = (K_UMBRA * EARTH_RADIUS_KM - s * tan_f2) / EARTH_RADIUS_KM         # umbra (> 0) / antumbra (< 0) radius
    if gamma_abs > 1 + l1:
        return None
    z0 = math.sqrt(max(1 - gamma_abs ** 2, 0.0)) * EARTH_RADIUS_KM if gamma_abs < 1 else 0.0
    l2_surface = (K_UMBRA * EARTH_RADIUS_KM - (s - z0) * tan_f2) / EARTH_RADIUS_KM
    if gamma_abs < 0.9972:
        # total where the surface is nearest the Moon; hybrid when the path ends (surface ~ fundamental plane) annular
        kind = ("hybrid" if l2 < 0 else "total") if l2_surface > 0 else "annular"
        central = True
    elif gamma_abs < 0.9972 + abs(l2):
        kind = "total (non-central)" if l2 > 0 else "annular (non-central)"
        central = False
    else:
        kind, central = "partial", False
    if central:
        d_moon = float(np.linalg.norm(moon - (foot - z0 * axis)))
        d_sun = float(np.linalg.norm(sun - (foot - z0 * axis)))
        magnitude = (K_PENUMBRA * EARTH_RADIUS_KM / d_moon) / (SUN_RADIUS_KM / d_sun)
        point = foot - z0 * axis
    else:
        distance = gamma_abs - 1
        magnitude = (l1 - distance) / (l1 - l2)
        point = foot / np.linalg.norm(foot) * EARTH_RADIUS_KM
    itrs = GCRS(CartesianRepresentation(point * u.km), obstime=t).transform_to(ITRS(obstime=t))
    where = EarthLocation.from_geocentric(*itrs.cartesian.xyz)
    lat, lon = float(where.lat.deg), float(where.lon.deg)
    out = {"type": "solar", "kind": kind, "greatest_eclipse": stamp(t, place), "gamma": round(gamma, 4),
           "magnitude": round(magnitude, 4), "greatest_point": {"latitude": round(lat, 2), "longitude": round(lon, 2)},
           "_t": t, "_central": central}
    if central:
        out["umbra_width_km_estimate"] = round(abs(2 * l2_surface * EARTH_RADIUS_KM / math.sqrt(max(1 - gamma_abs ** 2, 0.05))), 0)
    return out


def central_line(eclipse: dict, step_minutes: float = 2.0) -> list[tuple[float, float, str]]:
    """Points (lat, lon, UTC) where the shadow axis meets the Earth (WGS84), for a central solar eclipse."""
    import astropy.units as u
    from astropy.coordinates import GCRS, ITRS, CartesianRepresentation, EarthLocation

    if not eclipse.get("_central"):
        return []
    t_mid = eclipse["_t"]
    times = _times(t_mid - 3.5 * u.hour, t_mid + 3.5 * u.hour, step_minutes)
    sun, moon, axis = _shadow_axis(times)
    points = []
    scale = np.array([1.0, 1.0, WGS84_A / WGS84_B])    # the ellipsoid as a unit sphere
    for k in range(len(times)):
        m = moon[k] * scale / EARTH_RADIUS_KM
        d = axis[k] * scale
        d = d / np.linalg.norm(d)
        b = float(np.dot(m, d))
        c = float(np.dot(m, m)) - 1.0
        disc = b * b - c
        if disc < 0:
            continue
        root = -b - math.sqrt(disc)
        hit = (m + root * d) * EARTH_RADIUS_KM / scale
        itrs = GCRS(CartesianRepresentation(hit * u.km), obstime=times[k]).transform_to(ITRS(obstime=times[k]))
        where = EarthLocation.from_geocentric(*itrs.cartesian.xyz)
        points.append((round(float(where.lat.deg), 4), round(float(where.lon.deg), 4), iso_utc(times[k])))
    return points


def lunar_eclipse_at(t_full, place: Place | None = None) -> dict | None:
    """The lunar eclipse around a full moon (None when there is none): Danjon's shadow, magnitudes, contacts."""
    import astropy.units as u
    from astropy.coordinates import get_body, get_sun

    def geometry(times):
        moon = get_body("moon", times)
        sun = get_sun(times)
        d = 180.0 - np.atleast_1d(moon.separation(sun).deg)
        r_m = np.atleast_1d(moon.distance.to_value(u.km))
        r_s = np.atleast_1d(sun.distance.to_value(u.km))
        parallax_m = np.degrees(np.arcsin(EARTH_RADIUS_KM / r_m))
        parallax_s = np.degrees(np.arcsin(EARTH_RADIUS_KM / r_s))
        s_s = np.degrees(np.arcsin(SUN_RADIUS_KM / r_s))
        s_m = np.degrees(np.arcsin(K_PENUMBRA * EARTH_RADIUS_KM / r_m))
        earth = 0.998340 * (1 + 1 / 85) * parallax_m            # Danjon: Earth's radius enlarged by 1/85
        return d, earth - s_s + parallax_s, earth + s_s + parallax_s, s_m

    t, _ = _minimum(lambda times: geometry(times)[0], t_full - 5 * u.hour, t_full + 5 * u.hour, 10.0)
    d, umbra, penumbra, s_m = (float(x[0]) for x in geometry(t))
    penumbral_mag = (penumbra + s_m - d) / (2 * s_m)
    umbral_mag = (umbra + s_m - d) / (2 * s_m)
    if penumbral_mag <= 0:
        return None
    kind = "total" if umbral_mag >= 1 else "partial" if umbral_mag > 0 else "penumbral"
    out = {"type": "lunar", "kind": kind, "greatest_eclipse": stamp(t, place),
           "umbral_magnitude": round(umbral_mag, 4), "penumbral_magnitude": round(penumbral_mag, 4), "_t": t}
    contacts = {}
    for label, offset in (("P", "penumbra+"), ("U", "umbra+"), ("T", "umbra-")):
        def function(times, which=offset):
            dd, um, pe, sm = geometry(times)
            limit = {"penumbra+": pe + sm, "umbra+": um + sm, "umbra-": um - sm}[which]
            return dd - limit
        found = _crossings(function, t - 4 * u.hour, t + 4 * u.hour, 5.0)
        for instant, rising in found:
            name = {"P": ("P1 penumbral begins", "P4 penumbral ends"), "U": ("U1 partial begins", "U4 partial ends"),
                    "T": ("U2 total begins", "U3 total ends")}[label][1 if rising else 0]
            contacts[name] = {**stamp(instant, place), "_t": instant}
    out["contacts"] = {k: {kk: vv for kk, vv in v.items() if kk != "_t"}
                       for k, v in sorted(contacts.items(), key=lambda kv: kv[1]["_t"].jd)}
    if "U2 total begins" in contacts and "U3 total ends" in contacts:
        out["totality"] = duration((contacts["U3 total ends"]["_t"] - contacts["U2 total begins"]["_t"]).to_value(u.hour))
    if "U1 partial begins" in contacts and "U4 partial ends" in contacts:
        out["umbral_phase"] = duration((contacts["U4 partial ends"]["_t"] - contacts["U1 partial begins"]["_t"]).to_value(u.hour))
    if place is not None:
        visible = {}
        for label, item in [("greatest", {"_t": t})] + list(contacts.items()):
            alt = float(altaz(get_body("moon", item["_t"], place.location), item["_t"], place).alt.deg)
            visible[label] = round(alt, 1)
        out["moon_altitude_at_place"] = visible
        out["visible_at_place"] = any(alt > -0.8 for alt in visible.values())
    return out


def local_solar_eclipse(eclipse_time, place: Place) -> dict | None:
    """Local circumstances of a solar eclipse: contacts C1-C4, maximum, magnitude, obscuration, Sun's altitude."""
    import astropy.units as u
    from astropy.coordinates import get_body

    location = place.location

    def geometry(times):
        sun = get_body("sun", times, location)
        moon = get_body("moon", times, location)
        sep = np.atleast_1d(sun.separation(moon).deg)
        rs = np.degrees(np.arcsin(SUN_RADIUS_KM / np.atleast_1d(sun.distance.to_value(u.km))))
        rm = np.degrees(np.arcsin(K_PENUMBRA * EARTH_RADIUS_KM / np.atleast_1d(moon.distance.to_value(u.km))))
        return sep, rs, rm

    t0 = eclipse_time - 4 * u.hour
    t1 = eclipse_time + 4 * u.hour
    t_max, _ = _minimum(lambda times: geometry(times)[0], t0, t1, 2.0)
    sep, rs, rm = (float(x[0]) for x in geometry(t_max))
    if sep >= rs + rm:
        return None
    magnitude = (rs + rm - sep) / (2 * rs)
    contacts = {}
    for times, rising in _crossings(lambda tt: (lambda g: g[0] - (g[1] + g[2]))(geometry(tt)), t0, t1, 2.0):
        contacts["C4 end" if rising else "C1 begins"] = times
    for times, rising in _crossings(lambda tt: (lambda g: g[0] - np.abs(g[1] - g[2]))(geometry(tt)), t0, t1, 0.5):
        contacts["C3 central phase ends" if rising else "C2 central phase begins"] = times
    kind = "partial"
    if "C2 central phase begins" in contacts:
        kind = "total" if rm > rs else "annular"
    out = {"kind_at_place": kind, "place": place.describe(), "maximum": stamp(t_max, place),
           "magnitude": round(magnitude, 4), "obscuration_percent": round(_obscuration(sep, rs, rm) * 100, 2),
           "sun_altitude_at_maximum": round(float(altaz(get_body("sun", t_max, location), t_max, place).alt.deg), 1),
           "contacts": {}}
    for label, instant in sorted(contacts.items(), key=lambda kv: kv[1].jd):
        alt = float(altaz(get_body("sun", instant, location), instant, place).alt.deg)
        out["contacts"][label] = {**stamp(instant, place), "sun_altitude": round(alt, 1)}
    if "C2 central phase begins" in contacts and "C3 central phase ends" in contacts:
        seconds = (contacts["C3 central phase ends"] - contacts["C2 central phase begins"]).to_value(u.s)
        out["central_duration"] = f"{int(seconds // 60)}m {seconds % 60:04.1f}s"
        out["central_duration_s"] = round(float(seconds), 1)
    out["visible"] = out["sun_altitude_at_maximum"] > -0.8 or any(c["sun_altitude"] > -0.8 for c in out["contacts"].values())
    note("local eclipse circumstances: topocentric Sun and Moon, Moon radius k = 0.2725076 (mean limb, no lunar "
         "limb profile: contact times can differ by a few seconds from the published ones)")
    return out


def _obscuration(sep: float, rs: float, rm: float) -> float:
    """Fraction of the Sun's disc covered by the Moon (two overlapping circles)."""
    if sep >= rs + rm:
        return 0.0
    if sep <= abs(rm - rs):
        return 1.0 if rm >= rs else (rm / rs) ** 2
    a = rs * rs * math.acos((sep * sep + rs * rs - rm * rm) / (2 * sep * rs))
    b = rm * rm * math.acos((sep * sep + rm * rm - rs * rs) / (2 * sep * rm))
    c = 0.5 * math.sqrt((-sep + rs + rm) * (sep + rs - rm) * (sep - rs + rm) * (sep + rs + rm))
    return (a + b - c) / (math.pi * rs * rs)


def eclipses(start, stop, place: Place | None = None, kinds: tuple[str, ...] = ("solar", "lunar")) -> list[dict]:
    """Solar and lunar eclipses between two dates (and their local circumstances for a place)."""
    import astropy.units as u

    t0 = parse_time(start, place.timezone if place else "")
    t1 = parse_time(stop, place.timezone if place else "")
    if (t1 - t0).to_value(u.day) > 3700:
        raise AstroError("at most 10 years per search")
    found = []
    for phase in moon_phases(t0 - 1 * u.day, t1 + 1 * u.day):
        if phase["event"] == "new moon" and "solar" in kinds:
            eclipse = solar_eclipse_at(phase["_t"], place)
            if eclipse:
                if place is not None:
                    eclipse["local"] = local_solar_eclipse(eclipse["_t"], place) or {"visible": False,
                                                                                    "note": "not visible from this place"}
                found.append(eclipse)
        elif phase["event"] == "full moon" and "lunar" in kinds:
            eclipse = lunar_eclipse_at(phase["_t"], place)
            if eclipse:
                found.append(eclipse)
    found = [e for e in found if t0 <= e["_t"] <= t1]
    note("eclipses: greatest eclipse = closest approach of the shadow axis to the Earth's centre (solar), of the Moon "
         "to the shadow axis (lunar, Danjon's 1/85 enlargement of the shadow); compare with NASA / Espenak catalogue")
    return found
