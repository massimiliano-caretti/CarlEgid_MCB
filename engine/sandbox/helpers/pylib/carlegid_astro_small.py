"""
Comets, asteroids and meteor showers for the Astronomy agent (also importable by run_python:
`import carlegid_astro_small as gs`). Every number is computed here from orbital elements, never estimated.

Small bodies: two-body (Keplerian) propagation of heliocentric osculating elements referred to the ecliptic and
equinox J2000 (the MPC and JPL convention): elliptic, parabolic (Barker's equation) and hyperbolic orbits; the
Earth's heliocentric position from astropy (the agent's ephemeris), light-time iterated; geocentric astrometric
RA / Dec (ICRS), distances r and Δ, elongation, phase angle, magnitude (asteroids: IAU H, G system, Bowell et al.
1989; comets: m = M1 + 5 log Δ + K1 log r), and altitude / azimuth for a place. Precision: planetary perturbations
are ignored, so the elements must be recent (an epoch within a few months gives arcsecond-to-arcminute positions; a
comet's magnitude is a forecast with ±1-2 mag of real scatter).

Elements: a dict {name, kind: asteroid|comet, e, q (AU) or a (AU), i, node, peri (deg), tp (perihelion, JD TDB) or
m (mean anomaly, deg) + epoch (JD TDB), H, G | M1, K1}, or one line of the MPC files MPCORB.DAT (asteroids) /
CometEls.txt (comets), parsed by parse_mpc_line.

Meteor showers: the IMO Meteor Shower Calendar's principal showers, each peak given by the solar longitude
(J2000.0) at which it occurs; the peak instant of a year is computed from the Sun's position, with the Moon's
illumination at the peak and the radiant's altitude for a place before dawn.
"""

from __future__ import annotations

import math
import re

import numpy as np

import carlegid_astro as ga

GAUSS_K = 0.01720209895                     # Gaussian gravitational constant (rad / day, AU, solar masses)
OBLIQUITY_J2000 = math.radians(23.4392911)  # IAU 1980 / IERS mean obliquity at J2000.0
LIGHT_DAY_AU = 173.1446326846693            # speed of light, AU per day
MAX_ROWS = 400

# IMO Meteor Shower Calendar (principal showers): peak solar longitude J2000.0 (deg), activity window, ZHR at peak,
# radiant RA / Dec at the peak (deg), geocentric velocity (km/s), parent body.
SHOWERS = (
    ("Quadrantids", "QUA", 283.15, "Dec 28 - Jan 12", 110, 230.0, 49.0, 41, "2003 EH1"),
    ("Lyrids", "LYR", 32.32, "Apr 14 - Apr 30", 18, 271.0, 34.0, 49, "C/1861 G1 Thatcher"),
    ("eta Aquariids", "ETA", 45.5, "Apr 19 - May 28", 50, 338.0, -1.0, 66, "1P/Halley"),
    ("Southern delta Aquariids", "SDA", 127.0, "Jul 12 - Aug 23", 25, 340.0, -16.0, 41, "96P/Machholz"),
    ("alpha Capricornids", "CAP", 127.0, "Jul 3 - Aug 15", 5, 307.0, -10.0, 23, "169P/NEAT"),
    ("Perseids", "PER", 140.0, "Jul 17 - Aug 24", 100, 48.0, 58.0, 59, "109P/Swift-Tuttle"),
    ("Draconids", "DRA", 195.4, "Oct 6 - Oct 10", 10, 262.0, 54.0, 21, "21P/Giacobini-Zinner"),
    ("Orionids", "ORI", 208.0, "Oct 2 - Nov 7", 20, 95.0, 16.0, 66, "1P/Halley"),
    ("Southern Taurids", "STA", 197.0, "Sep 10 - Nov 20", 5, 32.0, 9.0, 27, "2P/Encke"),
    ("Northern Taurids", "NTA", 230.0, "Oct 20 - Dec 10", 5, 58.0, 22.0, 29, "2P/Encke"),
    ("Leonids", "LEO", 235.27, "Nov 6 - Nov 30", 15, 152.0, 22.0, 71, "55P/Tempel-Tuttle"),
    ("Geminids", "GEM", 262.2, "Dec 4 - Dec 20", 150, 112.0, 33.0, 35, "3200 Phaethon"),
    ("Ursids", "URS", 270.7, "Dec 17 - Dec 26", 10, 217.0, 76.0, 33, "8P/Tuttle"),
)


