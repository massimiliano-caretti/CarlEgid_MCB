"""
carlegid_astro coordinates, the Moon and the planets: coordinate conversions, latitude from Polaris, Moon phases,
illumination and libration, planet magnitudes, body states and ephemeris tables.
"""

from __future__ import annotations

import math

import numpy as np

from carlegid_astro.core import (
    ANOMALISTIC_MONTH,
    BODIES,
    DRACONIC_MONTH,
    MOON_RADIUS_KM,
    PLANETS,
    SIDEREAL_MONTH,
    SYNODIC_MONTH,
    AstroError,
    Place,
    compass,
    dms,
    hms,
    iso_local,
    iso_utc,
    local_day,
    parse_time,
    stamp,
)
from carlegid_astro.sky import _angle_crossings, altaz, body_name, find_star, skycoord_of
from carlegid_astro.sun import _clean, rise_set, transits

# --------------------------------------------------------------------------- #
# Coordinates
# --------------------------------------------------------------------------- #

def convert_coordinates(request: dict, place: Place | None = None) -> dict:
    """
    A position in every frame: ICRS (J2000) equatorial, true equatorial of date, ecliptic (J2000 and of date),
    galactic, horizontal + hour angle (with a place and a time), constellation. Input: an object name, or
    frame + two angles (icrs / fk5 / galactic / ecliptic / altaz / hadec).
    """
    import astropy.units as u
    from astropy.coordinates import (
        TETE,
        GeocentricMeanEcliptic,
        GeocentricTrueEcliptic,
        HADec,
        SkyCoord,
        get_constellation,
    )

    t = parse_time(request.get("time"), place.timezone if place else "")
    frame = str(request.get("frame") or "").lower()
    name = request.get("object") or ""
    if name:
        coord = skycoord_of(name, t, place)
    elif frame:
        a, b = request.get("lon", request.get("ra", request.get("az"))), request.get("lat", request.get("dec", request.get("alt")))
        if a is None or b is None:
            raise AstroError("give the two angles (ra / dec, lon / lat, az / alt) in degrees")
        a, b = float(a), float(b)
        if frame in ("icrs", "j2000", "equatorial"):
            coord = SkyCoord(a * u.deg, b * u.deg, frame="icrs")
        elif frame == "fk5":
            coord = SkyCoord(a * u.deg, b * u.deg, frame="fk5", equinox="J2000")
        elif frame == "galactic":
            coord = SkyCoord(l=a * u.deg, b=b * u.deg, frame="galactic")
        elif frame == "ecliptic":
            coord = SkyCoord(GeocentricMeanEcliptic(lon=a * u.deg, lat=b * u.deg, equinox="J2000"))
        elif frame in ("altaz", "horizontal", "hadec"):
            if place is None:
                raise AstroError("horizontal / hour-angle coordinates need a place and a time")
            from astropy.coordinates import AltAz
            coord = SkyCoord(AltAz(az=a * u.deg, alt=b * u.deg, obstime=t, location=place.location)) if frame != "hadec" \
                else SkyCoord(HADec(ha=a * u.deg, dec=b * u.deg, obstime=t, location=place.location))
        else:
            raise AstroError(f"unknown frame {frame!r}: icrs, fk5, galactic, ecliptic, altaz, hadec")
    else:
        raise AstroError("give an object name or a frame with two angles")
    icrs = coord.transform_to("icrs")
    of_date = coord.transform_to(TETE(obstime=t))
    out = {"time": stamp(t, place),
           "icrs_j2000": {"ra": hms(float(icrs.ra.hour)), "dec": dms(float(icrs.dec.deg)),
                          "ra_deg": round(float(icrs.ra.deg), 6), "dec_deg": round(float(icrs.dec.deg), 6)},
           "equatorial_of_date": {"ra": hms(float(of_date.ra.hour)), "dec": dms(float(of_date.dec.deg))},
           "ecliptic_j2000": _pair(coord.transform_to(GeocentricMeanEcliptic(equinox="J2000"))),
           "ecliptic_of_date": _pair(coord.transform_to(GeocentricTrueEcliptic(equinox=t))),
           "galactic": {"l": round(float(icrs.galactic.l.deg), 5), "b": round(float(icrs.galactic.b.deg), 5)},
           "constellation": str(get_constellation(icrs))}
    if hasattr(coord, "distance") and coord.distance.unit != u.one and float(coord.distance.value) != 1.0:
        out["distance_km"] = round(float(coord.distance.to_value(u.km)), 1)
        out["distance_au"] = round(float(coord.distance.to_value(u.au)), 6)
    if place is not None:
        h = altaz(coord, t, place)
        h_ref = altaz(coord, t, place, refraction=True)
        ha = coord.transform_to(HADec(obstime=t, location=place.location))
        out["horizontal"] = {"altitude": round(float(h.alt.deg), 4), "apparent_altitude": round(float(h_ref.alt.deg), 4),
                             "azimuth": round(float(h.az.deg), 4), "direction": compass(float(h.az.deg)),
                             "hour_angle": hms(float(ha.ha.hour))}
        out["place"] = place.describe()
    return out


