"""The GeoComputeTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.humanities.geography.tool_schemas import (
    COMPUTE_INPUT_SCHEMA, COMPUTE_OPERATIONS, compute_file,
)

from engine.domains.humanities.geography.tools.common import _point, _reproject, _require, _result
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# geo_compute
# --------------------------------------------------------------------------- #

def _compute(operation: str, args: dict, read_points) -> tuple[dict, list[str]]:
    """The offline computations of geo_compute (read_points(path, attribute) reads a geographic file)."""
    from engine.domains.humanities.geography import GeographyError, climate, coords, geotime, meteo, seismo, spatial

    notes: list[str] = []
    if operation == "dms":
        if "value" in args:
            value = coords.parse_angle(args["value"])
            axis = "lon" if str(args.get("axis") or "").lower().startswith("lon") else "lat"
            return {"decimal_deg": round(value, 8), "dms": coords.format_dms(value, axis),
                    "dm": coords.format_dm(value, axis)}, notes
        lat, lon = _point(args)
        return {"decimal": [round(lat, 8), round(lon, 8)],
                "dms": f"{coords.format_dms(lat, 'lat')} {coords.format_dms(lon, 'lon')}",
                "dm": f"{coords.format_dm(lat, 'lat')} {coords.format_dm(lon, 'lon')}"}, notes
    if operation == "utm":
        if args.get("zone") is not None and args.get("easting") is not None:
            lat, lon = coords.from_utm(int(args["zone"]), float(args["easting"]), float(args["northing"]),
                                       str(args.get("hemisphere") or "N"))
            return {"lat": round(lat, 8), "lon": round(lon, 8), "dms": f"{coords.format_dms(lat, 'lat')} "
                    f"{coords.format_dms(lon, 'lon')}"}, ["inverse Transverse Mercator, Krüger series (WGS84)"]
        lat, lon = _point(args)
        notes.append("Transverse Mercator by the Krüger series (Karney 2011), WGS84, scale 0.9996: sub-millimetre "
                     "within the zone")
        return coords.to_utm(lat, lon, args.get("zone")), notes
    if operation == "mgrs":
        if args.get("mgrs"):
            return coords.from_mgrs(str(args["mgrs"])), ["the south-west corner of the MGRS square (add half the "
                                                          "precision for its centre)"]
        lat, lon = _point(args)
        return {"mgrs": coords.to_mgrs(lat, lon, int(args.get("precision_m") or 1))}, notes
    if operation == "distance":
        points = [_point(p) for p in (args.get("points") or [args.get("from"), args.get("to")]) if p is not None]
        if len(points) < 2:
            raise GeographyError("distance needs points: [[lat, lon], [lat, lon], ...] (or from / to)")
        legs, total = [], 0.0
        for (lat1, lon1), (lat2, lon2) in zip(points, points[1:]):
            leg = coords.inverse(lat1, lon1, lat2, lon2)
            leg["great_circle_m"] = round(coords.great_circle_m(lat1, lon1, lat2, lon2), 1)
            if leg.get("azimuth1_deg") is not None:
                leg["initial_direction"] = coords.compass_point(leg["azimuth1_deg"])
            legs.append(leg)
            total += leg["distance_m"]
        notes.append("ellipsoidal distances on WGS84 (Vincenty); great_circle_m = the mean sphere, for comparison; "
                     "straight lines, not road or trail distances")
        return {"total_m": round(total, 3), "total_km": round(total / 1000, 4), "legs": legs}, notes
    if operation == "destination":
        lat, lon = _point(args)
        return coords.direct(lat, lon, float(args["azimuth_deg"]), float(args["distance_m"])), notes
    if operation == "area":
        if args.get("path"):
            polygons = read_points(args["path"], None, polygons=True)
        else:
            outer = [(lon, lat) for lat, lon in (_point(p) for p in args.get("polygon") or [])]
            holes = [[(lon, lat) for lat, lon in (_point(p) for p in hole)] for hole in args.get("holes") or []]
            polygons = [[outer, *holes]]
        areas = []
        for rings in polygons:
            ring = rings[0] if rings else []
            if len(ring) < 3:
                continue
            perimeter = sum(coords.inverse(a[1], a[0], b[1], b[0])["distance_m"]
                            for a, b in zip(ring, ring[1:] + ring[:1]) if a != b)
            area = coords.polygon_with_holes_area_m2(rings)
            areas.append({"area_km2": round(area / 1e6, 6), "area_ha": round(area / 1e4, 4),
                          "perimeter_km": round(perimeter / 1000, 4), "vertices": len(ring),
                          "holes": len(rings) - 1})
        if not areas:
            raise GeographyError("area needs a polygon: [[lat, lon], ...] (3 vertices or more) or a file with polygons")
        notes.append("area with geodesic edges on the authalic sphere (equal-area latitudes, spherical excess); "
                     "holes subtracted; the perimeter is the outer ring's")
        return {"polygons": areas, "total_km2": round(sum(a["area_km2"] for a in areas), 6)}, notes
    if operation == "timezone":
        lat, lon = _point(args)
        from datetime import datetime
        from zoneinfo import ZoneInfo

        zone = coords.timezone_at(lat, lon)
        now = datetime.now(ZoneInfo(zone)) if zone else None
        return {"timezone": zone, "utc_offset_now": now.strftime("%z") if now else None,
                "local_time_now": now.isoformat(timespec="minutes") if now else None}, ["timezonefinder (offline)"]
    if operation == "koppen":
        latitude = float(args["latitude"]) if args.get("latitude") not in (None, "") else None
        return climate.koppen(args.get("temperature_c") or [], args.get("precipitation_mm") or [], latitude,
                              float(args.get("cold_threshold_c", 0))), notes
    if operation == "meteo":
        return meteo.calculate(str(args.get("quantity") or ""), args), notes
    if operation == "seismic":
        return seismo.magnitude_facts(args), notes
    if operation == "geologic_time":
        if args.get("unit"):
            return geotime.unit(str(args["unit"])), notes
        return geotime.at_age(float(args.get("age_ma"))), notes
    if operation == "morans_i":
        if args.get("path"):
            xs, ys, values = read_points(args["path"], str(args.get("attribute") or ""))
            geographic = True
        else:
            rows = args.get("points") or []
            ys, xs, values = [], [], []
            for row in rows:
                lat, lon = _point(row)
                ys.append(lat)
                xs.append(lon)
                values.append(float(row["value"] if isinstance(row, dict) else row[2]))
            geographic = True
        return spatial.morans_i(values, xs, ys, geographic, args.get("k") or 8, args.get("band_km"),
                                int(args.get("permutations", 999))), notes
    raise GeographyError(f"unknown operation {operation!r}")


class GeoComputeTool(DomainTool):
    name = "geo_compute"
    group = "science"
    read_only = True                    # computes only (an optional geographic file is only read)
    path_scope = PATH_SCOPE_READ
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path",)
    OPERATIONS = tuple(COMPUTE_OPERATIONS)
    operations = COMPUTE_OPERATIONS
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)
    description = (
        "Geography computed offline by CarlEgid's code (WGS84; never estimate these yourself): operation + args. "
        "dms {value, axis | lat, lon}; utm {lat, lon | zone, easting, northing, hemisphere}; mgrs {lat, lon, "
        "precision_m | mgrs}; distance {points: [[lat, lon], ...]}: Vincenty distances and bearings, straight lines "
        "not routes; destination {lat, lon, azimuth_deg, distance_m}; area {polygon: [[lat, lon], ...], holes | "
        "top-level path}; timezone {lat, lon}; koppen {temperature_c[12], precipitation_mm[12], latitude}; meteo "
        "{quantity, its inputs}; seismic {magnitude, compare_to | moment_nm}; geologic_time {age_ma | unit}; "
        "morans_i {points: [[lat, lon, value], ...] | top-level path + attribute, k | band_km}. Angles: decimal "
        "degrees or DMS text. Reads the file in path, writes nothing. Sunrise / sunset: astro_compute; DEMs: "
        "geo_raster."
    )
    input_schema = COMPUTE_INPUT_SCHEMA

    def permission_summary(self, arguments: dict) -> str:
        return msg("Geography computation: {operation}", operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.geography import GeographyError

        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in self.OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(self.OPERATIONS)}")
        if operation == "timezone":
            problem = _require(context, ["timezonefinder"])
            if problem:
                return ToolResult.failure(problem)
        args = dict(arguments.get("args") if isinstance(arguments.get("args"), dict) else {})
        args.pop("path", None)
        raw = compute_file(arguments)        # args.path meets the permission checks too (framework call_paths.py)
        if raw:
            args["path"] = str(resolve_target(raw, self.path_base(context)))

        read_notes: list[str] = []

        def read_points(path, attribute, polygons=False):
            return _read_points(Path(path), attribute, polygons, context, read_notes)

        try:
            result, notes = await asyncio.to_thread(_compute, operation, args, read_points)
        except (GeographyError, KeyError, TypeError, ValueError) as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result(f"geo {operation}", result, context, read_notes + list(notes))


def polygon_centroid(rings) -> tuple[float, float]:
    """The area-weighted centroid of the outer rings of a (multi)polygon, every part counted, the closing vertex
    once (a degenerate ring: the mean of its distinct vertices)."""
    total = cx = cy = 0.0
    points = []
    for ring in rings:
        ring = [tuple(map(float, c[:2])) for c in ring]
        if len(ring) > 1 and ring[0] == ring[-1]:
            ring = ring[:-1]
        points += ring
        for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]):
            cross = x0 * y1 - x1 * y0
            total += cross
            cx += (x0 + x1) * cross
            cy += (y0 + y1) * cross
    if abs(total) < 1e-15:
        if not points:
            raise ValueError("a polygon without vertices")
        return sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points)
    return cx / (3 * total), cy / (3 * total)


def _read_points(path: Path, attribute: str | None, polygons: bool, context: ToolContext,
                 notes: list[str] | None = None):
    """The polygons of a geographic file (each [outer ring, holes...] of (lon, lat)), or the (xs, ys, values) of its
    points / polygon centroids; a projected file is reprojected to WGS84 first (the conversion note into `notes`)."""
    from engine.formats.geodata.model import GeoError
    from engine.domains.humanities.geography import GeographyError
    from engine.tools.formats.geodata import geo_settings, read_limited

    if not path.is_file():
        raise GeographyError(f"file not found: {path}")
    try:
        services: SettingsView = context.services
        data = read_limited(path, geo_settings(services.settings))
    except (GeoError, OSError) as exc:
        raise GeographyError(f"geographic file not read: {exc}") from exc
    if data.planar:
        reprojected = _reproject(data, context)
        if notes is not None:
            notes += reprojected
    if polygons:                                 # [[outer ring, hole, ...], ...]: the holes stay with their polygon
        found = []
        for feature in data.features:
            parts = ([feature.coords] if feature.kind == "Polygon" else feature.coords
                     if feature.kind == "MultiPolygon" else [])
            found += [[[tuple(c[:2]) for c in ring] for ring in polygon] for polygon in parts]
        return found
    xs, ys, values = [], [], []
    for feature in data.features:
        value = (feature.properties or {}).get(attribute or "")
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        if feature.kind == "Point":
            x, y = feature.coords[0], feature.coords[1]
        elif feature.kind in ("Polygon", "MultiPolygon"):
            outer = [feature.coords[0]] if feature.kind == "Polygon" else [part[0] for part in feature.coords]
            x, y = polygon_centroid(outer)
        else:
            continue
        xs.append(float(x))
        ys.append(float(y))
        values.append(value)
    if not values:
        raise GeographyError(f"no point or polygon of the file has a numeric {attribute!r} attribute")
    return xs, ys, values