# --------------------------------------------------------------------------- #
# MPC one-line formats
# --------------------------------------------------------------------------- #

def _packed_digit(char: str) -> int:
    """MPC packed month / day: 1-9, then A = 10 ... V = 31."""
    return int(char) if char.isdigit() else ord(char.upper()) - ord("A") + 10


def unpack_epoch(packed: str) -> float:
    """JD (TT) of an MPC packed date such as K24AH = 2024-10-17.0 (I = 18xx, J = 19xx, K = 20xx)."""
    packed = packed.strip()
    if not re.fullmatch(r"[IJK]\d\d[1-9A-C][1-9A-V]", packed):
        raise ga.AstroError(f"packed MPC epoch {packed!r} not understood")
    year = {"I": 1800, "J": 1900, "K": 2000}[packed[0]] + int(packed[1:3])
    return ga.julian_day_number(year, _packed_digit(packed[3]), _packed_digit(packed[4]))


def _field(line: str, start: int, end: int) -> str:
    """Columns start..end, 1-based inclusive, as in the MPC format descriptions."""
    return line[start - 1:end].strip()


def parse_mpc_line(line: str) -> dict:
    """Elements from one line of MPCORB.DAT (asteroids) or CometEls.txt (comets)."""
    text = line.rstrip("\n")
    if len(text) >= 103 and re.fullmatch(r"\d{4}", _field(text, 15, 18) or "x") and _field(text, 31, 39):
        day = float(_field(text, 23, 29))
        tp = ga.julian_day_number(int(_field(text, 15, 18)), int(_field(text, 20, 21)), day)
        out = {"kind": "comet", "q": float(_field(text, 31, 39)), "e": float(_field(text, 42, 49)),
               "peri": float(_field(text, 52, 59)), "node": float(_field(text, 62, 69)),
               "i": float(_field(text, 72, 79)), "tp": tp, "name": _field(text, 103, 158) or _field(text, 1, 12)}
        if _field(text, 92, 95):
            out["M1"] = float(_field(text, 92, 95))
        if _field(text, 97, 100):
            out["K1"] = 2.5 * float(_field(text, 97, 100))      # MPC G: m = H + 5 log Δ + 2.5 G log r
        return out
    if len(text) >= 103 and re.fullmatch(r"[IJK]\d\d[1-9A-C][1-9A-V]", _field(text, 21, 25) or "x"):
        out = {"kind": "asteroid", "epoch": unpack_epoch(_field(text, 21, 25)), "m": float(_field(text, 27, 35)),
               "peri": float(_field(text, 38, 46)), "node": float(_field(text, 49, 57)),
               "i": float(_field(text, 60, 68)), "e": float(_field(text, 71, 79)), "a": float(_field(text, 93, 103)),
               "name": _field(text, 167, 194) or _field(text, 1, 7)}
        if _field(text, 9, 13):
            out["H"] = float(_field(text, 9, 13))
        out["G"] = float(_field(text, 15, 19) or 0.15)
        return out
    raise ga.AstroError("not a line of MPCORB.DAT or CometEls.txt (fixed columns, see minorplanetcenter.net)")


def normalise(elements: dict | str) -> dict:
    """Checked elements with q and a filled in."""
    if isinstance(elements, str):
        elements = parse_mpc_line(elements)
    el = {k: v for k, v in dict(elements or {}).items() if v is not None and v != ""}
    try:
        e = float(el["e"])
        for key in ("i", "node", "peri"):
            el[key] = float(el[key])
    except (KeyError, TypeError, ValueError):
        raise ga.AstroError("orbital elements need e, i, node (Ω), peri (ω) and q or a") from None
    if e < 0:
        raise ga.AstroError("eccentricity must be >= 0")
    if "q" in el:
        el["q"] = float(el["q"])
        el["a"] = el["q"] / (1 - e) if abs(1 - e) > 1e-12 else math.inf
    elif "a" in el and abs(1 - e) > 1e-12:
        el["a"] = float(el["a"])
        el["q"] = el["a"] * (1 - e)
    else:
        raise ga.AstroError("give q (perihelion distance, AU) or a (semi-major axis, AU)")
    if el["q"] <= 0:
        raise ga.AstroError("the perihelion distance must be positive")
    if "tp" not in el and not ("m" in el and "epoch" in el and e < 1):
        raise ga.AstroError("give tp (time of perihelion, JD) or, for an elliptic orbit, m (mean anomaly) + epoch (JD)")
    el["e"] = e
    el.setdefault("kind", "comet" if e >= 0.98 or "M1" in el else "asteroid")
    el.setdefault("name", "object")
    return el


