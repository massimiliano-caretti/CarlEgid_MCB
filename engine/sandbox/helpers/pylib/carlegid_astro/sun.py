"""
carlegid_astro events of the Sun and the Earth: rise / transit / set, twilights, day length and insolation,
seasons, equation of time, time scales, calendars (Julian day, Gregorian / Julian, Easter), the Earth's figure and
Milankovitch cycles.
"""

from __future__ import annotations

import datetime as dt
import math
import re

import numpy as np

from carlegid_astro.core import (
    SIDEREAL_DAY_H,
    SOLAR_CONSTANT,
    TROPICAL_YEAR,
    TWILIGHTS,
    WGS84_A,
    WGS84_B,
    WGS84_E2,
    AstroError,
    Place,
    compass,
    duration,
    hms,
    iso_local,
    iso_utc,
    local_day,
    note,
    parse_time,
    stamp,
)
from carlegid_astro.sky import (
    _altitudes,
    _angle_crossings,
    _crossings,
    _minimum,
    _wrap180,
    altaz,
    body_name,
    skycoord_of,
    standard_altitude,
)

# --------------------------------------------------------------------------- #
# Rise, transit, set, twilights
# --------------------------------------------------------------------------- #

def rise_set(name: str, place: Place, t0, t1, altitude: float | None = None) -> list[dict]:
    """Rises and sets of an object between t0 and t1 (altitude None = the standard one), with azimuths."""
    def function(times):
        target = standard_altitude(name, times, place) if altitude is None else altitude
        return _altitudes(name, times, place) - target
    step = 5.0 if body_name(name) == "moon" else 10.0
    events = []
    for t, rising in _crossings(function, t0, t1, step):
        azimuth = float(altaz(skycoord_of(name, t, place), t, place).az.deg)
        events.append({"event": "rise" if rising else "set", **stamp(t, place), "azimuth": round(azimuth, 1),
                       "direction": compass(azimuth), "_t": t})
    return events


def transits(name: str, place: Place, t0, t1) -> list[dict]:
    """Upper transits (meridian passages, culminations) with the altitude reached."""
    from astropy.coordinates import HADec

    def hour_angle(times):
        coord = skycoord_of(name, times, place)
        return np.atleast_1d(coord.transform_to(HADec(obstime=times, location=place.location)).ha.deg)

    out = []
    for t, rising in _crossings(lambda times: _wrap180(hour_angle(times)), t0, t1, 10.0):
        if not rising or abs(float(_wrap180(hour_angle(t))[0])) > 1:
            continue
        alt = float(altaz(skycoord_of(name, t, place), t, place).alt.deg)
        out.append({"event": "transit", **stamp(t, place), "altitude": round(alt, 2), "_t": t})
    return out


def _clean(events: list[dict]) -> list[dict]:
    return [{k: v for k, v in e.items() if not k.startswith("_")} for e in events]