def _pair(coord) -> dict:
    return {"lon": round(float(coord.lon.deg), 5), "lat": round(float(coord.lat.deg), 5)}


def latitude_from_polaris(altitude: float, time_value, longitude: float, refraction_corrected: bool = False) -> dict:
    """
    The observer's latitude from a measured altitude of Polaris at a known time and longitude: solves alt(φ) = h
    (astropy, apparent place of Polaris). A raw sextant / clinometer reading includes refraction: give
    refraction_corrected=False and it is removed (Bennett's formula).
    """
    import astropy.units as u
    from astropy.coordinates import TETE, AltAz, EarthLocation, SkyCoord

    t = parse_time(time_value)
    h = float(altitude)
    if not refraction_corrected:
        r_arcmin = 1.0 / math.tan(math.radians(h + 7.31 / (h + 4.4)))
        h -= r_arcmin / 60
    star = find_star("polaris")
    coord = SkyCoord(star["ra"] * u.deg, star["dec"] * u.deg, frame="icrs")

    def altitude_at(phi):
        location = EarthLocation.from_geodetic(longitude * u.deg, phi * u.deg, 0 * u.m)
        return float(coord.transform_to(AltAz(obstime=t, location=location)).alt.deg)

    low, high = max(h - 2.0, -10.0), min(h + 2.0, 89.9)
    f_low = altitude_at(low) - h
    for _ in range(40):
        middle = (low + high) / 2
        f_mid = altitude_at(middle) - h
        if (f_mid > 0) == (f_low > 0):
            low, f_low = middle, f_mid
        else:
            high = middle
    phi = (low + high) / 2
    return {"latitude": round(phi, 4), "polaris_altitude_used": round(h, 4),
            # of date (precession moves Polaris towards the pole until ~2100): the J2000 value 0.736 is too large
            "polaris_offset_from_pole_deg": round(90 - float(coord.transform_to(TETE(obstime=t)).dec.deg), 3),
            "simple_rule": "latitude ≈ altitude of Polaris (error up to ±0.7° because Polaris is not exactly at the pole)",
            "time": iso_utc(t)}


# --------------------------------------------------------------------------- #
# The Moon
# --------------------------------------------------------------------------- #

def moon_elongation(times) -> np.ndarray:
    """Moon minus Sun apparent geocentric ecliptic longitude (0 new, 90 first quarter, 180 full, 270 last)."""
    from astropy.coordinates import GeocentricTrueEcliptic, get_body, get_sun
    frame = GeocentricTrueEcliptic(equinox=times)
    moon = get_body("moon", times).transform_to(frame).lon.deg
    sun = get_sun(times).transform_to(frame).lon.deg
    return np.atleast_1d((moon - sun) % 360.0)


PHASES = ((0, "new moon"), (90, "first quarter"), (180, "full moon"), (270, "last quarter"))


def moon_phases(t0, t1, place: Place | None = None) -> list[dict]:
    events = []
    for target, label in PHASES:
        for t in _angle_crossings(moon_elongation, target, t0, t1, 12 * 60):
            events.append({"event": label, **stamp(t, place), "_t": t})
    events.sort(key=lambda e: e["_t"].jd)
    return events


