"""
Coordinates on the WGS84 ellipsoid, in pure Python (no pyproj needed):

  - DMS: parsing of the usual written forms (44°30'15.2"N, 44 30 15.2 N, -44.504, 44d30m, "N 44° 30.253'") and
    formatting as DMS / degrees and decimal minutes;
  - UTM: forward and inverse Transverse Mercator by the Krüger series to the third order of n (Karney 2011, eq. 35-36:
    better than 1 mm inside a zone), zones with the Norway / Svalbard exceptions, latitude bands C..X;
  - MGRS: the 100 km square letters of the WGS84 scheme (AA / AL letter offsets for the zone sets), 1 m .. 10 km
    precision, back to UTM and latitude / longitude (the 2,000 km northing cycle resolved by the latitude band);
  - geodesics: Vincenty's inverse and direct formulas on the ellipsoid (distance to ~0.1 mm, initial / final
    azimuths); nearly antipodal points, where the inverse does not converge, are solved with the direct formula
    (Newton's method on the azimuth and the distance; the great circle on the mean sphere, said so, only if that fails);
  - areas: polygon area with geodesic edges on the authalic sphere (latitudes mapped to authalic latitudes, then the
    exact spherical excess of each edge), holes subtracted;
  - time zone of a point: timezonefinder (offline) when installed in the engine's environment.
"""

from __future__ import annotations

import math
import re

from engine.domains.humanities.geography import GeographyError

A = 6_378_137.0                       # WGS84 semi-major axis (m)
F = 1 / 298.257223563                 # WGS84 flattening
B = A * (1 - F)
K0 = 0.9996                           # UTM scale factor on the central meridian
AUTHALIC_RADIUS_M = 6_371_007.181     # radius of the sphere with the ellipsoid's area
MEAN_RADIUS_M = 6_371_008.8           # IUGG mean radius (engine/formats/geodata/measure.py uses the same)
BANDS = "CDEFGHJKLMNPQRSTUVWX"        # 8° latitude bands from 80°S (X is 12° tall)
MGRS_COLUMNS = ("ABCDEFGH", "JKLMNPQR", "STUVWXYZ")
MGRS_ROWS = "ABCDEFGHJKLMNPQRSTUV"

_N = F / (2 - F)
_RECT = A / (1 + _N) * (1 + _N ** 2 / 4 + _N ** 4 / 64)      # rectifying radius
_ALPHA = (_N / 2 - 2 * _N ** 2 / 3 + 5 * _N ** 3 / 16, 13 * _N ** 2 / 48 - 3 * _N ** 3 / 5, 61 * _N ** 3 / 240)
_BETA = (_N / 2 - 2 * _N ** 2 / 3 + 37 * _N ** 3 / 96, _N ** 2 / 48 + _N ** 3 / 15, 17 * _N ** 3 / 480)
_DELTA = (2 * _N - 2 * _N ** 2 / 3 - 2 * _N ** 3, 7 * _N ** 2 / 3 - 8 * _N ** 3 / 5, 56 * _N ** 3 / 15)


def _check_lat_lon(lat: float, lon: float) -> tuple[float, float]:
    lat, lon = float(lat), float(lon)
    if not -90 <= lat <= 90:
        raise GeographyError(f"latitude {lat} out of range (-90..90)")
    lon = (lon + 180) % 360 - 180 if not -180 <= lon <= 180 else lon
    return lat, lon


# --------------------------------------------------------------------------- #
# Degrees, minutes, seconds
# --------------------------------------------------------------------------- #

_DMS = re.compile(r"""^\s*([NSEWnsew])?\s*([-+]?\d+(?:[.,]\d+)?)\s*(?:°|º|d|deg|\s)?\s*
                      (?:(\d+(?:[.,]\d+)?)\s*(?:'|′|’|m|min|\s)?\s*)?
                      (?:(\d+(?:[.,]\d+)?)\s*(?:"|″|”|''|s|sec)?\s*)?([NSEWnsewOo])?\s*$""", re.X)


