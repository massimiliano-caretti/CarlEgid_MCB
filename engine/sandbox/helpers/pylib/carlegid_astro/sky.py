"""
carlegid_astro objects and root finding: Sun, Moon, planets, catalogue stars (embedded list or a user catalogue),
coordinates and altitudes, and the vectorised bisection / minimum search on a time grid used by the events.
"""

from __future__ import annotations

import csv
import gzip
import math
import os
import re

import carlegid_astro_stars as catalogue
import numpy as np

from carlegid_astro.core import (
    BODIES,
    MOON_RADIUS_KM,
    NAMES_IT,
    REFRACTION_HORIZON,
    SUN_RADIUS_KM,
    AstroError,
    Place,
    _times,
    note,
)

# --------------------------------------------------------------------------- #
# Objects: Sun, Moon, planets, catalogue stars, coordinates
# --------------------------------------------------------------------------- #

_external: list[tuple] = []


def load_catalogue(path: str, max_magnitude: float = 6.5) -> int:
    """
    Reads a larger star catalogue the user has (added to the embedded list for charts and lookups):
      - Hipparcos hip_main.dat (pipe-separated: HIP field 1, Vmag 5, RAdeg 8, DEdeg 9);
      - Yale Bright Star Catalogue bsc5.dat (fixed columns: name 5-14, RA 76-83, Dec 84-90, V 103-107);
      - a CSV with columns for RA (deg or hours: ra / ra_deg / RAdeg / ra_hours), Dec, magnitude (mag / vmag) and
        optionally a name (proper / name) - e.g. the HYG database.
    Returns the number of stars kept (magnitude <= max_magnitude).
    """
    path = os.path.expanduser(path)
    if not os.path.exists(path):
        raise AstroError(f"star catalogue not found: {path}")
    rows: list[tuple] = []
    base = os.path.basename(path).lower()
    opener = gzip.open if path.lower().endswith(".gz") else open
    with opener(path, "rt", encoding="latin-1") as handle:
        if base.startswith("hip_main") or (".dat" in base and "|" in handle.readline()):
            handle.seek(0)
            for line in handle:
                parts = line.split("|")
                try:
                    mag, ra, dec = float(parts[5]), float(parts[8]), float(parts[9])
                except (IndexError, ValueError):
                    continue
                if mag <= max_magnitude:
                    rows.append((f"HIP {parts[1].strip()}", ra, dec, mag))
        elif base.startswith("bsc5") or base.startswith("catalog"):
            handle.seek(0)
            for line in handle:
                try:
                    ra = (int(line[75:77]) + int(line[77:79]) / 60 + float(line[79:83]) / 3600) * 15
                    sign = -1 if line[83] == "-" else 1
                    dec = sign * (int(line[84:86]) + int(line[86:88]) / 60 + int(line[88:90]) / 3600)
                    mag = float(line[102:107])
                except (ValueError, IndexError):
                    continue
                if mag <= max_magnitude:
                    rows.append((line[4:14].strip() or f"HR {line[0:4].strip()}", ra, dec, mag))
        else:
            handle.seek(0)
            reader = csv.DictReader(handle)
            fields = {name.lower(): name for name in reader.fieldnames or []}

            def pick(*names):
                return next((fields[n] for n in names if n in fields), None)
            ra_deg, ra_h = pick("ra_deg", "radeg", "ra_degrees"), pick("ra_hours", "rahours")
            ra_any, dec_key = pick("ra"), pick("dec", "dec_deg", "dedeg", "de")
            mag_key, name_key = pick("mag", "vmag", "v"), pick("proper", "name")
            if not (dec_key and mag_key and (ra_deg or ra_h or ra_any)):
                raise AstroError("CSV catalogue: columns ra (deg or hours), dec and mag are needed")
            for row in reader:
                try:
                    if ra_deg:
                        ra = float(row[ra_deg])
                    elif ra_h:
                        ra = float(row[ra_h]) * 15
                    else:
                        ra = float(row[ra_any])
                        ra = ra * 15 if "hyg" in base or ra <= 24 and "hour" in ra_any.lower() else ra
                    dec, mag = float(row[dec_key]), float(row[mag_key])
                except (TypeError, ValueError):
                    continue
                if mag <= max_magnitude:
                    rows.append(((row.get(name_key) or "").strip() if name_key else "", ra, dec, mag))
    _external.clear()
    _external.extend(rows)
    note(f"star catalogue {os.path.basename(path)}: {len(rows)} stars to magnitude {max_magnitude}")
    return len(rows)


