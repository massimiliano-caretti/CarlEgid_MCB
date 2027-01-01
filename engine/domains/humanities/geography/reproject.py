"""
Projected geographic files brought back to WGS84 longitude / latitude, so the Geography agent's computations (areas,
centroids, Moran's I, web maps) can use them instead of refusing them.

Two ways, chosen at run time:

  1. pyproj (PROJ) in CarlEgid's engine environment, when installed: ANY coordinate reference system the file states
     (EPSG code, WKT of a shapefile .prj), datum shifts included (Gauss-Boaga / Monte Mario, ED50, NAD27...).
  2. Built in, pure Python, when pyproj is missing: the systems that need no datum shift —
       - UTM on WGS84 or on a GRS80 datum (ETRS89, RDN2008, ETRF2000, NAD83: same ellipsoid to 0.1 mm, frames within
         about a metre of WGS84), by the Krüger series of engine/domains/humanities/geography/coords.py (sub-millimetre). Recognised by
         name ("WGS 84 / UTM zone 32N", "ETRS_1989_UTM_Zone_33N"), by EPSG code (326zz / 327zz, 258zz, 269zz,
         6707-6709 / 7791-7793 RDN2008) or by a WKT Transverse Mercator with UTM parameters;
       - Web Mercator (EPSG:3857 / 900913, "Pseudo-Mercator"), the spherical inverse.
     Anything else (another datum, another projection, an unknown system) is refused with the pyproj install hint:
     a datum shift of 50-200 m is never ignored silently.

The coordinates are converted in place; the result notes say which system was read and how it was converted.
"""

from __future__ import annotations

import math
import re

from engine.domains.humanities.geography import GeographyError

WEB_MERCATOR_RADIUS = 6378137.0
# GRS80 / WGS84-equivalent datums: no shift needed at the metre level
SAFE_DATUM = re.compile(r"WGS[\s_]*(?:19)?84|ETRS|EUROPEAN[\s_]TERRESTRIAL|RDN[\s_]*2008|ETRF|NAD[\s_]*(?:19)?83|"
                        r"GRS[\s_]*(?:19)?80|ITRF", re.IGNORECASE)
OTHER_DATUM = re.compile(r"ED[\s_]*50|EUROPEAN[\s_]DATUM[\s_]1950|MONTE[\s_]MARIO|ROMA[\s_]*40|NAD[\s_]*(?:19)?27|"
                         r"OSGB|HAYFORD|INTERNATIONAL[\s_]1924|CLARKE|BESSEL|TOKYO|PULKOVO|AGD|ARC[\s_]1960",
                         re.IGNORECASE)
UTM_NAME = re.compile(r"UTM[\s_]+zone[\s_]*(\d{1,2})\s*([NS])\b", re.IGNORECASE)
EPSG_CODE = re.compile(r"EPSG\D{0,3}(\d{4,6})", re.IGNORECASE)
WEB_MERCATOR = re.compile(r"pseudo[\s_-]*mercator|web[\s_]*mercator|popular[\s_]visualisation|\b(?:3857|900913|3785|"
                          r"102100)\b", re.IGNORECASE)


def _epsg_utm(code: int) -> tuple[int, str, str] | None:
    """(zone, hemisphere, datum) of a UTM EPSG code on a WGS84-equivalent datum, else None."""
    if 32601 <= code <= 32660:
        return code - 32600, "N", "WGS 84"
    if 32701 <= code <= 32760:
        return code - 32700, "S", "WGS 84"
    if 25828 <= code <= 25838:
        return code - 25800, "N", "ETRS89"
    if 26901 <= code <= 26923:
        return code - 26900, "N", "NAD83"
    if code in (6707, 6708, 6709):                         # RDN2008 / UTM zone 32N, 33N, 34N (N-E axis order)
        return code - 6675, "N", "RDN2008"
    if code in (7791, 7792, 7793):                         # RDN2008 / UTM zone 32N, 33N, 34N (E-N)
        return code - 7759, "N", "RDN2008"
    return None


def _wkt_parameter(wkt: str, name: str) -> float | None:
    found = re.search(r'PARAMETER\["' + name + r'"\s*,\s*([-+0-9.eE]+)', wkt, re.IGNORECASE)
    return float(found.group(1)) if found else None


def _utm_from_wkt(wkt: str) -> tuple[int, str] | None:
    """A WKT Transverse Mercator with the UTM parameters (k 0.9996, false easting 500 km, a zone meridian)."""
    if not re.search(r'PROJECTION\["Transverse_Mercator"', wkt, re.IGNORECASE):
        return None
    meridian = _wkt_parameter(wkt, "central_meridian")
    scale = _wkt_parameter(wkt, "scale_factor")
    easting = _wkt_parameter(wkt, "false_easting")
    northing = _wkt_parameter(wkt, "false_northing") or 0.0
    if meridian is None or scale is None or easting is None:
        return None
    zone = (meridian + 183) / 6
    if abs(scale - 0.9996) > 1e-9 or abs(easting - 500000) > 1e-3 or abs(zone - round(zone)) > 1e-9:
        return None
    if northing not in (0.0, 10_000_000.0) or not 1 <= round(zone) <= 60:
        return None
    return int(round(zone)), "S" if northing else "N"


