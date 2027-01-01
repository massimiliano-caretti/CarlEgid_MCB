"""
One entry point per direction for every geographic / sport format, used by the tools, inspect_file and the uploads.

  read_geo(path)                 -> GeoData (format from the suffix: .geojson .gpx .kml .kmz .shp (+ .dbf/.shx/.prj),
                                    .topojson .wkt, a .csv / .tsv with coordinate or WKT columns (textgeo.py), and
                                    the sport files .fit / .tcx of engine/formats/geodata/sport.py)
  write_geo(data, fmt, target)   -> (written files, notes about what the target format cannot hold)
  from_spec(spec)                -> GeoData from what a model writes: GeoJSON, or a simple form with waypoints /
                                    tracks / lines / polygons given as {"lat", "lon"} (latitude FIRST in this form)
  describe(data) / short_description(data)   the texts for the model and for an attachment line
"""

from __future__ import annotations

from pathlib import Path

from engine.formats.geodata import measure
from engine.formats.geodata.model import Feature, GeoData, GeoError, PointBudget, Track, TrackPoint, number

GEO_SUFFIXES = (".geojson", ".gpx", ".kml", ".kmz", ".shp", ".topojson", ".wkt")
TABLE_SUFFIXES = (".csv", ".tsv")       # read as geographic data when asked (a table is not a geographic file)
WRITE_FORMATS = {"geojson": ".geojson", "gpx": ".gpx", "kml": ".kml", "kmz": ".kmz", "shp": ".shp", "tcx": ".tcx",
                 "topojson": ".topojson", "wkt": ".wkt", "csv": ".csv"}
FORMAT_ALIASES = {"json": "geojson", "shapefile": "shp", "esri": "shp", "google earth": "kml", "topo": "topojson",
                  "ewkt": "wkt", "table": "csv"}
MAX_FILE_BYTES = 256 * 1024 * 1024


def is_geo_file(path: Path) -> bool:
    from engine.formats.geodata.sport import is_sport_file

    name = Path(path).name.lower()
    return Path(path).suffix.lower() in GEO_SUFFIXES or name.endswith(".geo.json") or is_sport_file(path)


def normalise_format(name: str) -> str:
    key = str(name or "").strip().lower().lstrip(".")
    key = FORMAT_ALIASES.get(key, key)
    if key not in WRITE_FORMATS:
        raise GeoError(f"unknown target format {name!r}: use one of {', '.join(WRITE_FORMATS)}")
    return key


def read_geo(path: Path, max_bytes: int = MAX_FILE_BYTES, max_points: int | None = None) -> GeoData:
    path = Path(path)
    suffix = path.suffix.lower()
    size = path.stat().st_size
    if size > max_bytes:
        raise GeoError(f"{path.name} is too large ({size:,} bytes; the limit is {max_bytes:,})")
    budget = PointBudget(max_points) if max_points else PointBudget()
    if suffix == ".shp":
        from engine.formats.geodata.shapefile import read_shapefile
        data = read_shapefile(path, budget)
    elif suffix == ".fit":
        from engine.formats.geodata.sport import read_fit_file
        data = read_fit_file(path, budget)
    elif suffix == ".kmz":
        from engine.formats.geodata.kml import read_kmz
        data = read_kmz(path, budget)
    else:
        raw = path.read_bytes()
        if suffix == ".gpx":
            from engine.formats.geodata.gpx import read_gpx
            data = read_gpx(raw, budget)
        elif suffix == ".kml":
            from engine.formats.geodata.kml import read_kml
            data = read_kml(raw, budget)
        elif suffix == ".tcx":
            from engine.formats.geodata.sport import read_tcx
            data = read_tcx(raw, budget)
        elif suffix in (".geojson", ".json", ".topojson"):
            from engine.formats.geodata.geojson import read_geojson
            data = read_geojson(raw, budget)
        elif suffix == ".wkt":
            from engine.formats.geodata.geojson import read_geojson_object
            from engine.formats.geodata.textgeo import wkt_to_geojson
            data = read_geojson_object(wkt_to_geojson(raw), budget, "WKT")
        elif suffix in TABLE_SUFFIXES:
            from engine.formats.geodata.geojson import read_geojson_object
            from engine.formats.geodata.textgeo import csv_to_geojson
            collection, notes = csv_to_geojson(raw, tab=suffix == ".tsv")
            data = read_geojson_object(collection, budget, "CSV" if suffix == ".csv" else "TSV")
            data.notes[:0] = notes
        else:
            raise GeoError(f"not a geographic file: {path.name}")
    if not data.name:
        data.name = path.stem
    return data


