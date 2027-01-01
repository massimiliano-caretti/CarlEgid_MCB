"""
carlegid_astro core: constants, AstroError, the precision notes, the offline astropy set-up and ephemeris, places
and times (parsing, ISO stamps, local days, sexagesimal formatting).
"""

from __future__ import annotations

import datetime as dt
import math
import os
import re
import warnings
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #

WGS84_A = 6378137.0                       # m, equatorial radius
WGS84_F = 1 / 298.257223563               # flattening
WGS84_B = WGS84_A * (1 - WGS84_F)
WGS84_E2 = WGS84_F * (2 - WGS84_F)
EARTH_RADIUS_KM = 6378.137
SUN_RADIUS_KM = 695700.0                  # IAU 2015 nominal
MOON_RADIUS_KM = 1737.4
K_PENUMBRA = 0.2725076                    # Moon radius / Earth radius used for eclipses (IAU 1982)
K_UMBRA = 0.272281                        # smaller value for the umbra (the lunar valleys; NASA / Espenak)
SOLAR_CONSTANT = 1361.0                   # W m^-2 (TSI, Kopp & Lean 2011)
SYNODIC_MONTH = 29.530588853              # days (mean, J2000)
SIDEREAL_MONTH = 27.321661
ANOMALISTIC_MONTH = 27.554550
DRACONIC_MONTH = 27.212221
TROPICAL_YEAR = 365.24219
SIDEREAL_DAY_H = 23.9344696
REFRACTION_HORIZON = 0.5667               # deg, standard refraction at the horizon
SUN_SEMIDIAMETER = 0.2666                 # deg, mean (rise / set of the upper limb: -0.8333)
PLANETS = ("mercury", "venus", "mars", "jupiter", "saturn", "uranus", "neptune")
BODIES = ("sun", "moon") + PLANETS
NAMES_IT = {"sole": "sun", "luna": "moon", "mercurio": "mercury", "venere": "venus", "marte": "mars",
            "giove": "jupiter", "saturno": "saturn", "urano": "uranus", "nettuno": "neptune"}
TWILIGHTS = (("civil", -6.0), ("nautical", -12.0), ("astronomical", -18.0))


class AstroError(ValueError):
    """A request that cannot be computed (bad date, unknown object, missing library...)."""


_notes: list[str] = []


def note(text: str) -> None:
    """A remark on the precision / method of the current computation (collected by the helper)."""
    if text not in _notes:
        _notes.append(text)


def take_notes() -> list[str]:
    out = list(_notes)
    _notes.clear()
    return out


# --------------------------------------------------------------------------- #
# astropy set-up: offline, quiet, the best ephemeris available
# --------------------------------------------------------------------------- #

_EPHEMERIS = {"name": ""}


def setup(ephemeris_file: str = "") -> str:
    """Offline astropy (no IERS download) and the ephemeris: a JPL .bsp file when usable, else 'builtin'."""
    from astropy.coordinates import solar_system_ephemeris
    from astropy.utils import iers

    iers.conf.auto_download = False
    iers.conf.auto_max_age = None
    try:
        iers.conf.iers_degraded_accuracy = "ignore"
    except Exception:                       # older astropy: the attribute does not exist
        pass
    warnings.filterwarnings("ignore", module="astropy")
    warnings.filterwarnings("ignore", module="erfa")
    warnings.filterwarnings("ignore", message=".*(leap|IERS|ERFA|dubious).*")
    wanted = os.path.expanduser(ephemeris_file or "")
    name = "builtin"
    if wanted and os.path.exists(wanted):
        try:
            import jplephem  # noqa: F401
            solar_system_ephemeris.set(wanted)
            name = os.path.basename(wanted)
        except Exception as exc:
            note(f"JPL ephemeris {os.path.basename(wanted)} not usable ({exc}): astropy's builtin ephemeris used")
            solar_system_ephemeris.set("builtin")
    else:
        solar_system_ephemeris.set("builtin")
    _EPHEMERIS["name"] = name
    return name


def ephemeris_label() -> str:
    name = _EPHEMERIS["name"] or setup()
    if name == "builtin":
        return ("astropy builtin ephemeris (ERFA; Sun / Moon ~1-10 arcsec, planets ~1 arcmin; times of events within "
                "about a minute, eclipse contacts within ~30 s)")
    return f"JPL {name} through astropy + jplephem (positions to milliarcseconds)"


# --------------------------------------------------------------------------- #
# Places and times
# --------------------------------------------------------------------------- #

@dataclass
class Place:
    latitude: float
    longitude: float
    elevation: float = 0.0
    timezone: str = ""
    name: str = ""

    def __post_init__(self):
        if not -90 <= float(self.latitude) <= 90 or not -180 <= float(self.longitude) <= 360:
            raise AstroError(f"invalid coordinates {self.latitude}, {self.longitude}")
        self.latitude, self.longitude = float(self.latitude), float(self.longitude)
        self.elevation = float(self.elevation or 0)
        if self.timezone:
            try:
                ZoneInfo(self.timezone)
            except (ZoneInfoNotFoundError, ValueError):
                raise AstroError(f"unknown time zone {self.timezone!r} (IANA names such as Europe/Rome)") from None

    @property
    def location(self):
        import astropy.units as u
        from astropy.coordinates import EarthLocation
        return EarthLocation.from_geodetic(self.longitude * u.deg, self.latitude * u.deg, self.elevation * u.m)

    @property
    def zone(self):
        return ZoneInfo(self.timezone) if self.timezone else None

    def describe(self) -> dict:
        return {"name": self.name, "latitude": self.latitude, "longitude": self.longitude,
                "elevation_m": self.elevation, "timezone": self.timezone or "UTC"}


