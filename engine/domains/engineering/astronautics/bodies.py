"""
Constants of the Sun, the planets and the Moon used by the orbital computations, and approximate planet positions.

  BODIES        gravitational parameter (m³/s²), equatorial radius (m), J2, sidereal rotation rate (rad/s), mean
                distance from the Sun (m) — IAU / JPL values (sources in SOURCES), kept as data so that every
                constant the agent uses is cited and never recalled by the model
  body(name)    lookup by English or Italian name, case-insensitive
  heliocentric(planet, jd_tdb)  position (m) and velocity (m/s) in the ecliptic J2000 frame from the JPL
                "Approximate Positions of the Planets" Keplerian elements (E. M. Standish, table 1, valid
                1800-2050): errors of a few arcminutes for the inner planets, enough for mission design (launch
                windows, porkchop plots); precise ephemerides need SPICE kernels (spiceypy) or Orekit in run_python
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from engine.domains.engineering.astronautics import AstronauticsError

AU = 1.495978707e11                 # m (IAU 2012, exact)
G0 = 9.80665                        # m/s², standard gravity (exact)
DAY = 86400.0
JULIAN_CENTURY = 36525.0
J2000 = 2451545.0                   # JD of 2000-01-01 12:00 TT
OBLIQUITY_J2000 = math.radians(23.43928)
SOLAR_CONSTANT = 1361.0             # W/m² at 1 AU (TSI, Kopp & Lean 2011; IAU 2015 B3 nominal 1361 W/m²)
SIDEREAL_DAY = 86164.0905           # s
EARTH_ROTATION = 7.292115e-5        # rad/s (IERS)
SUN_SYNC_RATE = 2 * math.pi / (365.2421897 * DAY)   # rad/s: the node must follow the mean Sun

SOURCES = {
    "gm": "JPL planetary and lunar ephemerides DE440 constants (Park et al. 2021) / IAU 2015 nominal values",
    "radius": "IAU WGCCRE 2015 report (Archinal et al. 2018), equatorial radii; Earth: WGS 84",
    "j2": "EGM2008 (Earth), MRO120D (Mars), GRAIL GL0660B (Moon)",
    "elements": "E. M. Standish, 'Keplerian Elements for Approximate Positions of the Major Planets', JPL SSD, "
                "table 1 (1800 AD - 2050 AD)",
}


@dataclass(frozen=True)
class Body:
    key: str
    name: str
    gm: float                       # m³/s²
    radius: float                   # m, equatorial
    j2: float = 0.0
    rotation: float = 0.0           # rad/s, sidereal
    sun_distance: float = 0.0       # m, semi-major axis of the heliocentric orbit (0 for the Sun / the Moon)
    aliases: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        data = {"name": self.name, "gm_m3_s2": self.gm, "radius_km": self.radius / 1e3}
        if self.j2:
            data["j2"] = self.j2
        if self.rotation:
            data["rotation_rad_s"] = self.rotation
        if self.sun_distance:
            data["sun_distance_AU"] = self.sun_distance / AU
        return data


_BODIES = (
    Body("sun", "Sun", 1.32712440041279e20, 695_700e3, aliases=("sole",)),
    Body("mercury", "Mercury", 2.2031868551e13, 2_440.53e3, sun_distance=0.38709927 * AU, aliases=("mercurio",)),
    Body("venus", "Venus", 3.24858592e14, 6_051.8e3, sun_distance=0.72333566 * AU, aliases=("venere",)),
    Body("earth", "Earth", 3.986004418e14, 6_378.137e3, 1.08262668e-3, EARTH_ROTATION, 1.00000261 * AU,
         ("terra",)),
    Body("moon", "Moon", 4.902800118e12, 1_737.4e3, 2.0323e-4, 2.6616995e-6, aliases=("luna",)),
    Body("mars", "Mars", 4.282837362e13, 3_396.19e3, 1.96045e-3, 7.0882181e-5, 1.52371034 * AU, ("marte",)),
    Body("jupiter", "Jupiter", 1.26686531900e17, 71_492e3, 1.4736e-2, 1.7585e-4, 5.20288700 * AU, ("giove",)),
    Body("saturn", "Saturn", 3.7931206234e16, 60_268e3, 1.6298e-2, 1.6378e-4, 9.53667594 * AU, ("saturno",)),
    Body("uranus", "Uranus", 5.793951256e15, 25_559e3, 3.3434e-3, -1.0124e-4, 19.18916464 * AU, ("urano",)),
    Body("neptune", "Neptune", 6.835099970e15, 24_764e3, 3.411e-3, 1.0834e-4, 30.06992276 * AU, ("nettuno",)),
)
BODIES = {b.key: b for b in _BODIES}
MOON_DISTANCE = 384_400e3           # m, mean Earth-Moon distance

# Standish table 1: a (AU), e, I (deg), L (deg), long. perihelion (deg), long. node (deg), then the rates per century
_ELEMENTS = {
    "mercury": ((0.38709927, 0.20563593, 7.00497902, 252.25032350, 77.45779628, 48.33076593),
                (0.00000037, 0.00001906, -0.00594749, 149472.67411175, 0.16047689, -0.12534081)),
    "venus": ((0.72333566, 0.00677672, 3.39467605, 181.97909950, 131.60246718, 76.67984255),
              (0.00000390, -0.00004107, -0.00078890, 58517.81538729, 0.00268329, -0.27769418)),
    "earth": ((1.00000261, 0.01671123, -0.00001531, 100.46457166, 102.93768193, 0.0),
              (0.00000562, -0.00004392, -0.01294668, 35999.37244981, 0.32327364, 0.0)),
    "mars": ((1.52371034, 0.09339410, 1.84969142, -4.55343205, -23.94362959, 49.55953891),
             (0.00001847, 0.00007882, -0.00813131, 19140.30268499, 0.44441088, -0.29257343)),
    "jupiter": ((5.20288700, 0.04838624, 1.30439695, 34.39644051, 14.72847983, 100.47390909),
                (-0.00011607, -0.00013253, -0.00183714, 3034.74612775, 0.21252668, 0.20469106)),
    "saturn": ((9.53667594, 0.05386179, 2.48599187, 49.95424423, 92.59887831, 113.66242448),
               (-0.00125060, -0.00050991, 0.00193609, 1222.49362201, -0.41897216, -0.28867794)),
    "uranus": ((19.18916464, 0.04725744, 0.77263783, 313.23810451, 170.95427630, 74.01692503),
               (-0.00196176, -0.00004397, -0.00242939, 428.48202785, 0.40805281, 0.04240589)),
    "neptune": ((30.06992276, 0.00859048, 1.77004347, -55.12002969, 44.96476227, 131.78422574),
                (0.00026291, 0.00005105, 0.00035372, 218.45945325, -0.32241464, -0.00508664)),
}
ELEMENTS_VALID_JD = (2378497.0, 2470172.0)          # 1800-01-01 .. 2050-12-31


def body(name: str) -> Body:
    """A body by key, English or Italian name ("Earth", "terra", "Marte")."""
    text = str(name or "earth").strip().lower()
    for item in _BODIES:
        if text == item.key or text == item.name.lower() or text in item.aliases:
            return item
    raise AstronauticsError(f"unknown body {name!r}: one of {', '.join(BODIES)}")


def julian_date(when) -> float:
    """JD of an ISO date / datetime ("2026-11-03", "2026-11-03T12:00:00Z"), a JD number, or a datetime (UTC)."""
    from datetime import datetime, timezone

    if isinstance(when, (int, float)):
        return float(when)
    if isinstance(when, datetime):
        moment = when
    else:
        text = str(when or "").strip()
        if not text:
            raise AstronauticsError("a date is required (ISO 8601, e.g. 2026-11-03 or 2026-11-03T12:00:00Z)")
        try:
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            raise AstronauticsError(f"not an ISO 8601 date: {text!r}") from None
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
    seconds = (moment - datetime(2000, 1, 1, 12)).total_seconds()
    return J2000 + seconds / DAY


def iso_date(jd: float) -> str:
    from datetime import datetime, timedelta

    return (datetime(2000, 1, 1, 12) + timedelta(days=float(jd) - J2000)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _solve_kepler(mean_anomaly: float, e: float) -> float:
    big_e = mean_anomaly if e < 0.8 else math.pi
    for _ in range(50):
        step = (big_e - e * math.sin(big_e) - mean_anomaly) / (1 - e * math.cos(big_e))
        big_e -= step
        if abs(step) < 1e-14:
            break
    return big_e


def heliocentric(planet: str, jd: float) -> tuple[np.ndarray, np.ndarray]:
    """Position (m) and velocity (m/s) of a planet, ecliptic and mean equinox J2000 (Standish elements)."""
    key = body(planet).key
    if key not in _ELEMENTS:
        raise AstronauticsError(f"{planet}: approximate heliocentric elements exist for the planets only "
                                f"({', '.join(_ELEMENTS)})")
    if not ELEMENTS_VALID_JD[0] <= jd <= ELEMENTS_VALID_JD[1]:
        raise AstronauticsError("the approximate planet elements are valid from 1800 to 2050: use SPICE kernels "
                                "(spiceypy) for other dates")
    base, rate = _ELEMENTS[key]
    t = (jd - J2000) / JULIAN_CENTURY
    a, e, inc, mean_long, peri, node = (b + r * t for b, r in zip(base, rate))
    a *= AU
    inc, node = math.radians(inc), math.radians(node)
    argp = math.radians(peri) - node
    mean_anomaly = math.radians((mean_long - peri + 180.0) % 360.0 - 180.0)
    big_e = _solve_kepler(mean_anomaly, e)
    nu = 2 * math.atan2(math.sqrt(1 + e) * math.sin(big_e / 2), math.sqrt(1 - e) * math.cos(big_e / 2))
    from engine.domains.engineering.astronautics.orbits import elements_to_state

    return elements_to_state(BODIES["sun"].gm, a, e, inc, node, argp, nu)


def planet_table(jd: float) -> list[dict]:
    """Heliocentric distance and ecliptic longitude of every planet at a date (for a quick overview)."""
    rows = []
    for key in _ELEMENTS:
        r, v = heliocentric(key, jd)
        rows.append({"planet": BODIES[key].name, "distance_AU": float(np.linalg.norm(r) / AU),
                     "ecliptic_longitude_deg": math.degrees(math.atan2(r[1], r[0])) % 360,
                     "speed_km_s": float(np.linalg.norm(v) / 1e3)})
    return rows


def body_constants(name: str = "earth") -> dict:
    """The constants of one body, with their sources (an operation of the agent's compute tool)."""
    item = body(name)
    return {**item.to_dict(), "sources": {k: v for k, v in SOURCES.items() if k != "elements"}}