def write_geo(data: GeoData, fmt: str, target: Path) -> tuple[list[Path], list[str]]:
    """Writes data as fmt at target (its suffix is set by the format); never overwrites an existing file."""
    fmt = normalise_format(fmt)
    target = Path(target).with_suffix(WRITE_FORMATS[fmt])
    taken = [target.with_name(f"{target.stem}{extra}{suffix}") for suffix in
             ((".shp", ".shx", ".dbf", ".cpg", ".prj") if fmt == "shp" else (target.suffix,))
             for extra in ("", "_points", "_lines", "_polygons") if extra == "" or fmt == "shp"]
    existing = [path.name for path in taken if path.exists()]
    if existing:                                     # never over a file of the user (choose the name with free_stem)
        raise GeoError(f"{', '.join(existing[:3])} already exists: not overwritten")
    target.parent.mkdir(parents=True, exist_ok=True)
    notes: list[str] = []
    if fmt == "shp":
        from engine.formats.geodata.shapefile import write_shapefile
        return write_shapefile(data, target)
    if fmt == "geojson":
        from engine.formats.geodata.geojson import write_geojson
        payload = write_geojson(data)
    elif fmt == "gpx":
        from engine.formats.geodata.gpx import write_gpx
        payload, notes = write_gpx(data)
    elif fmt == "kml":
        from engine.formats.geodata.kml import write_kml
        payload = write_kml(data)
    elif fmt == "tcx":
        from engine.formats.geodata.sport import write_tcx
        payload, notes = write_tcx(data)
    elif fmt in ("topojson", "wkt", "csv"):
        from engine.formats.geodata import textgeo
        from engine.formats.geodata.geojson import to_geojson_dict
        writer = {"topojson": textgeo.write_topojson, "wkt": textgeo.write_wkt, "csv": textgeo.write_csv}[fmt]
        payload, notes = writer(to_geojson_dict(data))
    else:
        from engine.formats.geodata.kml import write_kmz
        payload = write_kmz(data)
    target.write_bytes(payload)
    return [target], notes


def free_stem(folder: Path, stem: str, suffixes: tuple[str, ...]) -> str:
    """stem, or stem_2, stem_3... so that no stem + suffix (nor the _points / _lines / _polygons of shapefiles) exists."""
    from engine.storage.output_names import free_stem as shared_free_stem

    return shared_free_stem(folder, stem, suffixes, extras=("", "_points", "_lines", "_polygons"))


# --------------------------------------------------------------------------- #
# What a model writes
# --------------------------------------------------------------------------- #