def sun_day(place: Place, date_text: str = "") -> dict:
    """Sunrise, sunset, solar noon, day length, twilights, the Sun's noon altitude, equation of time, insolation."""
    import astropy.units as u
    from astropy.coordinates import get_sun

    start, end = local_day(date_text, place)
    events = rise_set("sun", place, start, end)
    noon = transits("sun", place, start, end)
    result = {"place": place.describe(), "date": (start + 12 * u.hour).to_datetime(timezone=place.zone or dt.timezone.utc).date().isoformat()
              if place.zone else iso_utc(start)[:10]}
    rise = next((e for e in events if e["event"] == "rise"), None)
    sett = next((e for e in events if e["event"] == "set"), None)
    result["sunrise"] = _clean([rise])[0] if rise else None
    result["sunset"] = _clean([sett])[0] if sett else None
    if noon:
        result["solar_noon"] = _clean(noon)[0]
    middle = noon[0]["_t"] if noon else start + 12 * u.hour
    alt_noon = float(altaz(get_sun(middle), middle, place).alt.deg)
    if rise and sett and rise["_t"] < sett["_t"]:
        length = (sett["_t"] - rise["_t"]).to_value(u.hour)
    elif rise is None and sett is None:
        length = 24.0 if alt_noon > 0 else 0.0
        result["polar"] = "midnight sun (the Sun never sets)" if length else "polar night (the Sun never rises)"
    else:
        length = None
    if length is not None:
        result["day_length"] = duration(length)
        result["day_length_hours"] = round(length, 4)
    twilight = {}
    for label, altitude in TWILIGHTS:
        crossing = rise_set("sun", place, start, end, altitude)
        dawn = next((e for e in crossing if e["event"] == "rise"), None)
        dusk = next((e for e in crossing if e["event"] == "set"), None)
        twilight[label] = {"dawn": _clean([dawn])[0] if dawn else None, "dusk": _clean([dusk])[0] if dusk else None}
    result["twilight"] = twilight
    sun = get_sun(middle)
    result["sun_noon_altitude"] = round(alt_noon, 3)
    result["sun_declination"] = round(float(sun.dec.deg), 4)
    result["equation_of_time_minutes"] = round(equation_of_time(middle), 3)
    result["insolation_top_of_atmosphere"] = daily_insolation(place.latitude, middle)
    note("rise / set: upper limb on the sea horizon with standard refraction (-0.833°), observer's height above the "
         "surroundings and local horizon not included; twilights for the Sun's centre at -6 / -12 / -18°")
    return result


def day_length_year(place: Place, year: int, step_days: int = 1) -> list[dict]:
    """Day length (sunrise to sunset) for every step_days of a year (vectorised: noon positions and hour angles)."""
    import astropy.units as u
    from astropy.coordinates import get_sun
    from astropy.time import Time

    days = np.arange(0, 366 if _leap(year) else 365, max(int(step_days), 1))
    noon_utc = Time(f"{year}-01-01T12:00:00", scale="utc") - (place.longitude / 15) * u.hour + days * u.day
    sun = get_sun(noon_utc)
    dec = np.radians(sun.dec.deg)
    phi = math.radians(place.latitude)
    h0 = math.radians(-0.8333)
    cos_h = (math.sin(h0) - math.sin(phi) * np.sin(dec)) / (math.cos(phi) * np.cos(dec))
    hours = np.where(cos_h <= -1, 24.0, np.where(cos_h >= 1, 0.0, 2 * np.degrees(np.arccos(np.clip(cos_h, -1, 1))) / 15))
    rows = []
    for k, d in enumerate(days):
        date = dt.date(year, 1, 1) + dt.timedelta(days=int(d))
        rows.append({"date": date.isoformat(), "day_length_hours": round(float(hours[k]), 3),
                     "sun_declination": round(float(np.degrees(dec[k])), 3),
                     "noon_altitude": round(90 - abs(place.latitude - float(np.degrees(dec[k]))), 3)})
    note("day lengths from the Sun's declination at local noon (hour-angle formula, -0.833° horizon): within ~1 "
         "minute of the event-by-event computation")
    return rows


def _leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def daily_insolation(latitude: float, t) -> dict:
    """Daily mean insolation at the top of the atmosphere (W/m^2) and the daily energy (MJ/m^2)."""
    import astropy.units as u
    from astropy.coordinates import get_sun

    sun = get_sun(t)
    distance = sun.distance.to_value(u.au)
    dec = math.radians(float(sun.dec.deg))
    phi = math.radians(latitude)
    cos_h0 = -math.tan(phi) * math.tan(dec)
    h0 = math.pi if cos_h0 <= -1 else 0.0 if cos_h0 >= 1 else math.acos(cos_h0)
    mean = SOLAR_CONSTANT / math.pi / distance ** 2 * (h0 * math.sin(phi) * math.sin(dec)
                                                       + math.cos(phi) * math.cos(dec) * math.sin(h0))
    return {"mean_w_m2": round(mean, 1), "daily_mj_m2": round(mean * 86400 / 1e6, 2),
            "sun_distance_au": round(distance, 6), "solar_constant_w_m2": SOLAR_CONSTANT}