def place_from(data: dict | None) -> Place | None:
    if not data:
        return None
    if data.get("latitude") is None or data.get("longitude") is None:
        return None
    return Place(data["latitude"], data["longitude"], data.get("elevation", 0) or 0, data.get("timezone") or "",
                 data.get("name") or "")


def parse_time(value, zone: str = ""):
    """
    An astropy Time (UTC) from an ISO date / date-time (a date alone = local midnight), "now", a JD ("JD2451545.0")
    or an astropy Time. A naive date-time is local time of `zone` (UTC when no zone).
    """
    from astropy.time import Time

    if isinstance(value, Time):
        return value
    if value is None or str(value).strip().lower() in ("", "now", "adesso", "ora"):
        return Time.now()
    text = str(value).strip()
    match = re.fullmatch(r"(?i)(MJD|JD)\s*([-+]?\d+(\.\d+)?)", text)
    if match:
        return Time(float(match.group(2)), format=match.group(1).lower(), scale="utc")
    text = text.replace(" ", "T", 1) if re.match(r"\d{4}-\d\d-\d\d \d", text) else text
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        moment = dt.datetime.fromisoformat(text)
    except ValueError:
        try:
            return Time(text, scale="utc")            # astropy formats (years before 1, fractional days...)
        except Exception:
            raise AstroError(f"date / time not understood: {value!r} (use ISO 8601, e.g. 2027-08-02 or "
                             "2027-08-02T10:00, or JD2451545.0)") from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=ZoneInfo(zone) if zone else dt.timezone.utc)
    return Time(moment.astimezone(dt.timezone.utc).replace(tzinfo=None), scale="utc")


def iso_utc(t, seconds: bool = True) -> str:
    text = t.utc.isot
    return (text[:19] if seconds else text[:16]) + "Z"


def iso_local(t, zone: str, seconds: bool = True) -> str:
    if not zone:
        return iso_utc(t, seconds)
    moment = t.utc.to_datetime(timezone=dt.timezone.utc).astimezone(ZoneInfo(zone))
    return moment.isoformat(timespec="seconds" if seconds else "minutes")


def stamp(t, place: Place | None = None) -> dict:
    """{utc, local} of an instant (local only when the place has a time zone)."""
    out = {"utc": iso_utc(t)}
    if place is not None and place.timezone:
        out["local"] = iso_local(t, place.timezone)
    return out


def _times(t0, t1, step_minutes: float):
    import astropy.units as u
    from astropy.time import Time

    span = (t1 - t0).to_value(u.min)
    count = max(int(math.ceil(span / step_minutes)) + 1, 2)
    return t0 + np.linspace(0, span, count) * u.min if isinstance(t0, Time) else None


def local_day(date_text: str, place: Place):
    """(start, end) of the civil day `date_text` in the place's time zone (UTC day without a zone)."""
    import astropy.units as u

    day = dt.date.fromisoformat(str(date_text)[:10]) if date_text and str(date_text).lower() not in ("now", "today", "oggi") \
        else dt.datetime.now(place.zone or dt.timezone.utc).date()
    start = parse_time(day.isoformat(), place.timezone)
    return start, start + 1 * u.day


def hms(hours: float, decimals: int = 1) -> str:
    sign = "-" if hours < 0 else ""
    hours = abs(hours)
    h = int(hours)
    m = int((hours - h) * 60)
    s = (hours - h - m / 60) * 3600
    if round(s, decimals) >= 60:
        s, m = 0.0, m + 1
    if m >= 60:
        m, h = m - 60, h + 1
    return f"{sign}{h:02d}h {m:02d}m {s:0{3 + decimals if decimals else 2}.{decimals}f}s"


def dms(degrees: float, decimals: int = 0) -> str:
    sign = "-" if degrees < 0 else "+"
    degrees = abs(degrees)
    d = int(degrees)
    m = int((degrees - d) * 60)
    s = (degrees - d - m / 60) * 3600
    if round(s, decimals) >= 60:
        s, m = 0.0, m + 1
    if m >= 60:
        m, d = m - 60, d + 1
    return f"{sign}{d:02d}° {m:02d}′ {s:0{3 + decimals if decimals else 2}.{decimals}f}″"


def duration(hours: float) -> str:
    total = int(round(hours * 3600))
    return f"{total // 3600}h {total % 3600 // 60:02d}m {total % 60:02d}s"


def compass(azimuth: float) -> str:
    points = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")
    return points[int((azimuth % 360) / 22.5 + 0.5) % 16]