def from_spec(spec, max_points: int | None = None) -> GeoData:
    """GeoData from GeoJSON (a dict with "type") or the simple form {name, waypoints, tracks, lines, polygons}."""
    import json

    budget = PointBudget(max_points) if max_points else PointBudget()
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except ValueError as exc:
            raise GeoError(f"data must be a JSON object: {exc}") from exc
    if isinstance(spec, list):
        spec = {"type": "FeatureCollection", "features": spec}
    if not isinstance(spec, dict):
        raise GeoError("data must be a JSON object (GeoJSON, or {waypoints, tracks, lines, polygons})")
    if "type" in spec:
        from engine.formats.geodata.geojson import read_geojson
        return read_geojson(json.dumps(spec).encode("utf-8"), budget)
    data = GeoData(source_format="data", name=str(spec.get("name") or ""))
    errors: list[str] = []
    for index, item in enumerate(_items(spec, "waypoints", "points")):
        point = _spec_point(item, f"waypoints[{index}]", errors, budget)
        if point is not None:
            properties = {k: v for k, v in item.items() if k not in ("lat", "lon", "lng", "ele", "elevation")} \
                if isinstance(item, dict) else {}
            data.features.append(Feature("Point", (point.lon, point.lat, point.ele) if point.ele is not None
                                         else (point.lon, point.lat), properties))
    for index, item in enumerate(_items(spec, "tracks", "routes")):
        name, raw_points, kind = _named(item, "points")
        points = [_spec_point(p, f"tracks[{index}].points[{i}]", errors, budget) for i, p in enumerate(raw_points)]
        points = [p for p in points if p is not None]
        if len(points) < 2:
            errors.append(f"tracks[{index}] needs at least 2 points")
            continue
        data.tracks.append(Track(name=name, kind=kind if kind in ("track", "route") else "track", segments=[points]))
    for index, item in enumerate(_items(spec, "lines")):
        name, raw_points, _ = _named(item, "points")
        points = [_spec_point(p, f"lines[{index}].points[{i}]", errors, budget) for i, p in enumerate(raw_points)]
        coords = [(p.lon, p.lat, p.ele) if p.ele is not None else (p.lon, p.lat) for p in points if p is not None]
        if len(coords) < 2:
            errors.append(f"lines[{index}] needs at least 2 points")
            continue
        data.features.append(Feature("LineString", coords, _extra(item)))
        if name:
            data.features[-1].properties["name"] = name
    for index, item in enumerate(_items(spec, "polygons", "areas")):
        name, raw_points, _ = _named(item, "points")
        points = [_spec_point(p, f"polygons[{index}].points[{i}]", errors, budget) for i, p in enumerate(raw_points)]
        ring = [(p.lon, p.lat) for p in points if p is not None]
        if len(ring) < 3:
            errors.append(f"polygons[{index}] needs at least 3 points")
            continue
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        if measure.signed_area(ring) < 0:
            ring.reverse()
        data.features.append(Feature("Polygon", [ring], _extra(item)))
        if name:
            data.features[-1].properties["name"] = name
    if errors:
        raise GeoError("; ".join(errors[:12]))
    if not data.features and not data.tracks:
        raise GeoError("no geometries: give waypoints, tracks, lines or polygons (or GeoJSON)")
    return data


def _items(spec: dict, *keys: str) -> list:
    for key in keys:
        value = spec.get(key)
        if isinstance(value, list):
            return value
    return []


def _named(item, key: str) -> tuple[str, list, str]:
    if isinstance(item, dict):
        return str(item.get("name") or ""), item.get(key) if isinstance(item.get(key), list) else [], str(item.get("kind") or "track")
    return "", item if isinstance(item, list) else [], "track"


def _extra(item) -> dict:
    return {k: v for k, v in item.items() if k not in ("points", "name")} if isinstance(item, dict) else {}


def _spec_point(item, where: str, errors: list[str], budget: PointBudget) -> TrackPoint | None:
    if isinstance(item, dict):
        lat, lon = number(item.get("lat", item.get("latitude"))), number(item.get("lon", item.get("lng", item.get("longitude"))))
        ele = number(item.get("ele", item.get("elevation", item.get("alt"))))
        time = measure.parse_time(str(item["time"])) if item.get("time") else None
    elif isinstance(item, (list, tuple)) and len(item) >= 2:
        lat, lon = number(item[0]), number(item[1])
        ele = number(item[2]) if len(item) > 2 else None
        time = measure.parse_time(str(item[3])) if len(item) > 3 and item[3] else None
    else:
        errors.append(f"{where}: a point is {{\"lat\", \"lon\"}} or [lat, lon]")
        return None
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        errors.append(f"{where}: latitude must be -90..90 and longitude -180..180")
        return None
    budget.take()
    return TrackPoint(lat=lat, lon=lon, ele=ele, time=time)