def phase_name(elongation: float) -> str:
    e = elongation % 360
    for limit, name in ((6, "new moon"), (84, "waxing crescent"), (96, "first quarter"), (174, "waxing gibbous"),
                        (186, "full moon"), (264, "waning gibbous"), (276, "last quarter"), (354, "waning crescent")):
        if e < limit:
            return name
    return "new moon"


def moon_info(time_value, place: Place | None = None) -> dict:
    """Phase, illumination, age, distance, apparent diameter, libration, constellation, next phases, rise / set."""
    import astropy.units as u
    from astropy.coordinates import GeocentricTrueEcliptic, get_body, get_constellation, get_sun

    t = parse_time(time_value, place.timezone if place else "")
    moon = get_body("moon", t)
    sun = get_sun(t)
    elongation = float(moon_elongation(t)[0])
    separation = float(moon.separation(sun).rad)
    r_sun, r_moon = float(sun.distance.to_value(u.km)), float(moon.distance.to_value(u.km))
    phase_angle = math.atan2(r_sun * math.sin(separation), r_moon - r_sun * math.cos(separation))
    illuminated = (1 + math.cos(phase_angle)) / 2
    previous = moon_phases(t - 32 * u.day, t + 0.0001 * u.day)
    new_moons = [e for e in previous if e["event"] == "new moon"]
    age = (t - new_moons[-1]["_t"]).to_value(u.day) if new_moons else None
    upcoming = moon_phases(t, t + 31 * u.day, place)
    out = {"time": stamp(t, place), "phase": phase_name(elongation), "elongation_deg": round(elongation, 2),
           "illuminated_percent": round(illuminated * 100, 1), "age_days": round(age, 2) if age is not None else None,
           "distance_km": round(r_moon, 0),
           "apparent_diameter_arcmin": round(2 * math.degrees(math.asin(MOON_RADIUS_KM / r_moon)) * 60, 2),
           "magnitude": round(-12.73 + 0.026 * abs(math.degrees(phase_angle)) + 4e-9 * math.degrees(phase_angle) ** 4, 2),
           "constellation": str(get_constellation(moon)),
           "libration": libration(t),
           "next_phases": _clean(upcoming[:4]),
           "months_days": {"synodic": SYNODIC_MONTH, "sidereal": SIDEREAL_MONTH, "anomalistic": ANOMALISTIC_MONTH,
                           "draconic": DRACONIC_MONTH}}
    ecl = moon.transform_to(GeocentricTrueEcliptic(equinox=t))
    out["ecliptic_latitude_deg"] = round(float(ecl.lat.deg), 3)
    if place is not None:
        start, end = local_day(iso_local(t, place.timezone)[:10] if place.timezone else iso_utc(t)[:10], place)
        h = altaz(get_body("moon", t, place.location), t, place)
        out["altitude"] = round(float(h.alt.deg), 2)
        out["azimuth"] = round(float(h.az.deg), 2)
        out["rise_set_today"] = _clean(rise_set("moon", place, start, end) + transits("moon", place, start, end))
    return out


def libration(t) -> dict:
    """Optical librations in longitude and latitude (Meeus, ch. 53), degrees."""
    from astropy.coordinates import GeocentricTrueEcliptic, get_body

    moon = get_body("moon", t).transform_to(GeocentricTrueEcliptic(equinox=t))
    lam, beta = math.radians(float(moon.lon.deg)), math.radians(float(moon.lat.deg))
    T = (float(t.tt.jd) - 2451545.0) / 36525
    node = math.radians((125.0445479 - 1934.1362891 * T + 0.0020754 * T ** 2 + T ** 3 / 467441) % 360)
    F = math.radians((93.2720950 + 483202.0175233 * T - 0.0036539 * T ** 2 - T ** 3 / 3526000) % 360)
    inc = math.radians(1.54242)
    W = lam - node
    A = math.atan2(math.sin(W) * math.cos(beta) * math.cos(inc) - math.sin(beta) * math.sin(inc),
                   math.cos(W) * math.cos(beta))
    l_ = math.degrees(A - F)
    l_ = (l_ + 180) % 360 - 180
    b_ = math.degrees(math.asin(-math.sin(W) * math.cos(beta) * math.sin(inc) - math.sin(beta) * math.cos(inc)))
    return {"longitude_deg": round(l_, 3), "latitude_deg": round(b_, 3),
            "method": "optical librations, Meeus (Astronomical Algorithms, ch. 53)"}