# --------------------------------------------------------------------------- #
# Kepler's equation and positions
# --------------------------------------------------------------------------- #

def orbital_plane(el: dict, jd_tdb: float) -> tuple[float, float, float]:
    """(x, y, r) in the orbital plane (AU; x towards perihelion) at a TDB Julian date."""
    e, q = el["e"], el["q"]
    if abs(e - 1) < 1e-12:                                    # parabola: Barker's equation
        w = 3 * GAUSS_K / math.sqrt(2 * q ** 3) * (jd_tdb - el["tp"])
        y_root = (w / 2 + math.sqrt(w * w / 4 + 1)) ** (1 / 3)
        s = y_root - 1 / y_root                               # tan(ν / 2)
        nu = 2 * math.atan(s)
        r = q * (1 + s * s)
        return r * math.cos(nu), r * math.sin(nu), r
    if e < 1:
        a = el["a"]
        n = GAUSS_K / a ** 1.5
        m = (math.radians(el["m"]) + n * (jd_tdb - el["epoch"])) if "tp" not in el else n * (jd_tdb - el["tp"])
        m = math.remainder(m, 2 * math.pi)
        big_e = m if e < 0.8 else math.pi * (1 if m >= 0 else -1)
        for _ in range(100):
            step = (big_e - e * math.sin(big_e) - m) / (1 - e * math.cos(big_e))
            big_e -= step
            if abs(step) < 1e-14:
                break
        x, y = a * (math.cos(big_e) - e), a * math.sqrt(1 - e * e) * math.sin(big_e)
        return x, y, math.hypot(x, y)
    a = abs(el["a"])                                          # hyperbola
    n = GAUSS_K / a ** 1.5
    m = n * (jd_tdb - el["tp"])
    h = math.asinh(m / e) if abs(m) > 1e-12 else 0.0
    for _ in range(200):
        step = (e * math.sinh(h) - h - m) / (e * math.cosh(h) - 1)
        h -= step
        if abs(step) < 1e-14:
            break
    x, y = a * (e - math.cosh(h)), a * math.sqrt(e * e - 1) * math.sinh(h)
    return x, y, math.hypot(x, y)


def heliocentric_equatorial(el: dict, jd_tdb: float) -> np.ndarray:
    """Heliocentric position (AU), equatorial J2000 axes (≈ ICRS), at a TDB Julian date."""
    x, y, _ = orbital_plane(el, jd_tdb)
    w, node, inc = (math.radians(el[k]) for k in ("peri", "node", "i"))
    cw, sw, cn, sn, ci, si = math.cos(w), math.sin(w), math.cos(node), math.sin(node), math.cos(inc), math.sin(inc)
    ecliptic = np.array([(cn * cw - sn * sw * ci) * x + (-cn * sw - sn * cw * ci) * y,
                         (sn * cw + cn * sw * ci) * x + (-sn * sw + cn * cw * ci) * y,
                         (sw * si) * x + (cw * si) * y])
    ce, se = math.cos(OBLIQUITY_J2000), math.sin(OBLIQUITY_J2000)
    return np.array([ecliptic[0], ce * ecliptic[1] - se * ecliptic[2], se * ecliptic[1] + ce * ecliptic[2]])


def _earth_heliocentric(t) -> np.ndarray:
    from astropy.coordinates import get_body_barycentric
    import astropy.units as u

    earth = get_body_barycentric("earth", t).xyz.to_value(u.au)
    sun = get_body_barycentric("sun", t).xyz.to_value(u.au)
    return np.asarray(earth - sun, dtype=float)