# --------------------------------------------------------------------------- #
# Descriptions
# --------------------------------------------------------------------------- #

def _kind_counts(data: GeoData) -> str:
    counts: dict[str, int] = {}
    for feature in data.features:
        counts[feature.kind] = counts.get(feature.kind, 0) + 1
    parts = [f"{n} {kind}" for kind, n in counts.items()]
    if data.tracks:
        tracks = sum(1 for t in data.tracks if t.kind == "track")
        routes = len(data.tracks) - tracks
        if tracks:
            parts.append(f"{tracks} track{'s' if tracks != 1 else ''}")
        if routes:
            parts.append(f"{routes} route{'s' if routes != 1 else ''}")
    return ", ".join(parts) or "no geometries"


def _bbox_text(data: GeoData) -> str:
    box = measure.bbox(data)
    if box is None:
        return "Bounding box: none (no coordinates)"
    x0, y0, x1, y1 = box
    if data.planar:
        return f"Bounding box: x {x0:g} to {x1:g}, y {y0:g} to {y1:g} ({x1 - x0:g} x {y1 - y0:g} units)"
    width = measure.haversine_m((y0 + y1) / 2, x0, (y0 + y1) / 2, x1)
    height = measure.haversine_m(y0, x0, y1, x0)
    return (f"Bounding box: longitude {measure.fmt_coord(x0)} to {measure.fmt_coord(x1)}, latitude "
            f"{measure.fmt_coord(y0)} to {measure.fmt_coord(y1)} (about {measure.fmt_distance(width)} x "
            f"{measure.fmt_distance(height)})")


def track_line(track: Track) -> str:
    stats = measure.track_stats(track)
    parts = [f"{len(track.segments)} segment{'s' if len(track.segments) != 1 else ''}", f"{stats.points} points",
             measure.fmt_distance(stats.length_m)]
    if stats.gain_m is not None:
        parts.append(f"elevation gain {stats.gain_m:.0f} m, loss {stats.loss_m:.0f} m, "
                     f"{stats.min_ele:.0f}-{stats.max_ele:.0f} m")
    if stats.duration_s is not None:
        parts.append(f"from {measure.iso(stats.start)} to {measure.iso(stats.end)}, duration "
                     f"{measure.fmt_duration(stats.duration_s)}, moving {measure.fmt_duration(stats.moving_s)}")
        if stats.moving_s:
            parts.append(f"average moving speed {stats.length_m / stats.moving_s * 3.6:.1f} km/h")
    label = f'"{track.name}"' if track.name else "(no name)"
    return f"- {label} ({track.kind}): " + ", ".join(parts)


def _feature_line(feature: Feature, planar: bool) -> str:
    label = f' "{feature.name}"' if feature.name else ""
    if feature.kind == "Point":
        c = feature.coords
        where = (f"x {c[0]:g}, y {c[1]:g}" if planar else
                 f"lat {measure.fmt_coord(c[1])}, lon {measure.fmt_coord(c[0])}") + (f", ele {c[2]:g} m" if len(c) > 2 else "")
        text = f"- Point{label} at {where}"
    elif feature.kind in ("Polygon", "MultiPolygon"):
        area = measure.feature_area(feature, planar)
        area_text = f"{area:,.0f} square units" if planar else (f"{area / 1e6:.3f} km²" if area >= 1e5 else f"{area:,.0f} m²")
        text = f"- {feature.kind}{label}: area {area_text}, perimeter " + (
            f"{measure.feature_length(feature, planar):,.1f} units" if planar else measure.fmt_distance(measure.feature_length(feature)))
    elif feature.kind in ("LineString", "MultiLineString"):
        length = measure.feature_length(feature, planar)
        text = f"- {feature.kind}{label}: {sum(1 for _ in _coords(feature))} points, " + (
            f"{length:,.1f} units" if planar else measure.fmt_distance(length))
        zs = [c[2] for c in _coords(feature) if len(c) > 2]
        if zs:
            lines = [feature.coords] if feature.kind == "LineString" else feature.coords
            gain = sum(measure.climbs(c[2] if len(c) > 2 else None for c in line)[0] for line in lines)
            text += f", elevation gain {gain:.0f} m"
    else:
        text = f"- {feature.kind}{label}: {len(feature.coords)} points"
    extra = {k: v for k, v in feature.properties.items() if k not in ("name", "Name", "NAME") and v not in (None, "")}
    if extra:
        shown = ", ".join(f"{k}={str(v)[:40]}" for k, v in list(extra.items())[:6])
        text += f" [{shown}{', ...' if len(extra) > 6 else ''}]"
    return text


