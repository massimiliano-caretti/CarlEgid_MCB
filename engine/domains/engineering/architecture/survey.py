"""
Topographic survey (the geometra's field work), on plane coordinates E (east), N (north), H (height):

  traverse      closed or linked traverse (poligonale chiusa / vincolata): azimuths from the angles measured
                clockwise from the back station to the forward station, angular misclosure spread equally,
                coordinates, linear misclosure spread in proportion to the lengths (Bowditch), precision 1 : N
  levelling     differential levelling line (back / fore sights): heights, misclosure on a known end or a loop,
                spread in proportion to the distances
  polar         polar survey from a station (rilievo celerimetrico): Hz, zenith angle, slope distance, instrument
                and target heights -> E, N, H, with the curvature and refraction correction
  setting_out   picchettamento / tracciamento: azimuth, angle from the backsight and distance to each point
  transform     coordinate systems of Italy: WGS84 / ETRF2000 geographic, UTM 32-34 N, Gauss-Boaga (Roma40, west
                / east zones), Roma40 geographic; pyproj (with the IGM grids when the user has them) when installed,
                else transverse Mercator on the right ellipsoid + the EPSG 7-parameter Helmert shift (metre level)

Angles in gon (400) unless `unit` = "deg"; azimuths from north, clockwise.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from engine.core.checks import unverified_check
from engine.domains.engineering.architecture import ArchitectureError
from engine.domains.engineering.mechanics.units import q

ELLIPSOIDS = {"WGS84": (6378137.0, 1 / 298.257223563), "GRS80": (6378137.0, 1 / 298.257222101),
              "INTL1924": (6378388.0, 1 / 297.0)}
# Roma40 (Monte Mario) -> WGS84, position-vector convention: tx ty tz (m), rx ry rz (arc-seconds), ds (ppm)
ROMA40_TO_WGS84 = (-104.1, -49.1, -9.9, 0.971, -2.917, 0.714, -11.68)
EARTH_RADIUS = 6_371_000.0
SYSTEMS = {
    "WGS84": {"kind": "geographic", "datum": "WGS84", "epsg": 4326},
    "ETRF2000": {"kind": "geographic", "datum": "WGS84", "epsg": 6706},
    "ROMA40": {"kind": "geographic", "datum": "ROMA40", "epsg": 4265},
    "UTM32N": {"kind": "tm", "datum": "WGS84", "lon0": 9.0, "fe": 500000.0, "epsg": 6707},
    "UTM33N": {"kind": "tm", "datum": "WGS84", "lon0": 15.0, "fe": 500000.0, "epsg": 6708},
    "UTM34N": {"kind": "tm", "datum": "WGS84", "lon0": 21.0, "fe": 500000.0, "epsg": 6709},
    "GB_W": {"kind": "tm", "datum": "ROMA40", "lon0": 9.0, "fe": 1500000.0, "epsg": 3003},
    "GB_E": {"kind": "tm", "datum": "ROMA40", "lon0": 15.0, "fe": 2520000.0, "epsg": 3004},
}


def _full_circle(unit: str) -> float:
    if unit not in ("gon", "deg"):
        raise ArchitectureError("unit: gon or deg")
    return 400.0 if unit == "gon" else 360.0


def _to_rad(angle: float, unit: str) -> float:
    return float(angle) * 2 * math.pi / _full_circle(unit)


def _norm(angle: float, unit: str) -> float:
    full = _full_circle(unit)
    return float(angle) % full


def _signed(angle: float, unit: str) -> float:
    full = _full_circle(unit)
    value = float(angle) % full
    return value - full if value > full / 2 else value


def azimuth(e1: float, n1: float, e2: float, n2: float, unit: str = "gon") -> float:
    return _norm(math.atan2(e2 - e1, n2 - n1) * _full_circle(unit) / (2 * math.pi), unit)


def _xy(point: Any) -> tuple[float, float]:
    if isinstance(point, dict):
        return q(point.get("E", point.get("x")), "length", "E"), q(point.get("N", point.get("y")), "length", "N")
    return q(point[0], "length", "E"), q(point[1], "length", "N")


def traverse(start: Any, start_azimuth: float, angles: Sequence[float], distances: Sequence[Any],
             closed: bool = True, end: Any = None, end_azimuth: float | None = None, unit: str = "gon",
             names: Sequence[str] | None = None) -> dict:
    """
    closed: vertices 1..n, start = vertex 1, start_azimuth = azimuth of leg 1 -> 2, angles at vertices 1..n,
    distances of legs 1-2, 2-3, ..., n-1. Linked: start = A with start_azimuth = azimuth A -> back reference,
    angles at A, P1..Pk, B, distances of the legs A-P1 ... Pk-B, end = B and end_azimuth = azimuth B -> forward
    reference.
    """
    full = _full_circle(unit)
    half = full / 2
    beta = [float(a) for a in angles]
    dist = [q(d, "length", "distance") for d in distances]
    e0, n0 = _xy(start)
    if closed:
        n = len(beta)
        if n < 3 or len(dist) != n:
            raise ArchitectureError("closed traverse: n >= 3 angles (one per vertex) and n distances")
        az = [_norm(start_azimuth, unit)]
        for k in range(1, n):
            az.append(_norm(az[-1] + half + beta[k], unit))
        misclosure = _signed(az[-1] + half + beta[0] - az[0], unit)
        correction = -misclosure / n
        corrected = [b + correction for b in beta]
        az = [_norm(start_azimuth, unit)]
        for k in range(1, n):
            az.append(_norm(az[-1] + half + corrected[k], unit))
        legs = list(zip(az, dist))
        target = (e0, n0)
    else:
        if end is None or end_azimuth is None:
            raise ArchitectureError("linked traverse: give end (known point) and end_azimuth")
        m = len(beta)
        if m < 2 or len(dist) != m - 1:
            raise ArchitectureError("linked traverse: angles at A, intermediate points and B; one leg fewer")
        def azimuths(values):
            out = [_norm(start_azimuth + values[0], unit)]
            for k in range(1, m - 1):
                out.append(_norm(out[-1] + half + values[k], unit))
            return out, _norm(out[-1] + half + values[-1], unit)
        az, final = azimuths(beta)
        misclosure = _signed(final - float(end_azimuth), unit)
        correction = -misclosure / m
        corrected = [b + correction for b in beta]
        az, _final = azimuths(corrected)
        legs = list(zip(az, dist))
        target = _xy(end)
    deltas = [(d * math.sin(_to_rad(a, unit)), d * math.cos(_to_rad(a, unit))) for a, d in legs]
    end_e = e0 + sum(dx for dx, _ in deltas)
    end_n = n0 + sum(dy for _, dy in deltas)
    fe, fn = end_e - target[0], end_n - target[1]
    f = math.hypot(fe, fn)
    perimeter = sum(dist)
    points, e, n_ = [], e0, n0
    labels = list(names or [])
    points.append({"name": labels[0] if labels else "1", "E": e0, "N": n0})
    for i, ((dx, dy), (a, d)) in enumerate(zip(deltas, legs)):
        e += dx - fe * d / perimeter
        n_ += dy - fn * d / perimeter
        name = labels[i + 1] if len(labels) > i + 1 else str(i + 2)
        points.append({"name": name, "E": e, "N": n_, "azimuth": a, "distance_m": d})
    closing_error = math.hypot(points[-1]["E"] - target[0], points[-1]["N"] - target[1])
    if closed:
        points = points[:-1]
    cc = misclosure * (10000 if unit == "gon" else 3600)
    return {"angular_misclosure": misclosure, "angular_misclosure_" + ("cc" if unit == "gon" else "arcsec"): cc,
            "correction_per_angle": correction, "linear_misclosure_m": f, "fE_m": fe, "fN_m": fn,
            "length_m": perimeter, "precision": f"1 : {perimeter / f:.0f}" if f > 0 else "exact",
            "points": points,
            "check": {"method": "the adjusted traverse closes on the known point", "residual_m": closing_error,
                      "agrees": closing_error < 1e-6},
            "method": "angles corrected equally, coordinates by Bowditch (compass rule)",
            "note": "compare the misclosures with the tolerances of the job (e.g. the Agenzia delle Entrate rules "
                    "for PREGEO surveys)"}


def levelling(start_height: Any, readings: Sequence[dict], end_height: Any = None, loop: bool = False,
              names: Sequence[str] | None = None) -> dict:
    """readings [{backsight, foresight, distance?}] in order; heights of the turning points / benchmarks."""
    h0 = q(start_height, "length", "start height")
    rows, h, total_d = [], h0, 0.0
    for r in readings:
        bs, fs = q(r["backsight"], "length", "backsight"), q(r["foresight"], "length", "foresight")
        d = q(r["distance"], "length", "distance") if r.get("distance") is not None else 1.0
        total_d += d
        h += bs - fs
        rows.append({"rise_m": bs - fs, "distance_m": d, "raw_height_m": h})
    if not rows:
        raise ArchitectureError("no readings")
    known = h0 if loop else (q(end_height, "length", "end height") if end_height is not None else None)
    misclosure = h - known if known is not None else 0.0
    run = 0.0
    labels = list(names or [])
    for i, row in enumerate(rows):
        run += row["distance_m"]
        row["height_m"] = row["raw_height_m"] - misclosure * run / total_d
        row["name"] = labels[i] if len(labels) > i else f"P{i + 1}"
    out = {"start_height_m": h0, "points": rows, "misclosure_mm": misclosure * 1e3,
           # the raw heights are the running sum of the rises: comparing the two sums proves nothing (the
           # misclosure against a known height is the real control)
           "check": unverified_check("the misclosure is the control when the end height is known")}
    if known is not None:
        km = total_d / 1000
        out["tolerance_hint_mm"] = {"technical_levelling_20mm_sqrt_km": 20 * math.sqrt(max(km, 1e-9)),
                                    "precise_levelling_2mm_sqrt_km": 2 * math.sqrt(max(km, 1e-9))}
    return out


def polar(station: dict, observations: Sequence[dict], orientation: float | None = None,
          backsight: dict | None = None, backsight_hz: float | None = None, instrument_height: Any = "0 m",
          unit: str = "gon", refraction_k: float = 0.13) -> dict:
    """observations [{name, hz, v (zenith), slope_distance, target_height}] -> E, N, H of each point."""
    e0, n0 = _xy(station)
    h0 = q(station.get("H", 0), "length", "station height")
    hi = q(instrument_height, "length", "instrument height")
    if orientation is None:
        if backsight is None or backsight_hz is None:
            raise ArchitectureError("give the orientation (azimuth of Hz = 0) or a backsight point with its Hz")
        eb, nb = _xy(backsight)
        orientation = _norm(azimuth(e0, n0, eb, nb, unit) - float(backsight_hz), unit)
    rows = []
    for o in observations:
        v = _to_rad(o.get("v", 100 if unit == "gon" else 90), unit)
        s = q(o["slope_distance"], "length", "slope distance")
        ht = q(o.get("target_height", 0), "length", "target height")
        d = s * math.sin(v)
        az = _norm(float(orientation) + float(o["hz"]), unit)
        dh = s * math.cos(v) + hi - ht + (1 - refraction_k) * d * d / (2 * EARTH_RADIUS)
        rows.append({"name": str(o.get("name") or f"P{len(rows) + 1}"), "azimuth": az, "horizontal_distance_m": d,
                     "E": e0 + d * math.sin(_to_rad(az, unit)), "N": n0 + d * math.cos(_to_rad(az, unit)),
                     "H": h0 + dh})
    return {"orientation": float(orientation), "points": rows,
            "norm": "polar survey; curvature and refraction (1 - k)·d²/2R with k = " + f"{refraction_k:g}"}


def setting_out(station: dict, points: Sequence[dict], backsight: dict | None = None, unit: str = "gon") -> dict:
    e0, n0 = _xy(station)
    ref = azimuth(e0, n0, *_xy(backsight), unit) if backsight else None
    rows = []
    for p in points:
        e, n = _xy(p)
        az = azimuth(e0, n0, e, n, unit)
        row = {"name": str(p.get("name") or f"P{len(rows) + 1}"), "azimuth": az, "distance_m": math.hypot(e - e0,
                                                                                                         n - n0)}
        if ref is not None:
            row["angle_from_backsight"] = _norm(az - ref, unit)
        rows.append(row)
    return {"backsight_azimuth": ref, "points": rows,
            "note": "angles clockwise from the backsight (set Hz = 0 on it), horizontal distances"}


# --------------------------------------------------------------------------- #
# Coordinate systems
# --------------------------------------------------------------------------- #

def _series(a: float, f: float) -> dict:
    n = f / (2 - f)
    return {"A": a / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64), "n": n,
            "alpha": (n / 2 - 2 * n ** 2 / 3 + 5 * n ** 3 / 16, 13 * n ** 2 / 48 - 3 * n ** 3 / 5, 61 * n ** 3 / 240),
            "beta": (n / 2 - 2 * n ** 2 / 3 + 37 * n ** 3 / 96, n ** 2 / 48 + n ** 3 / 15, 17 * n ** 3 / 480),
            "delta": (2 * n - 2 * n ** 2 / 3 - 2 * n ** 3, 7 * n ** 2 / 3 - 8 * n ** 3 / 5, 56 * n ** 3 / 15)}


def tm_forward(lat: float, lon: float, lon0: float, ellipsoid: str = "WGS84", k0: float = 0.9996,
               fe: float = 500000.0, fn: float = 0.0) -> tuple[float, float]:
    """Transverse Mercator (Krüger series, Karney 2011 eq. 35) on any ellipsoid: (E, N)."""
    a, f = ELLIPSOIDS[ellipsoid]
    s = _series(a, f)
    n = s["n"]
    phi, lam = math.radians(lat), math.radians(lon - lon0)
    e2n = 2 * math.sqrt(n) / (1 + n)
    t = math.sinh(math.atanh(math.sin(phi)) - e2n * math.atanh(e2n * math.sin(phi)))
    xi1 = math.atan2(t, math.cos(lam))
    eta1 = math.atanh(math.sin(lam) / math.sqrt(1 + t * t))
    xi = xi1 + sum(al * math.sin(2 * (j + 1) * xi1) * math.cosh(2 * (j + 1) * eta1) for j, al in enumerate(s["alpha"]))
    eta = eta1 + sum(al * math.cos(2 * (j + 1) * xi1) * math.sinh(2 * (j + 1) * eta1)
                     for j, al in enumerate(s["alpha"]))
    return fe + k0 * s["A"] * eta, fn + k0 * s["A"] * xi


def tm_inverse(e: float, nn: float, lon0: float, ellipsoid: str = "WGS84", k0: float = 0.9996, fe: float = 500000.0,
               fn: float = 0.0) -> tuple[float, float]:
    a, f = ELLIPSOIDS[ellipsoid]
    s = _series(a, f)
    xi = (nn - fn) / (k0 * s["A"])
    eta = (e - fe) / (k0 * s["A"])
    xi1 = xi - sum(b * math.sin(2 * (j + 1) * xi) * math.cosh(2 * (j + 1) * eta) for j, b in enumerate(s["beta"]))
    eta1 = eta - sum(b * math.cos(2 * (j + 1) * xi) * math.sinh(2 * (j + 1) * eta) for j, b in enumerate(s["beta"]))
    chi = math.asin(math.sin(xi1) / math.cosh(eta1))
    phi = chi + sum(d * math.sin(2 * (j + 1) * chi) for j, d in enumerate(s["delta"]))
    lam = math.atan2(math.sinh(eta1), math.cos(xi1))
    return math.degrees(phi), lon0 + math.degrees(lam)


def _to_ecef(lat: float, lon: float, h: float, ellipsoid: str) -> tuple[float, float, float]:
    a, f = ELLIPSOIDS[ellipsoid]
    e2 = f * (2 - f)
    phi, lam = math.radians(lat), math.radians(lon)
    nu = a / math.sqrt(1 - e2 * math.sin(phi) ** 2)
    return ((nu + h) * math.cos(phi) * math.cos(lam), (nu + h) * math.cos(phi) * math.sin(lam),
            (nu * (1 - e2) + h) * math.sin(phi))


def from_ecef(x: float, y: float, z: float, ellipsoid: str = "WGS84") -> tuple[float, float, float]:
    a, f = ELLIPSOIDS[ellipsoid]
    e2 = f * (2 - f)
    lon = math.atan2(y, x)
    p = math.hypot(x, y)
    phi = math.atan2(z, p * (1 - e2))
    h = 0.0
    for _ in range(10):
        nu = a / math.sqrt(1 - e2 * math.sin(phi) ** 2)
        h = p / math.cos(phi) - nu
        phi = math.atan2(z, p * (1 - e2 * nu / (nu + h)))
    return math.degrees(phi), math.degrees(lon), h


def _helmert(x: float, y: float, z: float, inverse: bool = False) -> tuple[float, float, float]:
    tx, ty, tz, rx, ry, rz, ds = ROMA40_TO_WGS84
    sec = math.pi / (180 * 3600)
    rx, ry, rz, s = rx * sec, ry * sec, rz * sec, ds * 1e-6
    if not inverse:
        return (tx + (1 + s) * (x - rz * y + ry * z), ty + (1 + s) * (rz * x + y - rx * z),
                tz + (1 + s) * (-ry * x + rx * y + z))
    # inverse of the small-angle transform: solve (1+s)·R·X = X' - T
    bx, by, bz = (x - tx) / (1 + s), (y - ty) / (1 + s), (z - tz) / (1 + s)
    matrix = ((1, -rz, ry), (rz, 1, -rx), (-ry, rx, 1))
    det = (matrix[0][0] * (matrix[1][1] * matrix[2][2] - matrix[1][2] * matrix[2][1])
           - matrix[0][1] * (matrix[1][0] * matrix[2][2] - matrix[1][2] * matrix[2][0])
           + matrix[0][2] * (matrix[1][0] * matrix[2][1] - matrix[1][1] * matrix[2][0]))
    def solve(col: int) -> float:
        rows = [list(r) for r in matrix]
        for i, v in enumerate((bx, by, bz)):
            rows[i][col] = v
        return (rows[0][0] * (rows[1][1] * rows[2][2] - rows[1][2] * rows[2][1])
                - rows[0][1] * (rows[1][0] * rows[2][2] - rows[1][2] * rows[2][0])
                + rows[0][2] * (rows[1][0] * rows[2][1] - rows[1][1] * rows[2][0])) / det
    return solve(0), solve(1), solve(2)


def _datum_shift(lat: float, lon: float, h: float, source: str, target: str) -> tuple[float, float, float]:
    if source == target:
        return lat, lon, h
    if source == "ROMA40":
        x, y, z = _helmert(*_to_ecef(lat, lon, h, "INTL1924"))
        return from_ecef(x, y, z, "WGS84")
    x, y, z = _helmert(*_to_ecef(lat, lon, h, "WGS84"), inverse=True)
    return from_ecef(x, y, z, "INTL1924")


def _builtin(points: list[tuple[float, float, float]], source: str, target: str) -> list[tuple[float, float, float]]:
    src, dst = SYSTEMS[source], SYSTEMS[target]
    ell = {"WGS84": "WGS84", "ROMA40": "INTL1924"}
    out = []
    for a, b, h in points:
        if src["kind"] == "tm":
            lat, lon = tm_inverse(a, b, src["lon0"], ell[src["datum"]], fe=src["fe"])
        else:
            lat, lon = a, b
        lat, lon, h2 = _datum_shift(lat, lon, h, src["datum"], dst["datum"])
        if dst["datum"] == src["datum"]:
            h2 = h
        if dst["kind"] == "tm":
            e, n = tm_forward(lat, lon, dst["lon0"], ell[dst["datum"]], fe=dst["fe"])
            out.append((e, n, h2))
        else:
            out.append((lat, lon, h2))
    return out


def transform(points: Sequence[Sequence[float]], source: str, target: str, use_pyproj: bool = True) -> dict:
    """points [[lat, lon] | [E, N] (, h)] from one system to another (keys of SYSTEMS)."""
    src, dst = str(source).upper(), str(target).upper()
    for name in (src, dst):
        if name not in SYSTEMS:
            raise ArchitectureError(f"system {name!r}: one of {', '.join(SYSTEMS)} (Cassini-Soldner cadastral local "
                                    "systems are not supported: use the Agenzia delle Entrate / IGM tools)")
    pts = [(float(p[0]), float(p[1]), float(p[2]) if len(p) > 2 else 0.0) for p in points]
    engine = "built-in"
    result = None
    if use_pyproj:
        try:
            from pyproj import Transformer
        except ImportError:
            Transformer = None
        if Transformer is not None:
            transformer = Transformer.from_crs(SYSTEMS[src]["epsg"], SYSTEMS[dst]["epsg"], always_xy=True)
            result = []
            for a, b, h in pts:
                x, y = (b, a) if SYSTEMS[src]["kind"] == "geographic" else (a, b)
                u, v = transformer.transform(x, y)
                result.append((v, u, h) if SYSTEMS[dst]["kind"] == "geographic" else (u, v, h))
            engine = "pyproj (PROJ)"
    if result is None:
        result = _builtin(pts, src, dst)
    back = _builtin(result[:1], dst, src)[0] if engine == "built-in" else None
    out: dict[str, Any] = {"source": src, "target": dst, "engine": engine,
                           "points": [{"in": list(p), "out": list(r)} for p, r in zip(pts, result)]}
    shift = SYSTEMS[src]["datum"] != SYSTEMS[dst]["datum"]
    if back is not None:
        out["check"] = {"method": "round trip of the first point", "agrees":
                        max(abs(back[0] - pts[0][0]), abs(back[1] - pts[0][1])) <
                        (1e-7 if SYSTEMS[src]["kind"] == "geographic" else 1e-3)}
    if shift and engine == "built-in":
        out["warning"] = ("Roma40 <-> WGS84 / ETRF2000 by the EPSG 7-parameter Helmert shift: accuracy at the METRE "
                          "level. For cadastral or design work use the IGM grids (ConVErgo / pyproj with the .gsb "
                          "grids)")
    out["note"] = ("ETRF2000 and WGS84 are taken as the same datum (they differ by less than a metre in Italy); "
                   "heights are ellipsoidal, not orthometric")
    return out
