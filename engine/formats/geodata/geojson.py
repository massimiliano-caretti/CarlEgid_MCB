"""
GeoJSON (RFC 7946): FeatureCollection, Feature, bare geometries and GeometryCollection (flattened into features).

Lines that carry per-coordinate times (the de-facto `coordinateProperties.times` of togeojson, or `coordTimes`) are
read as tracks, so a GPX -> GeoJSON -> GPX round trip keeps durations; heart rate / cadence / power arrays under
coordinateProperties come back too. The writer emits exactly that convention for tracks.
"""

from __future__ import annotations

import json

from engine.formats.geodata.measure import iso, parse_time, track_points_as_coords
from engine.formats.geodata.model import (
    GEOMETRY_KINDS, MAX_FEATURES, Feature, GeoData, GeoError, PointBudget, Track, TrackPoint, number,
)

SENSOR_KEYS = {"heart": "heart_rate", "heartRates": "heart_rate", "cadence": "cadence", "cads": "cadence",
               "power": "power", "watts": "power"}


def read_geojson(data: bytes, budget: PointBudget | None = None) -> GeoData:
    try:
        root = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise GeoError(f"not valid GeoJSON: {exc}") from exc
    if not isinstance(root, dict) or "type" not in root:
        raise GeoError("not GeoJSON: no top-level \"type\"")
    if root.get("type") == "Topology":           # TopoJSON in a .json file: its objects as GeoJSON features
        from engine.formats.geodata.textgeo import topology_to_geojson
        return read_geojson_object(topology_to_geojson(root), budget, "TopoJSON")
    return read_geojson_object(root, budget)


def read_geojson_object(root: dict, budget: PointBudget | None = None, source_format: str = "GeoJSON") -> GeoData:
    """GeoData from an already parsed GeoJSON object (the TopoJSON, WKT and CSV readers build one: textgeo.py)."""
    budget = budget or PointBudget()
    result = GeoData(source_format=source_format, name=str(root.get("name") or ""))
    crs = root.get("crs")
    if isinstance(crs, dict):
        properties = crs.get("properties") if isinstance(crs.get("properties"), dict) else {}
        result.crs = str(properties.get("name") or "")
    kind = root.get("type")
    if kind == "FeatureCollection":
        items = root.get("features")
        if not isinstance(items, list):
            raise GeoError("FeatureCollection without a \"features\" list")
        if len(items) > MAX_FEATURES:
            raise GeoError(f"too many features ({len(items):,})")
        for item in items:
            if isinstance(item, dict):
                _add_feature(result, item.get("geometry"), item.get("properties"), budget, item.get("id"))
    elif kind == "Feature":
        _add_feature(result, root.get("geometry"), root.get("properties"), budget, root.get("id"))
    else:
        _add_feature(result, root, {}, budget, None)
    _mark_projected(result)
    return result


GEOGRAPHIC_CRS = ("CRS84", "EPSG::4326", "EPSG:4326", "WGS84", "WGS 84", "EPSG::4258", "EPSG:4258", "EPSG::4979")


def _mark_projected(result: GeoData) -> None:
    """A GeoJSON 2008 "crs" naming a projected system (EPSG:3857, EPSG:32632...) or coordinates outside the longitude /
    latitude range: the data is planar (haversine on metres would give nonsense lengths and areas)."""
    from engine.formats.geodata.model import iter_coords

    named = result.crs.upper()
    if named and not any(code in named for code in GEOGRAPHIC_CRS):
        result.planar = True
        result.notes.append(f"crs {result.crs}: treated as a projected system (lengths and areas in its units)")
        return
    points = [c for f in result.features for c in iter_coords(f.coords)] + \
        [(p.lon, p.lat) for t in result.tracks for p in t.points]
    if any(abs(c[0]) > 180 or abs(c[1]) > 90 for c in points):
        result.planar = True
        result.notes.append("coordinates outside longitude / latitude: treated as planar (unknown units)")


MAX_NESTING = 32                    # GeometryCollection inside GeometryCollection


def _add_feature(result: GeoData, geometry, properties, budget: PointBudget, ident, depth: int = 0) -> None:
    properties = dict(properties) if isinstance(properties, dict) else {}
    if ident is not None and "id" not in properties:
        properties["id"] = ident
    if not isinstance(geometry, dict):
        note = "features without geometry were skipped"
        if note not in result.notes:
            result.notes.append(note)
        return
    kind = geometry.get("type")
    if kind == "GeometryCollection":
        if depth >= MAX_NESTING:
            raise GeoError(f"GeometryCollection nested more than {MAX_NESTING} levels")
        for inner in geometry.get("geometries") or []:
            _add_feature(result, inner, properties, budget, None, depth + 1)
        return
    if kind not in GEOMETRY_KINDS:
        raise GeoError(f"unknown geometry type {kind!r}")
    depth = {"Point": 0, "MultiPoint": 1, "LineString": 1, "MultiLineString": 2, "Polygon": 2, "MultiPolygon": 3}[kind]
    coords = _coords(geometry.get("coordinates"), depth, budget)
    track = _as_track(kind, coords, properties)
    if track is not None:
        result.tracks.append(track)
    else:
        result.features.append(Feature(kind, coords, properties))