def _coords(feature: Feature):
    from engine.formats.geodata.model import iter_coords

    return iter_coords(feature.coords)


def describe(data: GeoData, max_listed: int = 40, file_name: str = "") -> str:
    lines = [f"{data.source_format} file {file_name or data.name}: {_kind_counts(data)}, {data.point_count():,} coordinates."]
    if data.name and file_name and data.name != Path(file_name).stem:
        lines.append(f"Name: {data.name}")
    if data.planar:
        lines.append(f"Coordinate system: projected ({data.crs or 'unknown'}); lengths and areas in its units.")
    else:
        lines.append(f"Coordinate system: {data.crs or 'WGS84'} longitude/latitude (lengths by haversine).")
    lines.append(_bbox_text(data))
    if data.activity is not None:
        from engine.formats.geodata.sport import describe_activity
        lines.append(describe_activity(data))
    if data.tracks:
        lines.append("Tracks and routes:")
        lines += [track_line(t) for t in data.tracks[:max_listed]]
        if len(data.tracks) > max_listed:
            lines.append(f"... and {len(data.tracks) - max_listed} more")
    lengths = [measure.feature_length(f, data.planar) for f in data.features if f.kind in ("LineString", "MultiLineString")]
    if lengths:
        total = sum(lengths)
        lines.append(f"Lines: {len(lengths)}, total length " + (f"{total:,.1f} units" if data.planar else measure.fmt_distance(total)))
    if data.features:
        keys: list[str] = []
        for feature in data.features:
            keys += [k for k in feature.properties if k not in keys]
        if keys:
            lines.append("Attributes: " + ", ".join(str(k) for k in keys[:40]) + (" ..." if len(keys) > 40 else ""))
        lines.append(f"Features{' (first ' + str(max_listed) + ')' if len(data.features) > max_listed else ''}:")
        lines += [_feature_line(f, data.planar) for f in data.features[:max_listed]]
    if data.notes:
        lines.append("Notes: " + "; ".join(data.notes))
    return "\n".join(lines)


def short_description(data: GeoData) -> str:
    """One line for an attachment: format, contents, total length, duration, area covered."""
    parts = [f"{data.source_format} file: {_kind_counts(data)}"]
    if data.activity is not None:
        from engine.formats.geodata.sport import summary
        facts = summary(data)
        parts.append(f"{facts.get('sport') or 'activity'} {measure.fmt_distance(facts.get('distance_m'))} in "
                     f"{measure.fmt_duration(facts.get('timer_s') or facts.get('elapsed_s'))}")
    elif data.tracks:
        length = sum(measure.track_stats(t).length_m for t in data.tracks)
        durations = [measure.track_stats(t).duration_s for t in data.tracks]
        parts.append(f"tracks {measure.fmt_distance(length)}"
                     + (f", {measure.fmt_duration(sum(d for d in durations if d))}" if any(durations) else ""))
    box = measure.bbox(data)
    if box is not None and not data.planar:
        parts.append(f"around lat {(box[1] + box[3]) / 2:.4f}, lon {(box[0] + box[2]) / 2:.4f}")
    return ", ".join(parts)