def parse_angle(text) -> float:
    """Decimal degrees from a number or a DMS / DM text; S and W (and O = ovest) give negative values."""
    if isinstance(text, (int, float)):
        return float(text)
    match = _DMS.match(str(text).strip())
    if not match:
        raise GeographyError(f"not an angle: {text!r} (examples: 44°30'15\"N, 44 30.25 N, -10.5)")
    prefix, degrees, minutes, seconds, suffix = match.groups()
    value = abs(float(degrees.replace(",", ".")))
    if minutes:
        value += float(minutes.replace(",", ".")) / 60
    if seconds:
        value += float(seconds.replace(",", ".")) / 3600
    if (minutes and float(minutes.replace(",", ".")) >= 60) or (seconds and float(seconds.replace(",", ".")) >= 60):
        raise GeographyError(f"minutes and seconds must be below 60: {text!r}")
    hemisphere = (suffix or prefix or "").upper()
    limit = 90 if hemisphere in ("N", "S") else 180 if hemisphere in ("E", "W", "O") else None
    if limit is not None and value > limit:
        raise GeographyError(f"{text!r} is out of range: a {'latitude' if limit == 90 else 'longitude'} is at most "
                             f"{limit}°")
    negative = degrees.startswith("-") or hemisphere in ("S", "W", "O")
    return -value if negative else value


def format_dms(value: float, axis: str = "lat", decimals: int = 2) -> str:
    """44.50422 -> 44°30'15.19"N (axis lat / lon picks N-S or E-W)."""
    hemisphere = ("N" if value >= 0 else "S") if axis == "lat" else ("E" if value >= 0 else "W")
    total = round(abs(value) * 3600, decimals)
    degrees, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{int(degrees)}°{int(minutes):02d}'{seconds:0{3 + decimals if decimals else 2}.{decimals}f}\"{hemisphere}"


def format_dm(value: float, axis: str = "lat", decimals: int = 3) -> str:
    """Degrees and decimal minutes (GPS / nautical style): 44°30.253'N."""
    hemisphere = ("N" if value >= 0 else "S") if axis == "lat" else ("E" if value >= 0 else "W")
    minutes_total = round(abs(value) * 60, decimals)
    degrees, minutes = divmod(minutes_total, 60)
    return f"{int(degrees)}°{minutes:0{3 + decimals}.{decimals}f}'{hemisphere}"


# --------------------------------------------------------------------------- #
# UTM
# --------------------------------------------------------------------------- #

