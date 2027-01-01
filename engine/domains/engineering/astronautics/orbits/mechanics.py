"""The core in SI: Kepler's equation, state vectors, universal propagation, Lambert, frames, drag."""

from __future__ import annotations

import math

import numpy as np

from engine.domains.engineering.astronautics import AstronauticsError
from engine.domains.engineering.astronautics.bodies import (BODIES)

from engine.domains.engineering.astronautics.orbits.common import TWO_PI, WGS84_F


# --------------------------------------------------------------------------- #
# Core
# --------------------------------------------------------------------------- #

def stumpff(z: float) -> tuple[float, float]:
    """Stumpff functions C(z), S(z)."""
    if z > 1e-8:
        s = math.sqrt(z)
        return (1 - math.cos(s)) / z, (s - math.sin(s)) / s ** 3
    if z < -1e-8:
        s = math.sqrt(-z)
        return (math.cosh(s) - 1) / -z, (math.sinh(s) - s) / s ** 3
    return 0.5 - z / 24 + z * z / 720, 1 / 6 - z / 120 + z * z / 5040


def kepler_E(mean_anomaly: float, e: float) -> float:
    """Eccentric anomaly (elliptic orbit) from the mean anomaly, Newton's method."""
    m = math.fmod(mean_anomaly, TWO_PI)
    big_e = m if e < 0.8 else math.pi
    for _ in range(100):
        step = (big_e - e * math.sin(big_e) - m) / (1 - e * math.cos(big_e))
        big_e -= step
        if abs(step) < 1e-14:
            break
    return big_e


def true_from_eccentric(big_e: float, e: float) -> float:
    return 2 * math.atan2(math.sqrt(1 + e) * math.sin(big_e / 2), math.sqrt(1 - e) * math.cos(big_e / 2))


def eccentric_from_true(nu: float, e: float) -> float:
    return 2 * math.atan2(math.sqrt(1 - e) * math.sin(nu / 2), math.sqrt(1 + e) * math.cos(nu / 2))


def _rotation(raan: float, inc: float, argp: float) -> np.ndarray:
    """Perifocal -> inertial rotation matrix (3-1-3: RAAN, inclination, argument of periapsis)."""
    cO, sO, ci, si, cw, sw = (math.cos(raan), math.sin(raan), math.cos(inc), math.sin(inc), math.cos(argp),
                              math.sin(argp))
    return np.array([[cO * cw - sO * sw * ci, -cO * sw - sO * cw * ci, sO * si],
                     [sO * cw + cO * sw * ci, -sO * sw + cO * cw * ci, -cO * si],
                     [sw * si, cw * si, ci]])


def elements_to_state(mu: float, a: float, e: float, inc: float, raan: float, argp: float,
                      nu: float) -> tuple[np.ndarray, np.ndarray]:
    """Position (m) and velocity (m/s) from classical elements (a < 0 for hyperbolas; angles in radians)."""
    p = a * (1 - e * e)
    if p <= 0:
        raise AstronauticsError("semi-latus rectum not positive: check a and e (a < 0 for hyperbolic orbits)")
    r_pf = p / (1 + e * math.cos(nu)) * np.array([math.cos(nu), math.sin(nu), 0.0])
    v_pf = math.sqrt(mu / p) * np.array([-math.sin(nu), e + math.cos(nu), 0.0])
    rot = _rotation(raan, inc, argp)
    return rot @ r_pf, rot @ v_pf