def magnitude(el: dict, r: float, delta: float, phase_deg: float) -> float | None:
    if el.get("H") is not None and el.get("kind") != "comet":
        g = float(el.get("G", 0.15))
        tan_half = math.tan(math.radians(phase_deg) / 2)
        phi1 = math.exp(-3.33 * tan_half ** 0.63)
        phi2 = math.exp(-1.87 * tan_half ** 1.22)
        return float(el["H"]) + 5 * math.log10(r * delta) - 2.5 * math.log10((1 - g) * phi1 + g * phi2)
    if el.get("M1") is not None:
        return float(el["M1"]) + 5 * math.log10(delta) + float(el.get("K1", 10.0)) * math.log10(r)
    if el.get("H") is not None:                                # a comet given with H / G as MPC writes them
        return float(el["H"]) + 5 * math.log10(delta) + 2.5 * float(el.get("G", 4.0)) * math.log10(r)
    return None


def position(elements: dict | str, time_value, place: ga.Place | None = None) -> dict:
    """Where a comet / asteroid is at an instant (see the module docstring)."""
    from astropy.coordinates import GCRS, CartesianRepresentation, SkyCoord, get_constellation
    import astropy.units as u

    el = normalise(elements)
    t = ga.parse_time(time_value, place.timezone if place else "")
    earth = _earth_heliocentric(t)
    jd = float(t.tdb.jd)
    body = heliocentric_equatorial(el, jd)
    for _ in range(3):                                        # light-time: where the body was when the light left
        delta = float(np.linalg.norm(body - earth))
        body = heliocentric_equatorial(el, jd - delta / LIGHT_DAY_AU)
    geo = body - earth
    delta = float(np.linalg.norm(geo))
    r = float(np.linalg.norm(body))
    sun_distance = float(np.linalg.norm(earth))
    elongation = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(geo, -earth)) / (delta * sun_distance)))))
    phase = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(body, geo)) / (r * delta)))))
    coord = SkyCoord(CartesianRepresentation(*(geo * u.au)), frame=GCRS(obstime=t))
    ra, dec = float(coord.spherical.lon.deg) % 360, float(coord.spherical.lat.deg)
    row = {"object": el["name"], **ga.stamp(t, place), "ra": ga.hms(ra / 15), "dec": ga.dms(dec),
           "ra_deg": round(ra, 5), "dec_deg": round(dec, 5),
           "constellation": str(get_constellation(SkyCoord(ra * u.deg, dec * u.deg, frame="icrs"))),
           "sun_distance_au": round(r, 5), "earth_distance_au": round(delta, 5),
           "elongation_deg": round(elongation, 2), "phase_angle_deg": round(phase, 2)}
    mag = magnitude(el, r, delta, phase)
    if mag is not None:
        row["magnitude"] = round(mag, 1)
    if place is not None:
        h = ga.altaz(coord, t, place)
        row["altitude"] = round(float(h.alt.deg), 2)
        row["azimuth"] = round(float(h.az.deg), 2)
        row["direction"] = ga.compass(float(h.az.deg))
    return row


def small_body(elements: dict | str, args: dict, place: ga.Place | None = None) -> dict:
    """One position (time) or an ephemeris (start, stop | days, step_hours) of a comet / asteroid."""
    import astropy.units as u

    el = normalise(elements)
    zone = place.timezone if place else ""
    orbit = {"name": el["name"], "kind": el["kind"], "e": el["e"], "q_au": round(el["q"], 6),
             "i_deg": el["i"], "node_deg": el["node"], "peri_deg": el["peri"]}
    if el["e"] < 1:
        orbit["a_au"] = round(el["a"], 6)
        orbit["period_years"] = round(el["a"] ** 1.5, 3)
        orbit["aphelion_au"] = round(el["a"] * (1 + el["e"]), 4)
    if "tp" in el:
        orbit["perihelion"] = ga.stamp(ga.parse_time(f"JD{el['tp']}"), place)
    ga.note("two-body orbit from the given osculating elements (J2000 ecliptic): planetary perturbations ignored, "
            "so positions drift as the elements age; magnitudes of comets are forecasts (±1-2 mag)")
    if not (args.get("start") or args.get("stop") or args.get("days")):
        return {"orbit": orbit, "position": position(el, args.get("time"), place)}
    start = ga.parse_time(args.get("start") or args.get("time"), zone)
    stop = ga.parse_time(args["stop"], zone) if args.get("stop") else start + float(args.get("days") or 30) * u.day
    if stop <= start:
        raise ga.AstroError("stop must be after start")
    step = float(args.get("step_hours") or 24)
    count = int((stop - start).to_value(u.hour) / max(step, 1e-3)) + 1
    if count > MAX_ROWS:
        raise ga.AstroError(f"{count} rows: at most {MAX_ROWS} (use a larger step_hours)")
    return {"orbit": orbit, "rows": [position(el, start + k * step * u.hour, place) for k in range(count)]}