def _coords(value, depth: int, budget: PointBudget):
    if depth == 0:
        if not isinstance(value, list) or len(value) < 2:
            raise GeoError(f"invalid position {str(value)[:60]}")
        numbers = [number(v) for v in value[:3]]
        if numbers[0] is None or numbers[1] is None:
            raise GeoError(f"invalid position {str(value)[:60]}")
        budget.take()
        return tuple(n for n in numbers if n is not None) if len(numbers) == 3 and numbers[2] is not None else (numbers[0], numbers[1])
    if not isinstance(value, list):
        raise GeoError("invalid coordinates (a list was expected)")
    return [_coords(item, depth - 1, budget) for item in value]


def _as_track(kind: str, coords, properties: dict) -> Track | None:
    extra = properties.get("coordinateProperties") if isinstance(properties.get("coordinateProperties"), dict) else {}
    times = extra.get("times", properties.get("coordTimes"))
    marked = properties.get("kind") in ("track", "route")         # written by CarlEgid (a route has no times)
    if kind not in ("LineString", "MultiLineString") or not (isinstance(times, list) or marked):
        return None
    lines = [coords] if kind == "LineString" else coords
    if not isinstance(times, list):
        times = [] if kind == "LineString" else [[] for _ in lines]
    times_per_line = [times] if kind == "LineString" else times
    if len(times_per_line) != len(lines):
        return None
    sensors = {SENSOR_KEYS[key]: value for key, value in extra.items() if key in SENSOR_KEYS and isinstance(value, list)}
    track = Track(name=str(properties.get("name") or ""), kind="route" if properties.get("kind") == "route" else "track",
                  properties={k: v for k, v in properties.items()
                              if k not in ("coordinateProperties", "coordTimes", "kind", "name")})
    for index, (line, line_times) in enumerate(zip(lines, times_per_line)):
        if not isinstance(line_times, list):
            return None
        segment = []
        for i, c in enumerate(line):
            point = TrackPoint(lat=c[1], lon=c[0], ele=c[2] if len(c) > 2 else None,
                               time=parse_time(line_times[i]) if i < len(line_times) and isinstance(line_times[i], str) else None)
            for attribute, values in sensors.items():
                series = values if kind == "LineString" else (values[index] if index < len(values) and isinstance(values[index], list) else [])
                if i < len(series):
                    setattr(point, attribute, number(series[i]))
            segment.append(point)
        track.segments.append(segment)
    return track


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

def _json_coords(coords):
    if isinstance(coords, tuple):
        return [round(v, 8) if isinstance(v, float) else v for v in coords]
    return [_json_coords(c) for c in coords]


def to_geojson_dict(data: GeoData) -> dict:
    features = [{"type": "Feature", "properties": _plain(f.properties),
                 "geometry": {"type": f.kind, "coordinates": _json_coords(f.coords)}} for f in data.features]
    for track in data.tracks:
        segments = [s for s in track.segments if s]
        if not segments:
            continue
        coords = [_json_coords(track_points_as_coords(s)) for s in segments]
        extra: dict = {}
        if any(p.time for s in segments for p in s):
            times = [[iso(p.time) if p.time else None for p in s] for s in segments]
            extra["times"] = times[0] if len(segments) == 1 else times
        for key, attribute in (("heart", "heart_rate"), ("cadence", "cadence"), ("power", "power")):
            if any(getattr(p, attribute) is not None for s in segments for p in s):
                values = [[getattr(p, attribute) for p in s] for s in segments]
                extra[key] = values[0] if len(segments) == 1 else values
        properties = {"name": track.name, **_plain(track.properties)} if track.name else _plain(track.properties)
        properties["kind"] = track.kind
        if extra:
            properties["coordinateProperties"] = extra
        geometry = ({"type": "LineString", "coordinates": coords[0]} if len(coords) == 1
                    else {"type": "MultiLineString", "coordinates": coords})
        features.append({"type": "Feature", "properties": properties, "geometry": geometry})
    collection: dict = {"type": "FeatureCollection"}
    if data.name:
        collection["name"] = data.name
    collection["features"] = features
    return collection


def _plain(properties: dict) -> dict:
    """Properties made JSON-safe (times as ISO text, other objects as strings)."""
    result = {}
    for key, value in properties.items():
        if hasattr(value, "isoformat"):
            value = value.isoformat()
        elif not isinstance(value, (str, int, float, bool, list, dict, type(None))):
            value = str(value)
        result[str(key)] = value
    return result


def write_geojson(data: GeoData) -> bytes:
    if data.planar:
        raise GeoError("GeoJSON needs longitude/latitude: this data is in a projected coordinate system "
                       f"({data.crs or 'unknown'}) and CarlEgid does not reproject")
    return json.dumps(to_geojson_dict(data), ensure_ascii=False, indent=1).encode("utf-8")