def _hms_deg(text: str) -> float:
    h, m, s = (float(x) for x in text.split())
    return (h + m / 60 + s / 3600) * 15


def _dms_deg(text: str) -> float:
    sign = -1 if text.strip().startswith("-") else 1
    d, m, s = (abs(float(x)) for x in text.split())
    return sign * (d + m / 60 + s / 3600)


def star_table() -> list[dict]:
    """The embedded stars and deep-sky objects as dicts (RA / Dec in degrees, J2000)."""
    rows = [{"name": s[0], "constellation": s[1], "ra": _hms_deg(s[2]), "dec": _dms_deg(s[3]), "mag": s[4],
             "distance_ly": s[5], "notes": s[6], "kind": "star"} for s in catalogue.STARS]
    rows += [{"name": d[0], "constellation": d[1], "ra": _hms_deg(d[2]), "dec": _dms_deg(d[3]), "mag": d[4],
              "kind": d[5], "distance_ly": d[6], "notes": d[7]} for d in catalogue.DEEP_SKY]
    return rows


def find_star(name: str) -> dict | None:
    key = str(name or "").strip().lower()
    key = catalogue.ALIASES.get(key, key)
    for row in star_table():
        if row["name"].lower() == key:
            return row
    for row in star_table():
        if key and key in row["name"].lower():
            return row
    return None


def body_name(name: str) -> str:
    key = str(name or "").strip().lower()
    return NAMES_IT.get(key, key)


def skycoord_of(name: str, t, place: Place | None = None):
    """
    The apparent position of a Sun / Moon / planet (topocentric when a place is given), a catalogue star or deep-sky
    object, or "ra dec" in degrees / "hh mm ss +dd mm ss" (ICRS).
    """
    import astropy.units as u
    from astropy.coordinates import SkyCoord, get_body

    key = body_name(name)
    if key in BODIES:
        return get_body(key, t, place.location if place else None)
    star = find_star(key)
    if star is not None:
        return SkyCoord(star["ra"] * u.deg, star["dec"] * u.deg, frame="icrs")
    try:
        if re.fullmatch(r"\s*[-+]?\d+(\.\d+)?\s*[ ,]\s*[-+]?\d+(\.\d+)?\s*", str(name)):
            ra, dec = (float(x) for x in re.split(r"[ ,]+", str(name).strip()))
            return SkyCoord(ra * u.deg, dec * u.deg, frame="icrs")
        return SkyCoord(str(name), unit=(u.hourangle, u.deg), frame="icrs")
    except Exception:
        raise AstroError(f"unknown object {name!r}: give the Sun, the Moon, a planet, a star of the list (e.g. Vega, "
                         "Sirius, Polaris), a Messier object of the list, or 'RA Dec' in degrees") from None


def altaz(coord, t, place: Place, refraction: bool = False):
    """Horizontal coordinates (geometric unless refraction=True: standard 1010 hPa / 10 °C)."""
    import astropy.units as u
    from astropy.coordinates import AltAz

    kwargs = {"pressure": 1010 * u.hPa, "temperature": 10 * u.deg_C, "relative_humidity": 0.5,
              "obswl": 0.55 * u.micron} if refraction else {}
    return coord.transform_to(AltAz(obstime=t, location=place.location, **kwargs))


def _altitudes(name: str, times, place: Place) -> np.ndarray:
    coord = skycoord_of(name, times, place)
    return np.atleast_1d(altaz(coord, times, place).alt.deg)