# --------------------------------------------------------------------------- #
# Seasons, equation of time, time scales, calendars
# --------------------------------------------------------------------------- #

def sun_ecliptic_longitude(times) -> np.ndarray:
    """Apparent geocentric ecliptic longitude of the Sun (true equinox of date), degrees."""
    from astropy.coordinates import GeocentricTrueEcliptic, get_sun
    return np.atleast_1d(get_sun(times).transform_to(GeocentricTrueEcliptic(equinox=times)).lon.deg)


def seasons(year: int, place: Place | None = None) -> dict:
    """Equinoxes and solstices (apparent solar longitude 0 / 90 / 180 / 270), perihelion, aphelion, season lengths."""
    import astropy.units as u
    from astropy.coordinates import get_sun
    from astropy.time import Time

    t0 = Time(f"{year}-01-01T00:00:00", scale="utc")
    t1 = Time(f"{year + 1}-01-01T00:00:00", scale="utc")
    names = {0: "March equinox", 90: "June solstice", 180: "September equinox", 270: "December solstice"}
    events = []
    for target, label in names.items():
        for t in _angle_crossings(sun_ecliptic_longitude, target, t0, t1, 24 * 60):
            events.append({"event": label, **stamp(t, place), "_t": t})
    events.sort(key=lambda e: e["_t"].jd)
    for distance_sign, label in ((1, "perihelion"), (-1, "aphelion")):
        def distance(times, sign=distance_sign):
            return sign * np.atleast_1d(get_sun(times).distance.to_value(u.au))
        t, value = _minimum(distance, t0, t1, 24 * 60)
        events.append({"event": label, **stamp(t, place), "distance_au": round(abs(value), 6), "_t": t})
    events.sort(key=lambda e: e["_t"].jd)
    lengths = {}
    ordered = [e for e in events if e["event"] in names.values()]
    for a, b in zip(ordered, ordered[1:]):
        lengths[f"{a['event']} -> {b['event']}"] = round((b["_t"] - a["_t"]).to_value(u.day), 3)
    note("equinoxes / solstices: apparent geocentric longitude of the Sun (true equinox of date), as in the "
         "Astronomical Almanac")
    return {"year": year, "events": _clean(events), "season_lengths_days": lengths}


def equation_of_time(t) -> float:
    """Apparent minus mean solar time, minutes (positive: the sundial is ahead of the clock)."""
    from astropy.coordinates import TETE, get_sun

    sun = get_sun(t).transform_to(TETE(obstime=t))
    gast = t.sidereal_time("apparent", "greenwich").hour
    apparent = (gast - sun.ra.hour + 12.0) % 24.0
    ut = (t.ut1.mjd % 1.0) * 24.0 if _has_ut1(t) else (t.utc.mjd % 1.0) * 24.0
    return float(((apparent - ut + 12.0) % 24.0 - 12.0) * 60.0)


def _has_ut1(t) -> bool:
    try:
        _ = t.ut1
        return True
    except Exception:
        return False


def equation_of_time_year(year: int, step_days: int = 7) -> list[dict]:
    import astropy.units as u
    from astropy.time import Time

    rows = []
    for d in range(0, 366 if _leap(year) else 365, max(int(step_days), 1)):
        t = Time(f"{year}-01-01T12:00:00", scale="utc") + d * u.day
        rows.append({"date": iso_utc(t)[:10], "equation_of_time_minutes": round(equation_of_time(t), 2)})
    return rows