def recognise(crs: str, wkt: str = "") -> dict | None:
    """The built-in conversion for a system: {kind: utm|webmercator, zone, hemisphere, datum, swap}, or None."""
    text = f"{crs}\n{wkt}"
    if OTHER_DATUM.search(text):
        return None
    swap = "(N-E)" in text.upper().replace(" ", "")
    for found in EPSG_CODE.finditer(text):
        code = int(found.group(1))
        utm = _epsg_utm(code)
        if utm:
            return {"kind": "utm", "zone": utm[0], "hemisphere": utm[1], "datum": utm[2],
                    "swap": swap or code in (6707, 6708, 6709)}
    if WEB_MERCATOR.search(text):
        return {"kind": "webmercator", "swap": False}
    named = UTM_NAME.search(text)
    datum = SAFE_DATUM.search(text)
    if named and datum:
        return {"kind": "utm", "zone": int(named.group(1)), "hemisphere": named.group(2).upper(),
                "datum": datum.group(0), "swap": swap}
    from_wkt = _utm_from_wkt(wkt) if wkt else None
    if from_wkt and datum:
        return {"kind": "utm", "zone": from_wkt[0], "hemisphere": from_wkt[1], "datum": datum.group(0), "swap": swap}
    return None


def _builtin_converter(system: dict):
    from engine.domains.humanities.geography.coords import from_utm

    if system["kind"] == "webmercator":
        def convert(x: float, y: float) -> tuple[float, float]:
            lon = math.degrees(x / WEB_MERCATOR_RADIUS)
            lat = math.degrees(2 * math.atan(math.exp(y / WEB_MERCATOR_RADIUS)) - math.pi / 2)
            return lon, lat
        return convert
    zone, hemisphere, swap = system["zone"], system["hemisphere"], system["swap"]

    def convert(x: float, y: float) -> tuple[float, float]:
        easting, northing = (y, x) if swap else (x, y)
        if not (-500_000 <= easting <= 1_500_000 and -100 <= northing <= 10_000_100):
            raise GeographyError(f"coordinate ({x:g}, {y:g}) is not a UTM easting / northing of zone {zone}{hemisphere}")
        lat, lon = from_utm(zone, easting, northing, hemisphere)
        return lon, lat
    return convert


def _pyproj_converter(crs: str, wkt: str):
    """A converter through pyproj in the engine, or None when pyproj is not installed (or the system unknown to it)."""
    try:
        from pyproj import CRS, Transformer
        from pyproj.exceptions import CRSError
    except ImportError:
        return None
    try:
        source = CRS.from_user_input(wkt or crs)
    except (CRSError, ValueError, TypeError):
        return None
    transformer = Transformer.from_crs(source, CRS.from_epsg(4326), always_xy=True)
    return transformer.transform, source.name


def _convert_coords(coords, convert):
    if isinstance(coords, tuple):
        lon, lat = convert(float(coords[0]), float(coords[1]))
        if not (-180.0001 <= lon <= 180.0001 and -90.0001 <= lat <= 90.0001) or lon != lon or lat != lat:
            raise GeographyError(f"coordinate ({coords[0]:g}, {coords[1]:g}) does not fall on the Earth in this system")
        return (lon, lat) + tuple(coords[2:])
    return [_convert_coords(item, convert) for item in coords]


def to_lon_lat(data, use_pyproj: bool = True) -> list[str]:
    """
    Converts a planar GeoData (engine.formats.geodata.model) to WGS84 longitude / latitude in place and returns the notes; a
    GeoData already in longitude / latitude is left alone. Raises GeographyError when the system cannot be converted
    here (the message says that pyproj is needed).
    """
    if not data.planar:
        return []
    crs, wkt = str(data.crs or ""), str(data.crs_wkt or "")
    described = crs or (wkt[:80] if wkt else "unknown")
    pyproj = _pyproj_converter(crs, wkt) if use_pyproj and (crs or wkt) else None
    system = None
    if pyproj is not None:
        convert, name = pyproj
        how = f"reprojected from {name} to WGS84 longitude / latitude with pyproj (PROJ, datum shifts included)"
    else:
        system = recognise(crs, wkt)
        if system is None:
            raise GeographyError(
                f"the file is in projected coordinates ({described}) that CarlEgid converts only with pyproj (another "
                "datum or projection than UTM on WGS84 / ETRS89 / NAD83 and Web Mercator)")
        convert = _builtin_converter(system)
        how = ("reprojected from Web Mercator (EPSG:3857, spherical inverse) to WGS84 longitude / latitude"
               if system["kind"] == "webmercator" else
               f"reprojected from UTM zone {system['zone']}{system['hemisphere']} ({system['datum']}) to WGS84 "
               "longitude / latitude by the Krüger series (built in, sub-millimetre; GRS80 datums such as ETRS89 "
               "are within about a metre of WGS84)" + (", axis order northing-easting" if system["swap"] else ""))
    for feature in data.features:
        feature.coords = _convert_coords(feature.coords, convert)
    data.notes.append(how)
    data.crs, data.crs_wkt, data.planar = f"WGS 84 (from {described})", "", False
    return [how]