def state_to_elements(mu: float, r: np.ndarray, v: np.ndarray) -> dict:
    """Classical elements (SI, radians) of a state vector; special cases (circular, equatorial) handled."""
    r, v = np.asarray(r, float), np.asarray(v, float)
    rn, vn = float(np.linalg.norm(r)), float(np.linalg.norm(v))
    if rn <= 0:
        raise AstronauticsError("position vector is zero")
    h = np.cross(r, v)
    hn = float(np.linalg.norm(h))
    if hn < 1e-9:
        raise AstronauticsError("rectilinear motion (position and velocity parallel): no orbital plane")
    n = np.cross([0.0, 0.0, 1.0], h)
    nn = float(np.linalg.norm(n))
    e_vec = ((vn * vn - mu / rn) * r - float(np.dot(r, v)) * v) / mu
    e = float(np.linalg.norm(e_vec))
    energy = vn * vn / 2 - mu / rn
    a = -mu / (2 * energy) if abs(energy) > 1e-12 else math.inf
    inc = math.acos(max(-1.0, min(1.0, h[2] / hn)))
    raan = math.atan2(n[1], n[0]) % TWO_PI if nn > 1e-9 else 0.0
    if e > 1e-10:
        if nn > 1e-9:
            argp = math.acos(max(-1.0, min(1.0, float(np.dot(n, e_vec)) / (nn * e))))
            if e_vec[2] < 0:
                argp = TWO_PI - argp
        else:                       # equatorial: longitude of periapsis
            argp = math.atan2(e_vec[1], e_vec[0]) % TWO_PI
            if h[2] < 0:
                argp = TWO_PI - argp
        nu = math.acos(max(-1.0, min(1.0, float(np.dot(e_vec, r)) / (e * rn))))
        if float(np.dot(r, v)) < 0:
            nu = TWO_PI - nu
    else:                           # circular: argument of latitude (or true longitude) measured from the node
        argp = 0.0
        ref = n / nn if nn > 1e-9 else np.array([1.0, 0.0, 0.0])
        nu = math.acos(max(-1.0, min(1.0, float(np.dot(ref, r)) / rn)))
        if (r[2] < 0) if nn > 1e-9 else (r[1] < 0):
            nu = TWO_PI - nu
    return {"a": a, "e": e, "i": inc, "raan": raan, "argp": argp, "nu": nu, "h": hn, "energy": energy,
            "p": hn * hn / mu}


def propagate_universal(mu: float, r0: np.ndarray, v0: np.ndarray, dt: float) -> tuple[np.ndarray, np.ndarray]:
    """Two-body state after dt seconds (universal variable, any conic)."""
    r0, v0 = np.asarray(r0, float), np.asarray(v0, float)
    r0n, v0n = float(np.linalg.norm(r0)), float(np.linalg.norm(v0))
    vr0 = float(np.dot(r0, v0)) / r0n
    alpha = 2 / r0n - v0n * v0n / mu
    sqmu = math.sqrt(mu)
    x = sqmu * abs(alpha) * dt if abs(alpha) > 1e-12 else 0.0
    if x == 0.0:
        x = sqmu * dt / r0n
    for _ in range(200):
        z = alpha * x * x
        c, s = stumpff(z)
        f = (r0n * vr0 / sqmu * x * x * c + (1 - alpha * r0n) * x ** 3 * s + r0n * x - sqmu * dt)
        fp = (r0n * vr0 / sqmu * x * (1 - alpha * x * x * s) + (1 - alpha * r0n) * x * x * c + r0n)
        step = f / fp
        x -= step
        if abs(step) < 1e-10 * max(1.0, abs(x)):
            break
    else:
        raise AstronauticsError("the universal Kepler equation did not converge")
    z = alpha * x * x
    c, s = stumpff(z)
    f = 1 - x * x / r0n * c
    g = dt - x ** 3 / sqmu * s
    r = f * r0 + g * v0
    rn = float(np.linalg.norm(r))
    fdot = sqmu / (rn * r0n) * (alpha * x ** 3 * s - x)
    gdot = 1 - x * x / rn * c
    return r, fdot * r0 + gdot * v0