def time_scales(value, place: Place | None = None) -> dict:
    """An instant in every scale: UTC, TAI, TT, TDB, UT1, JD / MJD, sidereal times, local mean / apparent solar time."""
    import astropy.units as u

    t = parse_time(value, place.timezone if place else "")
    out = {"utc": t.utc.iso, "tai": t.tai.iso, "tt": t.tt.iso, "tdb": t.tdb.iso,
           "jd_utc": round(float(t.utc.jd), 6), "jd_tt": round(float(t.tt.jd), 6), "mjd_utc": round(float(t.utc.mjd), 6),
           "tai_minus_utc_s": round(float((t.tai.mjd - t.utc.mjd) * 86400), 3),
           "tt_minus_ut1_delta_t_s": None, "unix": round(float(t.unix), 3)}
    try:
        out["ut1"] = t.ut1.iso
        out["tt_minus_ut1_delta_t_s"] = round(float((t.tt.mjd - t.ut1.mjd) * 86400), 2)
    except Exception:
        note("UT1 not available for this date (IERS table): ΔT not computed")
    out["gmst"] = hms(float(t.sidereal_time("mean", "greenwich").hour))
    out["gast"] = hms(float(t.sidereal_time("apparent", "greenwich").hour))
    out["equation_of_time_minutes"] = round(equation_of_time(t), 3)
    moment = t.utc.to_datetime(timezone=dt.timezone.utc)
    out["day_of_year"] = int(moment.strftime("%j"))
    out["iso_week"] = "%d-W%02d-%d" % moment.isocalendar()
    if place is not None:
        out["place"] = place.describe()
        out["local_civil_time"] = iso_local(t, place.timezone) if place.timezone else None
        lmst = t.sidereal_time("mean", place.longitude * u.deg).hour
        last = t.sidereal_time("apparent", place.longitude * u.deg).hour
        out["local_mean_sidereal_time"] = hms(float(lmst))
        out["local_apparent_sidereal_time"] = hms(float(last))
        ut_hours = (t.utc.mjd % 1.0) * 24
        mean_solar = (ut_hours + place.longitude / 15) % 24
        out["local_mean_solar_time"] = hms(mean_solar, 0)
        out["local_apparent_solar_time"] = hms((mean_solar + out["equation_of_time_minutes"] / 60) % 24, 0)
        if place.timezone:
            offset = moment.astimezone(place.zone).utcoffset().total_seconds() / 3600
            out["utc_offset_hours"] = offset
            out["zone_meridian_minus_longitude_minutes"] = round((offset * 15 - place.longitude) * 4, 2)
    return out


def julian_day_number(year: int, month: int, day: float, calendar: str = "gregorian") -> float:
    """Julian Date at 0h of a calendar date (Meeus, ch. 7); calendar 'julian' or 'gregorian' (proleptic)."""
    if month <= 2:
        year, month = year - 1, month + 12
    b = 0
    if calendar == "gregorian":
        a = year // 100
        b = 2 - a + a // 4
    return math.floor(365.25 * (year + 4716)) + math.floor(30.6001 * (month + 1)) + day + b - 1524.5


def calendar_date(jd: float, calendar: str = "gregorian") -> tuple[int, int, float]:
    """Calendar date of a Julian Date (Meeus, ch. 7)."""
    jd += 0.5
    z = math.floor(jd)
    f = jd - z
    if calendar == "gregorian":
        alpha = math.floor((z - 1867216.25) / 36524.25)
        a = z + 1 + alpha - alpha // 4
    else:
        a = z
    b = a + 1524
    c = math.floor((b - 122.1) / 365.25)
    d = math.floor(365.25 * c)
    e = math.floor((b - d) / 30.6001)
    day = b - d - math.floor(30.6001 * e) + f
    month = e - 1 if e < 14 else e - 13
    year = c - 4716 if month > 2 else c - 4715
    return int(year), int(month), day


WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def convert_calendar(date_text: str, source: str = "gregorian") -> dict:
    """A date in the Gregorian and Julian calendars, its Julian Day Number and weekday."""
    match = re.fullmatch(r"\s*(-?\d{1,5})-(\d{1,2})-(\d{1,2})\s*", str(date_text))
    if not match:
        raise AstroError("date as YYYY-MM-DD (years before 1: astronomical numbering, 1 BC = 0)")
    year, month, day = (int(x) for x in match.groups())
    if not (1 <= month <= 12 and 1 <= day <= 31):
        raise AstroError(f"invalid date {date_text}")
    jd = julian_day_number(year, month, day, source)
    if calendar_date(jd, source)[:2] != (year, month):       # 2023-02-30 silently became 2023-03-02
        raise AstroError(f"invalid date {date_text}: month {month} has fewer than {day} days")
    gy, gm, gd = calendar_date(jd, "gregorian")
    jy, jm, jdd = calendar_date(jd, "julian")
    weekday = WEEKDAYS[int(math.floor(jd + 0.5)) % 7]
    return {"input": f"{date_text} ({source})", "gregorian": f"{gy:04d}-{gm:02d}-{int(gd):02d}",
            "julian": f"{jy:04d}-{jm:02d}-{int(jdd):02d}", "julian_date_0h": jd, "jdn": int(jd + 0.5),
            "weekday": weekday,
            "note": "Gregorian calendar adopted 1582-10-15 (after 1582-10-04 Julian) in Italy; other countries later"}