def utm_zone(lat: float, lon: float) -> int:
    zone = int((lon + 180) // 6) + 1
    if zone > 60:
        zone = 60
    if 56 <= lat < 64 and 3 <= lon < 12:                  # south-west Norway
        return 32
    if 72 <= lat < 84 and lon >= 0:                         # Svalbard
        if lon < 9:
            return 31
        if lon < 21:
            return 33
        if lon < 33:
            return 35
        if lon < 42:
            return 37
    return zone


def lat_band(lat: float) -> str:
    if not -80 <= lat <= 84:
        raise GeographyError("UTM / MGRS cover latitudes 80°S..84°N (beyond: UPS, polar stereographic)")
    return BANDS[min(int((lat + 80) // 8), len(BANDS) - 1)]


def to_utm(lat: float, lon: float, zone: int | None = None) -> dict:
    """{zone, band, hemisphere, easting, northing, convergence_deg, scale} of a WGS84 point."""
    lat, lon = _check_lat_lon(lat, lon)
    band = lat_band(lat)
    zone = int(zone or utm_zone(lat, lon))
    lon0 = math.radians((zone - 1) * 6 - 180 + 3)
    phi, lam = math.radians(lat), math.radians(lon) - lon0
    root = 2 * math.sqrt(_N) / (1 + _N)
    t = math.sinh(math.atanh(math.sin(phi)) - root * math.atanh(root * math.sin(phi)))
    xi_p = math.atan2(t, math.cos(lam))
    eta_p = math.atanh(math.sin(lam) / math.sqrt(1 + t * t))
    xi, eta = xi_p, eta_p
    sigma, tau = 1.0, 0.0
    for j, alpha in enumerate(_ALPHA, start=1):
        xi += alpha * math.sin(2 * j * xi_p) * math.cosh(2 * j * eta_p)
        eta += alpha * math.cos(2 * j * xi_p) * math.sinh(2 * j * eta_p)
        sigma += 2 * j * alpha * math.cos(2 * j * xi_p) * math.cosh(2 * j * eta_p)
        tau += 2 * j * alpha * math.sin(2 * j * xi_p) * math.sinh(2 * j * eta_p)
    easting = 500_000 + K0 * _RECT * eta
    northing = K0 * _RECT * xi + (10_000_000 if lat < 0 else 0)
    # Meridian convergence and point scale (Karney 2011, eq. 13 / 14 with the series' sigma / tau)
    gamma = math.atan(tau / sigma) + math.atan(t / math.sqrt(1 + t * t) * math.tan(lam))
    scale = (K0 * _RECT / A * math.sqrt(1 + ((1 - _N) / (1 + _N) * math.tan(phi)) ** 2)
             * math.sqrt(sigma * sigma + tau * tau) / math.sqrt(t * t + math.cos(lam) ** 2))
    return {"zone": zone, "band": band, "hemisphere": "S" if lat < 0 else "N", "easting": round(easting, 3),
            "northing": round(northing, 3), "convergence_deg": round(math.degrees(gamma), 6),
            "scale": round(scale, 8)}


def from_utm(zone: int, easting: float, northing: float, hemisphere: str = "N") -> tuple[float, float]:
    """(lat, lon) of a UTM coordinate; hemisphere N / S (a latitude band letter is accepted: N..X north)."""
    zone = int(zone)
    if not 1 <= zone <= 60:
        raise GeographyError(f"UTM zone {zone} out of range (1..60)")
    south = _hemisphere_south(hemisphere)
    xi = (float(northing) - (10_000_000 if south else 0)) / (K0 * _RECT)
    eta = (float(easting) - 500_000) / (K0 * _RECT)
    xi_p, eta_p = xi, eta
    for j, beta in enumerate(_BETA, start=1):
        xi_p -= beta * math.sin(2 * j * xi) * math.cosh(2 * j * eta)
        eta_p -= beta * math.cos(2 * j * xi) * math.sinh(2 * j * eta)
    chi = math.asin(math.sin(xi_p) / math.cosh(eta_p))
    phi = chi + sum(delta * math.sin(2 * j * chi) for j, delta in enumerate(_DELTA, start=1))
    lon0 = (zone - 1) * 6 - 180 + 3
    lam = math.atan2(math.sinh(eta_p), math.cos(xi_p))
    return math.degrees(phi), lon0 + math.degrees(lam)


def _hemisphere_south(text: str) -> bool:
    """N / S / NORTH / SOUTH, or a latitude band letter (C..M south, N..X north)."""
    value = str(text or "N").strip().upper()
    if value in ("S", "SOUTH", "SUD"):
        return True
    if value in ("N", "NORTH", "NORD"):
        return False
    if len(value) == 1 and value in BANDS:
        return value < "N"
    raise GeographyError(f"hemisphere {text!r}: N / S or a latitude band letter")


# --------------------------------------------------------------------------- #
# MGRS
# --------------------------------------------------------------------------- #

def to_mgrs(lat: float, lon: float, precision_m: int = 1) -> str:
    """MGRS reference, e.g. 31U DQ 48251 11932 (precision 1, 10, 100, 1000 or 10000 m)."""
    if precision_m not in (1, 10, 100, 1000, 10000):
        raise GeographyError("MGRS precision: 1, 10, 100, 1000 or 10000 m")
    utm = to_utm(lat, lon)
    zone, easting, northing = utm["zone"], utm["easting"], utm["northing"]
    column = MGRS_COLUMNS[(zone - 1) % 3][int(easting // 100_000) - 1]
    row = MGRS_ROWS[(int(northing // 100_000) + (5 if zone % 2 == 0 else 0)) % 20]
    digits = 5 - int(round(math.log10(precision_m)))
    e = int((easting % 100_000) // precision_m)
    n = int((northing % 100_000) // precision_m)
    tail = f" {e:0{digits}d} {n:0{digits}d}" if digits else ""
    return f"{zone}{utm['band']} {column}{row}{tail}"


_MGRS = re.compile(r"^\s*(\d{1,2})\s*([C-HJ-NP-X])\s*([A-HJ-NP-Z])([A-HJ-NP-V])\s*(\d*)\s*(\d*)\s*$", re.I)


def from_mgrs(text: str) -> dict:
    """{lat, lon, zone, band, easting, northing, precision_m} of the CENTRE-less south-west corner of an MGRS square."""
    match = _MGRS.match(str(text))
    if not match:
        raise GeographyError(f"not an MGRS reference: {text!r} (example: 32T PP 12345 67890)")
    zone, band, col, row, east, north = match.groups()
    zone, band, col, row = int(zone), band.upper(), col.upper(), row.upper()
    if len(east + north) % 2 or len(east + north) > 10:
        raise GeographyError(f"MGRS {text!r}: the easting and northing digits must be as many (up to 5 each)")
    if not north and len(east) > 0:
        half = len(east) // 2
        east, north = east[:half], east[half:]
    digits = len(east)
    precision = 10 ** (5 - digits)
    columns = MGRS_COLUMNS[(zone - 1) % 3]
    if col not in columns:
        raise GeographyError(f"MGRS {text!r}: column letter {col} is not used in zone {zone}")
    easting = (columns.index(col) + 1) * 100_000 + (int(east) * precision if digits else 0)
    row_index = (MGRS_ROWS.index(row) - (5 if zone % 2 == 0 else 0)) % 20
    northing = row_index * 100_000 + (int(north) * precision if digits else 0)
    south = band < "N"
    band_south = -80 + BANDS.index(band) * 8
    lon0 = (zone - 1) * 6 - 180 + 3
    least = to_utm(band_south, lon0, zone)["northing"] if band_south > -80 else (1_100_000 if south else 0)
    while northing < least - 100_000:
        northing += 2_000_000
    lat, lon = from_utm(zone, easting, northing, "S" if south else "N")
    return {"lat": lat, "lon": lon, "zone": zone, "band": band, "easting": easting, "northing": northing,
            "precision_m": precision}


# --------------------------------------------------------------------------- #
# Geodesics
# --------------------------------------------------------------------------- #

def inverse(lat1: float, lon1: float, lat2: float, lon2: float) -> dict:
    """Ellipsoidal distance (m) and the initial / final azimuths (deg from north) between two points (Vincenty)."""
    lat1, lon1 = _check_lat_lon(lat1, lon1)
    lat2, lon2 = _check_lat_lon(lat2, lon2)
    if (lat1, lon1) == (lat2, lon2):
        return {"distance_m": 0.0, "azimuth1_deg": 0.0, "azimuth2_deg": 0.0, "method": "Vincenty (WGS84)"}
    L = math.radians(lon2 - lon1)
    U1, U2 = math.atan((1 - F) * math.tan(math.radians(lat1))), math.atan((1 - F) * math.tan(math.radians(lat2)))
    sinU1, cosU1, sinU2, cosU2 = math.sin(U1), math.cos(U1), math.sin(U2), math.cos(U2)
    lam = L
    for _ in range(200):
        sin_lam, cos_lam = math.sin(lam), math.cos(lam)
        sin_sigma = math.hypot(cosU2 * sin_lam, cosU1 * sinU2 - sinU1 * cosU2 * cos_lam)
        if sin_sigma == 0:
            return {"distance_m": 0.0, "azimuth1_deg": 0.0, "azimuth2_deg": 0.0, "method": "Vincenty (WGS84)"}
        cos_sigma = sinU1 * sinU2 + cosU1 * cosU2 * cos_lam
        sigma = math.atan2(sin_sigma, cos_sigma)
        sin_alpha = cosU1 * cosU2 * sin_lam / sin_sigma
        cos2_alpha = 1 - sin_alpha ** 2
        cos_2sm = cos_sigma - 2 * sinU1 * sinU2 / cos2_alpha if cos2_alpha else 0.0
        C = F / 16 * cos2_alpha * (4 + F * (4 - 3 * cos2_alpha))
        previous = lam
        lam = L + (1 - C) * F * sin_alpha * (sigma + C * sin_sigma * (cos_2sm + C * cos_sigma *
                                                                         (-1 + 2 * cos_2sm ** 2)))
        if abs(lam - previous) < 1e-12:
            break
    else:
        solved = _antipodal(lat1, lon1, lat2, lon2)
        if solved is not None:
            return {"distance_m": round(solved[0], 4), "azimuth1_deg": round(solved[1], 6),
                    "azimuth2_deg": round(solved[2], 6),
                    "method": "Vincenty direct solved for the second point (WGS84; nearly antipodal points, where "
                              "Vincenty's inverse does not converge)"}
        distance = great_circle_m(lat1, lon1, lat2, lon2)
        return {"distance_m": round(distance, 3), "azimuth1_deg": round(initial_bearing(lat1, lon1, lat2, lon2), 6),
                "azimuth2_deg": None, "method": "great circle on the mean sphere (nearly antipodal points: Vincenty "
                                                 "does not converge; error up to ~0.5 %)"}
    u2 = cos2_alpha * (A * A - B * B) / (B * B)
    big_a = 1 + u2 / 16384 * (4096 + u2 * (-768 + u2 * (320 - 175 * u2)))
    big_b = u2 / 1024 * (256 + u2 * (-128 + u2 * (74 - 47 * u2)))
    delta = big_b * sin_sigma * (cos_2sm + big_b / 4 * (cos_sigma * (-1 + 2 * cos_2sm ** 2) - big_b / 6 * cos_2sm *
                                                       (-3 + 4 * sin_sigma ** 2) * (-3 + 4 * cos_2sm ** 2)))
    distance = B * big_a * (sigma - delta)
    az1 = math.degrees(math.atan2(cosU2 * math.sin(lam), cosU1 * sinU2 - sinU1 * cosU2 * math.cos(lam))) % 360
    az2 = math.degrees(math.atan2(cosU1 * math.sin(lam), -sinU1 * cosU2 + cosU1 * sinU2 * math.cos(lam))) % 360
    return {"distance_m": round(distance, 4), "azimuth1_deg": round(az1, 6), "azimuth2_deg": round(az2, 6),
            "method": "Vincenty (WGS84)"}


def direct(lat: float, lon: float, azimuth_deg: float, distance_m: float) -> dict:
    """The point reached from (lat, lon) going distance_m along the geodesic with the initial azimuth (Vincenty)."""
    lat, lon = _check_lat_lon(lat, lon)
    lat2, lon2, az2 = _direct(lat, lon, azimuth_deg, distance_m)
    return {"lat": round(lat2, 9), "lon": round(lon2, 9), "final_azimuth_deg": round(az2, 6),
            "method": "Vincenty direct (WGS84)"}


def _direct(lat: float, lon: float, azimuth_deg: float, distance_m: float) -> tuple[float, float, float]:
    """direct() unrounded: (lat2, lon2, final azimuth) in degrees."""
    alpha1 = math.radians(float(azimuth_deg))
    s = float(distance_m)
    tan_u1 = (1 - F) * math.tan(math.radians(lat))
    cos_u1 = 1 / math.sqrt(1 + tan_u1 ** 2)
    sin_u1 = tan_u1 * cos_u1
    sigma1 = math.atan2(tan_u1, math.cos(alpha1))
    sin_alpha = cos_u1 * math.sin(alpha1)
    cos2_alpha = 1 - sin_alpha ** 2
    u2 = cos2_alpha * (A * A - B * B) / (B * B)
    big_a = 1 + u2 / 16384 * (4096 + u2 * (-768 + u2 * (320 - 175 * u2)))
    big_b = u2 / 1024 * (256 + u2 * (-128 + u2 * (74 - 47 * u2)))
    sigma = s / (B * big_a)
    for _ in range(200):
        cos_2sm = math.cos(2 * sigma1 + sigma)
        sin_sigma, cos_sigma = math.sin(sigma), math.cos(sigma)
        delta = big_b * sin_sigma * (cos_2sm + big_b / 4 * (cos_sigma * (-1 + 2 * cos_2sm ** 2) - big_b / 6 *
                                                           cos_2sm * (-3 + 4 * sin_sigma ** 2) *
                                                           (-3 + 4 * cos_2sm ** 2)))
        previous = sigma
        sigma = s / (B * big_a) + delta
        if abs(sigma - previous) < 1e-12:
            break
    sin_sigma, cos_sigma = math.sin(sigma), math.cos(sigma)
    cos_2sm = math.cos(2 * sigma1 + sigma)
    x = sin_u1 * sin_sigma - cos_u1 * cos_sigma * math.cos(alpha1)
    lat2 = math.atan2(sin_u1 * cos_sigma + cos_u1 * sin_sigma * math.cos(alpha1), (1 - F) * math.hypot(sin_alpha, x))
    lam = math.atan2(sin_sigma * math.sin(alpha1), cos_u1 * cos_sigma - sin_u1 * sin_sigma * math.cos(alpha1))
    C = F / 16 * cos2_alpha * (4 + F * (4 - 3 * cos2_alpha))
    L = lam - (1 - C) * F * sin_alpha * (sigma + C * sin_sigma * (cos_2sm + C * cos_sigma * (-1 + 2 * cos_2sm ** 2)))
    lon2 = (lon + math.degrees(L) + 180) % 360 - 180
    az2 = math.degrees(math.atan2(sin_alpha, -x)) % 360
    return math.degrees(lat2), lon2, az2


def _antipodal(lat1: float, lon1: float, lat2: float, lon2: float) -> tuple[float, float, float] | None:
    """
    (distance m, initial azimuth, final azimuth) of nearly antipodal points, where Vincenty's inverse does not
    converge: the direct problem solved for the azimuth and the distance that reach the second point (Newton's method
    on the north / east miss in metres, numerical Jacobian), started from 24 azimuths; the shortest geodesic found
    wins (two can tie: through either pole). None when no start reaches the point within 1 mm.
    """
    metres_per_degree = math.pi * MEAN_RADIUS_M / 180
    east_scale = metres_per_degree * math.cos(math.radians(lat2))

    def miss(azimuth: float, distance: float) -> tuple[float, float]:
        lat, lon, _ = _direct(lat1, lon1, azimuth, distance)
        return (lat - lat2) * metres_per_degree, ((lon - lon2 + 180) % 360 - 180) * east_scale

    start = great_circle_m(lat1, lon1, lat2, lon2)
    best: tuple[float, float] | None = None
    for azimuth in (step * 15.0 for step in range(24)):
        distance = start
        for _ in range(60):
            north, east = miss(azimuth, distance)
            if math.hypot(north, east) < 1e-4:
                break
            a_north, a_east = miss(azimuth + 1e-5, distance)
            s_north, s_east = miss(azimuth, distance + 1.0)
            j11, j12 = (a_north - north) / 1e-5, s_north - north
            j21, j22 = (a_east - east) / 1e-5, s_east - east
            det = j11 * j22 - j12 * j21
            if det == 0:
                break
            azimuth = (azimuth + max(-20.0, min(20.0, (-north * j22 + east * j12) / det))) % 360
            distance += max(-200_000.0, min(200_000.0, (-east * j11 + north * j21) / det))
        if distance > 0 and math.hypot(*miss(azimuth, distance)) < 1e-3 and (best is None or distance < best[1]):
            best = (azimuth, distance)
    if best is None:
        return None
    return best[1], best[0], _direct(lat1, lon1, best[0], best[1])[2]


def great_circle_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    from engine.formats.geodata.measure import haversine_m
    return haversine_m(lat1, lon1, lat2, lon2)


def initial_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return math.degrees(math.atan2(y, x)) % 360


def compass_point(azimuth_deg: float) -> str:
    points = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")
    return points[int((float(azimuth_deg) % 360) / 22.5 + 0.5) % 16]


def _q(phi: float) -> float:
    e2 = F * (2 - F)
    e = math.sqrt(e2)
    sin = math.sin(phi)
    return (1 - e2) * (sin / (1 - e2 * sin * sin) - math.log((1 - e * sin) / (1 + e * sin)) / (2 * e))


def authalic_latitude(lat: float) -> float:
    """The latitude on the authalic sphere that keeps areas (degrees)."""
    return math.degrees(math.asin(max(-1.0, min(1.0, _q(math.radians(lat)) / _q(math.pi / 2)))))


def polygon_area_m2(ring: list) -> float:
    """
    Area of a ring of (lon, lat) whose edges are geodesics (the shortest path, as GIS geodesic areas, GeographicLib and
    PostGIS geography read a polygon): latitudes mapped to the authalic sphere (equal-area), then the exact spherical
    excess of each edge's triangle with the pole, tan(E/2) = tan(dlon/2) (tan(phi1/2) + tan(phi2/2)) /
    (1 + tan(phi1/2) tan(phi2/2)). An edge between two points of the same latitude is NOT the parallel: a
    graticule cell is read with straight (great-circle) top and bottom edges unless its edges are densified. Holes
    are subtracted by the caller (polygon_with_holes_area_m2).
    """
    points = [(float(p[0]), math.radians(authalic_latitude(float(p[1])))) for p in ring]
    if len(points) > 1 and points[0] == points[-1]:
        points = points[:-1]
    if len(points) < 3:
        return 0.0
    total = turn = 0.0
    for i, (lon1, phi1) in enumerate(points):
        lon2, phi2 = points[(i + 1) % len(points)]
        step = lon2 - lon1
        if abs(step) > 180:
            step -= math.copysign(360, step)
        turn += step
        t1, t2 = math.tan(phi1 / 2), math.tan(phi2 / 2)
        total += 2 * math.atan2(math.tan(math.radians(step) / 2) * (t1 + t2), 1 + t1 * t2)
    excess = abs(total)
    if abs(turn) > 180:                          # the ring goes round a pole: the triangles give 2 pi - area
        excess = 2 * math.pi - excess
    return excess * AUTHALIC_RADIUS_M ** 2


def polygon_with_holes_area_m2(rings: list) -> float:
    """The area of a polygon given as [outer ring, hole, hole...]: the holes are subtracted, never added."""
    if not rings:
        return 0.0
    return max(polygon_area_m2(rings[0]) - sum(polygon_area_m2(hole) for hole in rings[1:]), 0.0)


def timezone_at(lat: float, lon: float) -> str:
    """The IANA time zone of a point (timezonefinder, offline). GeographyError when it is not installed."""
    lat, lon = _check_lat_lon(lat, lon)
    try:
        from timezonefinder import TimezoneFinder
    except ImportError as exc:
        raise GeographyError("timezonefinder is not installed") from exc
    return TimezoneFinder().timezone_at(lng=lon, lat=lat) or ""