# --------------------------------------------------------------------------- #
# Meteor showers
# --------------------------------------------------------------------------- #

def sun_longitude_j2000(times) -> np.ndarray:
    """Geocentric ecliptic longitude of the Sun referred to the mean equinox of J2000.0 (as the IMO gives λ☉)."""
    from astropy.coordinates import GeocentricMeanEcliptic, get_sun
    return np.atleast_1d(get_sun(times).transform_to(GeocentricMeanEcliptic(equinox="J2000")).lon.deg)


def meteor_showers(year: int, place: ga.Place | None = None, only: str = "") -> dict:
    """The principal showers of a year: peak instants from the solar longitude, Moon at the peak, radiant altitude."""
    from astropy.coordinates import SkyCoord, get_body, get_sun
    from astropy.time import Time
    import astropy.units as u

    rows = []
    wanted = only.strip().lower()
    for name, code, longitude, window, zhr, ra, dec, speed, parent in SHOWERS:
        if wanted and wanted not in (name.lower(), code.lower()):
            continue
        # a shower peaking in early January (Quadrantids) is found in its own year
        t0 = Time(f"{year}-01-01T00:00:00", scale="utc") - 1 * u.day
        t1 = Time(f"{year + 1}-01-01T00:00:00", scale="utc")
        found = [t for t in ga._angle_crossings(sun_longitude_j2000, longitude, t0, t1, 24 * 60)
                 if int(ga.iso_utc(t)[:4]) == year]
        if not found:
            continue
        t = found[0]
        moon, sun = get_body("moon", t), get_sun(t)
        separation = float(moon.separation(sun).rad)
        r_sun, r_moon = float(sun.distance.to_value(u.km)), float(moon.distance.to_value(u.km))
        phase_angle = math.atan2(r_sun * math.sin(separation), r_moon - r_sun * math.cos(separation))
        row = {"shower": name, "code": code, "peak": ga.stamp(t, place), "solar_longitude_j2000": longitude,
               "active": window, "zhr": zhr, "radiant_ra_deg": ra, "radiant_dec_deg": dec, "velocity_km_s": speed,
               "parent": parent, "moon_illuminated_percent": round((1 + math.cos(phase_angle)) / 2 * 100, 0)}
        if place is not None:
            radiant = SkyCoord(ra * u.deg, dec * u.deg, frame="icrs")
            night = ga.local_day(ga.iso_local(t, place.timezone)[:10] if place.timezone else ga.iso_utc(t)[:10],
                                 place)[0]
            times = night + np.linspace(0, 24, 97) * u.hour
            dark = ga._altitudes("sun", times, place) < -18
            altitudes = ga.altaz(radiant, times, place).alt.deg
            if dark.any():
                best = int(np.argmax(np.where(dark, altitudes, -99)))
                row["radiant_best_dark"] = {**ga.stamp(times[best], place),
                                            "altitude_deg": round(float(altitudes[best]), 1)}
                if altitudes[best] > 0:
                    # the rate a single observer sees under a perfect sky with the radiant at that altitude
                    row["expected_rate_per_hour"] = round(zhr * math.sin(math.radians(float(altitudes[best]))), 0)
            else:
                row["radiant_best_dark"] = None
        rows.append(row)
    ga.note("peaks from the IMO Meteor Shower Calendar solar longitudes (J2000.0); real peaks vary by hours, ZHR "
            "by year (outbursts are not predicted here); the expected rate assumes a perfect dark sky (limiting "
            "magnitude 6.5) and no Moon")
    return {"year": year, "showers": sorted(rows, key=lambda r: r["peak"]["utc"])}