def easter(year: int) -> dict:
    """Easter Sunday: Gregorian (Western churches) and Julian (Orthodox), also as a Gregorian date."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month = (h + l_ - 7 * m + 114) // 31
    day = (h + l_ - 7 * m + 114) % 31 + 1
    western = dt.date(year, month, day) if year >= 1583 else None
    # Julian computus (Meeus): the date in the Julian calendar, then converted
    a2, b2, c2 = year % 4, year % 7, year % 19
    d2 = (19 * c2 + 15) % 30
    e2 = (2 * a2 + 4 * b2 - d2 + 34) % 7
    jmonth = (d2 + e2 + 114) // 31
    jday = (d2 + e2 + 114) % 31 + 1
    jd = julian_day_number(year, jmonth, jday, "julian")
    gy, gm, gd = calendar_date(jd, "gregorian")
    return {"year": year,
            "gregorian_easter": western.isoformat() if western else None,
            "julian_easter_julian_calendar": f"{year:04d}-{jmonth:02d}-{jday:02d}",
            "julian_easter_gregorian_date": f"{gy:04d}-{gm:02d}-{int(gd):02d}",
            "method": "Meeus / Jones-Butcher computus (Gregorian), Meeus Julian computus (Orthodox)"}


# --------------------------------------------------------------------------- #
# The Earth
# --------------------------------------------------------------------------- #

def earth_facts(latitude: float = 45.0, height_m: float = 0.0) -> dict:
    """WGS84 shape at a latitude, normal gravity (Somigliana), degree lengths, Foucault pendulum, motions."""
    import erfa
    from astropy.time import Time

    phi = math.radians(latitude)
    s2 = math.sin(phi) ** 2
    n = WGS84_A / math.sqrt(1 - WGS84_E2 * s2)
    m = WGS84_A * (1 - WGS84_E2) / (1 - WGS84_E2 * s2) ** 1.5
    geocentric = math.sqrt(((WGS84_A ** 2 * math.cos(phi)) ** 2 + (WGS84_B ** 2 * math.sin(phi)) ** 2)
                           / ((WGS84_A * math.cos(phi)) ** 2 + (WGS84_B * math.sin(phi)) ** 2))
    gamma_e, k = 9.7803253359, 0.00193185265241
    gravity = gamma_e * (1 + k * s2) / math.sqrt(1 - WGS84_E2 * s2)
    gravity_h = gravity - 3.086e-6 * height_m
    now = Time.now()
    obliquity = math.degrees(erfa.obl06(now.tt.jd1, now.tt.jd2))
    sin_phi = abs(math.sin(phi))
    return {
        "latitude": latitude,
        "ellipsoid": "WGS84 (a = 6378137 m, 1/f = 298.257223563, b = 6356752.314 m)",
        "geocentric_radius_km": round(geocentric / 1000, 3),
        "meridian_radius_of_curvature_km": round(m / 1000, 3),
        "prime_vertical_radius_km": round(n / 1000, 3),
        "one_degree_of_latitude_km": round(math.pi / 180 * m / 1000, 4),
        "one_degree_of_longitude_km": round(math.pi / 180 * n * math.cos(phi) / 1000, 4),
        "geocentric_latitude": round(math.degrees(math.atan((1 - WGS84_E2) * math.tan(phi))), 5),
        "normal_gravity_m_s2": round(gravity, 6),
        "normal_gravity_at_height_m_s2": round(gravity_h, 6),
        "rotation_speed_at_surface_m_s": round(2 * math.pi * n * math.cos(phi) / (SIDEREAL_DAY_H * 3600), 2),
        "foucault_pendulum_turn_hours": round(SIDEREAL_DAY_H / sin_phi, 2) if sin_phi > 1e-9 else None,
        "foucault_degrees_per_hour": round(15.0411 * math.sin(phi), 3),
        "mean_obliquity_now_deg": round(obliquity, 5),
        "sidereal_day": "23h 56m 04.09s", "mean_solar_day": "24h 00m 00s",
        "tropical_year_days": TROPICAL_YEAR, "sidereal_year_days": 365.25636,
        "orbital_speed_km_s": 29.78, "aberration_constant_arcsec": 20.49552,
        "precession_period_years": 25772, "general_precession_arcsec_per_year": 50.29,
        "nutation_main_period_years": 18.61, "nutation_amplitude_arcsec": {"longitude": 17.2, "obliquity": 9.2},
        "proofs": {"rotation": "Foucault pendulum (1851), deflection of falling bodies, Coriolis effect",
                   "revolution": "annual stellar aberration (Bradley 1727), annual parallax (Bessel 1838), "
                                 "Doppler shift of stars over the year"},
    }


def milankovitch(year: float) -> dict:
    """Obliquity (Laskar 1986, |years from 2000| <= 10000), eccentricity and perihelion longitude trends."""
    t = (float(year) - 2000.0) / 10000.0
    if abs(t) > 1.0:
        raise AstroError("the polynomial series are valid within 10,000 years of 2000; longer spans need the "
                         "Berger (1978) / Laskar (2004) solutions (e.g. the Python package climlab)")
    u_ = t
    eps = (84381.448 - 4680.93 * u_ - 1.55 * u_ ** 2 + 1999.25 * u_ ** 3 - 51.38 * u_ ** 4 - 249.67 * u_ ** 5
           - 39.05 * u_ ** 6 + 7.12 * u_ ** 7 + 27.87 * u_ ** 8 + 5.79 * u_ ** 9 + 2.45 * u_ ** 10) / 3600
    centuries = (float(year) - 2000.0) / 100.0
    ecc = 0.01671123 - 0.00004392 * centuries
    perihelion_longitude = (102.93768193 + 0.32327364 * centuries) % 360
    return {"year": year, "obliquity_deg": round(eps, 5),
            "eccentricity": round(ecc, 6), "longitude_of_perihelion_deg": round(perihelion_longitude, 3),
            "cycles": {"precession_years": "about 19,000-23,000 (climatic precession)",
                       "obliquity_years": "about 41,000 (22.1-24.5°)",
                       "eccentricity_years": "about 100,000 and 405,000 (0.000-0.058)"},
            "method": "obliquity: Laskar (1986) polynomial; eccentricity and perihelion: Standish linear rates "
                      "(reliable for a few thousand years)"}