def lambert_solve(mu: float, r1: np.ndarray, r2: np.ndarray, tof: float,
                  prograde: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """Velocities at r1 and r2 of the zero-revolution conic joining them in tof seconds (universal variables)."""
    r1, r2 = np.asarray(r1, float), np.asarray(r2, float)
    r1n, r2n = float(np.linalg.norm(r1)), float(np.linalg.norm(r2))
    cross = np.cross(r1, r2)
    cos_dnu = max(-1.0, min(1.0, float(np.dot(r1, r2)) / (r1n * r2n)))
    dnu = math.acos(cos_dnu)
    if (cross[2] < 0) == prograde:
        dnu = TWO_PI - dnu
    if abs(math.sin(dnu)) < 1e-10:
        raise AstronauticsError("the two positions are 0 or 180 degrees apart: the transfer plane is undefined "
                                "(move one date slightly)")
    big_a = math.sin(dnu) * math.sqrt(r1n * r2n / (1 - math.cos(dnu)))
    sqmu = math.sqrt(mu)

    def y_of(z: float) -> float:
        c, s = stumpff(z)
        return r1n + r2n + big_a * (z * s - 1) / math.sqrt(c)

    def tof_of(z: float) -> float:
        c, s = stumpff(z)
        y = y_of(z)
        return ((y / c) ** 1.5 * s + big_a * math.sqrt(y)) / sqmu

    # bracket: z from the lowest value with y > 0 up to the 1-revolution limit (4 pi^2)
    low = -4 * math.pi ** 2
    while y_of(low) < 0 or not math.isfinite(tof_of(low)):
        low = low / 2 + 1e-3 if low < -1e-3 else low + 0.1
        if low > 4 * math.pi ** 2:
            raise AstronauticsError("Lambert: no solution bracket")
    high = 4 * math.pi ** 2 - 1e-6
    if not tof_of(low) <= tof <= tof_of(high):
        while low > -1e4 and tof_of(low) > tof:
            candidate = low * 2 - 1
            if y_of(candidate) < 0:
                break
            low = candidate
        if not tof_of(low) <= tof <= tof_of(high):
            raise AstronauticsError("Lambert: no zero-revolution transfer with this time of flight")
    for _ in range(200):                     # bisection (time of flight increases with z)
        mid = (low + high) / 2
        if y_of(mid) < 0 or tof_of(mid) < tof:
            low = mid
        else:
            high = mid
        if high - low < 1e-12:
            break
    z = (low + high) / 2
    y = y_of(z)
    f = 1 - y / r1n
    g = big_a * math.sqrt(y / mu)
    gdot = 1 - y / r2n
    v1 = (r2 - f * r1) / g
    v2 = (gdot * r2 - r1) / g
    return v1, v2


def gmst(jd_ut1: float) -> float:
    """Greenwich mean sidereal time (rad), IAU 1982 expression (Vallado eq. 3-45)."""
    t = (jd_ut1 - 2451545.0) / 36525.0
    seconds = (67310.54841 + (876600 * 3600 + 8640184.812866) * t + 0.093104 * t * t - 6.2e-6 * t ** 3)
    return math.radians((seconds % 86400) / 240.0) % TWO_PI


def eci_to_geodetic(r: np.ndarray, jd: float) -> tuple[float, float, float]:
    """Latitude (deg, WGS 84 geodetic), longitude (deg, -180..180), height (m) of an Earth-centred inertial position
    (the frame is taken as true-of-date: precession / nutation ignored, ~arcminutes)."""
    theta = gmst(jd)
    x = r[0] * math.cos(theta) + r[1] * math.sin(theta)
    y = -r[0] * math.sin(theta) + r[1] * math.cos(theta)
    z = r[2]
    a_e = BODIES["earth"].radius
    e2 = WGS84_F * (2 - WGS84_F)
    lon = math.atan2(y, x)
    p = math.hypot(x, y)
    lat = math.atan2(z, p * (1 - e2))
    height = 0.0
    for _ in range(10):
        n = a_e / math.sqrt(1 - e2 * math.sin(lat) ** 2)
        height = p / max(math.cos(lat), 1e-12) - n
        lat = math.atan2(z, p * (1 - e2 * n / (n + height)))
    return math.degrees(lat), (math.degrees(lon) + 180) % 360 - 180, height


# Vallado table 8-4: base altitude (km), nominal density (kg/m³), scale height (km)
_ATMOSPHERE = (
    (0, 1.225, 7.249), (25, 3.899e-2, 6.349), (30, 1.774e-2, 6.682), (40, 3.972e-3, 7.554), (50, 1.057e-3, 8.382),
    (60, 3.206e-4, 7.714), (70, 8.770e-5, 6.549), (80, 1.905e-5, 5.799), (90, 3.396e-6, 5.382),
    (100, 5.297e-7, 5.877), (110, 9.661e-8, 7.263), (120, 2.438e-8, 9.473), (130, 8.484e-9, 12.636),
    (140, 3.845e-9, 16.149), (150, 2.070e-9, 22.523), (180, 5.464e-10, 29.740), (200, 2.789e-10, 37.105),
    (250, 7.248e-11, 45.546), (300, 2.418e-11, 53.628), (350, 9.518e-12, 53.298), (400, 3.725e-12, 58.515),
    (450, 1.585e-12, 60.828), (500, 6.967e-13, 63.822), (600, 1.454e-13, 71.835), (700, 3.614e-14, 88.667),
    (800, 1.170e-14, 124.64), (900, 5.245e-15, 181.05), (1000, 3.019e-15, 268.00),
)


def density(altitude: float) -> float:
    """Atmospheric density (kg/m³) of the Earth at an altitude (m), exponential model (Vallado table 8-4)."""
    h = altitude / 1e3
    if h < 0:
        return _ATMOSPHERE[0][1]
    base = _ATMOSPHERE[0]
    for row in _ATMOSPHERE:
        if h >= row[0]:
            base = row
    return base[1] * math.exp(-(h - base[0]) / base[2])