def _semidiameter(name: str, times, place: Place) -> np.ndarray:
    import astropy.units as u
    from astropy.coordinates import get_body

    key = body_name(name)
    radius = {"sun": SUN_RADIUS_KM, "moon": MOON_RADIUS_KM}.get(key)
    if radius is None:
        return np.zeros(np.size(times.jd))
    distance = get_body(key, times, place.location).distance.to_value(u.km)
    return np.degrees(np.arcsin(radius / np.atleast_1d(distance)))


def standard_altitude(name: str, times, place: Place) -> np.ndarray:
    """Altitude of the centre at rise / set: refraction + semidiameter (upper limb on the horizon)."""
    key = body_name(name)
    if key in ("sun", "moon"):
        return -(REFRACTION_HORIZON + _semidiameter(key, times, place))
    return np.full(np.size(times.jd), -REFRACTION_HORIZON)


# --------------------------------------------------------------------------- #
# Root finding on a time grid (vectorised bisection)
# --------------------------------------------------------------------------- #

def _crossings(function, t0, t1, step_minutes: float = 10.0, iterations: int = 16):
    """
    Instants in [t0, t1] where function(times) changes sign: [(time, rising?)]. function takes an astropy Time array
    and returns values (numpy). A grid of step_minutes, then a bisection of every bracket at once (2^-16 of the step).
    """
    times = _times(t0, t1, step_minutes)
    values = np.asarray(function(times), dtype=float)
    signs = np.sign(values)
    index = np.nonzero((signs[:-1] != signs[1:]) & (signs[:-1] != 0) | (signs[:-1] == 0) & (signs[1:] != 0))[0]
    if index.size == 0:
        return []
    low, high = times[index], times[index + 1]
    low_value = values[index]
    for _ in range(iterations):
        middle = low + (high - low) * 0.5
        middle_value = np.asarray(function(middle), dtype=float)
        same = np.sign(middle_value) == np.sign(low_value)
        low = _where(same, middle, low)
        high = _where(same, high, middle)
        low_value = np.where(same, middle_value, low_value)
    found = low + (high - low) * 0.5
    rising = values[index + 1] > values[index]
    return [(found[i], bool(rising[i])) for i in range(len(index))]


def _scalar(value) -> float:
    return float(np.ravel(np.asarray(value, dtype=float))[0])


def _where(mask, a, b):
    from astropy.time import Time
    return Time(np.where(mask, a.jd1, b.jd1), np.where(mask, a.jd2, b.jd2), format="jd", scale=a.scale)


def _wrap180(values):
    return (np.asarray(values) + 180.0) % 360.0 - 180.0


def _angle_crossings(angle_function, target: float, t0, t1, step_minutes: float):
    """Instants where an angle (deg, increasing modulo 360) passes `target` (the 360 jump is not a crossing)."""
    def function(times):
        return _wrap180(angle_function(times) - target)
    found = []
    for t, rising in _crossings(function, t0, t1, step_minutes):
        if rising and abs(_scalar(function(t))) < 1.0:
            found.append(t)
    return found


def _minimum(function, t0, t1, step_minutes: float, iterations: int = 40):
    """The instant of the smallest value of function on [t0, t1] (grid, then golden-section search) and the value."""
    import astropy.units as u

    times = _times(t0, t1, step_minutes)
    values = np.asarray(function(times), dtype=float)
    k = int(np.argmin(values))
    a = times[max(k - 1, 0)]
    b = times[min(k + 1, len(times) - 1)]
    ratio = (math.sqrt(5) - 1) / 2
    span = (b - a).to_value(u.s)
    left = a + (1 - ratio) * span * u.s
    right = a + ratio * span * u.s
    f_left, f_right = _scalar(function(left)), _scalar(function(right))
    for _ in range(iterations):
        if f_left < f_right:
            b, right, f_right = right, left, f_left
            span = (b - a).to_value(u.s)
            left = a + (1 - ratio) * span * u.s
            f_left = _scalar(function(left))
        else:
            a, left, f_left = left, right, f_right
            span = (b - a).to_value(u.s)
            right = a + ratio * span * u.s
            f_right = _scalar(function(right))
        if span < 0.5:
            break
    best = a + (b - a) * 0.5
    return best, _scalar(function(best))