# --------------------------------------------------------------------------- #
# Planets and ephemerides
# --------------------------------------------------------------------------- #

def planet_magnitude(name: str, t) -> float | None:
    """Apparent V magnitude (Astronomical Almanac 1984 formulas, Meeus ch. 41; Saturn with its ring tilt)."""
    import astropy.units as u
    from astropy.coordinates import get_body, get_body_barycentric

    key = body_name(name)
    if key not in PLANETS:
        return None
    sun_b = get_body_barycentric("sun", t)
    planet_b = get_body_barycentric(key, t)
    earth_b = get_body_barycentric("earth", t)
    r = float((planet_b - sun_b).norm().to_value(u.au))
    delta = float((planet_b - earth_b).norm().to_value(u.au))
    big_r = float((earth_b - sun_b).norm().to_value(u.au))
    cos_i = max(-1.0, min(1.0, (r * r + delta * delta - big_r * big_r) / (2 * r * delta)))
    i = math.degrees(math.acos(cos_i))
    base = 5 * math.log10(r * delta)
    if key == "mercury":
        return base - 0.42 + 0.0380 * i - 0.000273 * i ** 2 + 0.000002 * i ** 3
    if key == "venus":
        return base - 4.40 + 0.0009 * i + 0.000239 * i ** 2 - 0.00000065 * i ** 3
    if key == "mars":
        return base - 1.52 + 0.016 * i
    if key == "jupiter":
        return base - 9.40 + 0.005 * i
    if key == "saturn":
        geo = get_body("saturn", t).cartesian.xyz.value
        unit = geo / np.linalg.norm(geo)
        ra_p, dec_p = math.radians(40.589), math.radians(83.537)
        pole = np.array([math.cos(dec_p) * math.cos(ra_p), math.cos(dec_p) * math.sin(ra_p), math.sin(dec_p)])
        sin_b = abs(float(np.dot(pole, unit)))
        return base - 8.88 - 2.60 * sin_b + 1.25 * sin_b ** 2
    if key == "uranus":
        return base - 7.19
    return base - 6.87


def body_state(name: str, t, place: Place | None = None) -> dict:
    """Position and circumstances of a body at an instant (one row of an ephemeris)."""
    import astropy.units as u
    from astropy.coordinates import TETE, get_constellation, get_sun

    key = body_name(name)
    coord = skycoord_of(key, t, None)
    of_date = coord.transform_to(TETE(obstime=t))
    row = {**stamp(t, place), "ra": hms(float(of_date.ra.hour)), "dec": dms(float(of_date.dec.deg)),
           "ra_deg": round(float(of_date.ra.deg), 5), "dec_deg": round(float(of_date.dec.deg), 5),
           "constellation": str(get_constellation(coord))}
    if key in BODIES:
        row["distance_au"] = round(float(coord.distance.to_value(u.au)), 7)
        if key != "sun":
            sun = get_sun(t)
            row["elongation_deg"] = round(float(coord.separation(sun).deg), 2)
            if key == "moon":
                row["phase"] = phase_name(float(moon_elongation(t)[0]))
            else:
                magnitude = planet_magnitude(key, t)
                row["magnitude"] = round(magnitude, 2) if magnitude is not None else None
    if place is not None:
        topo = skycoord_of(key, t, place)
        h = altaz(topo, t, place)
        row["altitude"] = round(float(h.alt.deg), 2)
        row["azimuth"] = round(float(h.az.deg), 2)
    return row


def ephemeris(name: str, start, stop, step_hours: float, place: Place | None = None, max_rows: int = 400) -> list[dict]:
    import astropy.units as u

    t0 = parse_time(start, place.timezone if place else "")
    t1 = parse_time(stop, place.timezone if place else "")
    if t1 <= t0:
        raise AstroError("stop must be after start")
    count = int((t1 - t0).to_value(u.hour) / max(float(step_hours), 1e-3)) + 1
    if count > max_rows:
        raise AstroError(f"{count} rows: at most {max_rows} (use a larger step)")
    return [body_state(name, t0 + k * float(step_hours) * u.hour, place) for k in range(count)]
