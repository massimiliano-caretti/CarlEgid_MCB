"""
GPX 1.0 / 1.1: waypoints (Point features), routes and tracks (Track, kind "route" / "track") with elevation, time and
the sensor values of the Garmin TrackPointExtension (hr, cad, atemp) and power (PowerInWatts or a plain <power>).

The writer emits GPX 1.1 with the Garmin TrackPointExtension v1 for heart rate / cadence / temperature and the Garmin
PowerExtension for power, which Strava, Garmin Connect, GPXSee and QGIS read. GPX has no polygons: they are written
as closed tracks, and the result notes say so.
"""

from __future__ import annotations

from engine.formats.geodata.measure import fmt_coord, iso, parse_time
from engine.formats.geodata.model import Feature, GeoData, GeoError, PointBudget, Track, TrackPoint, number
from engine.formats.geodata.xmlutil import child, children, escape, local, parse, quoteattr, tag, text_of

EXTENSION_FIELDS = {"hr": "heart_rate", "heartrate": "heart_rate", "heart_rate": "heart_rate", "cad": "cadence",
                    "cadence": "cadence", "power": "power", "powerinwatts": "power", "watts": "power",
                    "atemp": "temperature", "temp": "temperature", "speed": "speed"}


def read_gpx(data: bytes, budget: PointBudget | None = None) -> GeoData:
    budget = budget or PointBudget()
    root = parse(data, "GPX")
    if local(root.tag) != "gpx":
        raise GeoError(f"not a GPX file (root element <{local(root.tag)}>)")
    metadata = child(root, "metadata")
    result = GeoData(source_format=f"GPX {root.get('version') or ''}".strip(),
                     name=text_of(metadata, "name") if metadata is not None else text_of(root, "name"))
    creator = root.get("creator")
    if creator:
        result.notes.append(f"created by {creator}")
    for wpt in children(root, "wpt"):
        point = _point(wpt, budget)
        properties = {key: text_of(wpt, key) for key in ("name", "desc", "cmt", "sym", "type") if text_of(wpt, key)}
        if point.time:
            properties["time"] = point.time
        coords = (point.lon, point.lat, point.ele) if point.ele is not None else (point.lon, point.lat)
        result.features.append(Feature("Point", coords, properties))
    for rte in children(root, "rte"):
        track = Track(name=text_of(rte, "name"), kind="route", properties=_meta(rte))
        track.segments.append([_point(p, budget) for p in children(rte, "rtept")])
        result.tracks.append(track)
    for trk in children(root, "trk"):
        track = Track(name=text_of(trk, "name"), properties=_meta(trk))
        for seg in children(trk, "trkseg"):
            track.segments.append([_point(p, budget) for p in children(seg, "trkpt")])
        result.tracks.append(track)
    return result


def _meta(element) -> dict:
    return {key: text_of(element, key) for key in ("desc", "cmt", "type", "src") if text_of(element, key)}


def _point(element, budget: PointBudget) -> TrackPoint:
    lat, lon = number(element.get("lat")), number(element.get("lon"))
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise GeoError(f"invalid GPX point lat={element.get('lat')!r} lon={element.get('lon')!r}")
    budget.take()
    point = TrackPoint(lat=lat, lon=lon, ele=number(text_of(element, "ele")) if text_of(element, "ele") else None,
                       time=parse_time(text_of(element, "time")))
    extensions = child(element, "extensions")
    if extensions is not None:
        for item in extensions.iter():
            attribute = EXTENSION_FIELDS.get(local(item.tag).lower())
            if attribute and item.text and getattr(point, attribute) is None:
                setattr(point, attribute, number(item.text))
    return point


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

HEADER = ('<?xml version="1.0" encoding="UTF-8"?>\n'
          '<gpx version="1.1" creator="CarlEgid" xmlns="http://www.topografix.com/GPX/1/1" '
          'xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1" '
          'xmlns:gpxpx="http://www.garmin.com/xmlschemas/PowerExtension/v1" '
          'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
          'xsi:schemaLocation="http://www.topografix.com/GPX/1/1 http://www.topografix.com/GPX/1/1/gpx.xsd">\n')


def _pt(name: str, point: TrackPoint, indent: str, extra: str = "") -> str:
    """One wpt / rtept / trkpt; extra = name / desc / sym / type elements (they come between time and extensions)."""
    inner = []
    if point.ele is not None:
        inner.append(tag("ele", f"{point.ele:.2f}".rstrip("0").rstrip(".")))
    if point.time is not None:
        inner.append(tag("time", iso(point.time)))
    if extra:
        inner.append(extra)
    tpx = []
    if point.temperature is not None:
        tpx.append(tag("gpxtpx:atemp", f"{point.temperature:g}"))
    if point.heart_rate is not None:
        tpx.append(tag("gpxtpx:hr", int(round(point.heart_rate))))
    if point.cadence is not None:
        tpx.append(tag("gpxtpx:cad", int(round(point.cadence))))
    extensions = []
    if tpx:
        extensions.append("<gpxtpx:TrackPointExtension>" + "".join(tpx) + "</gpxtpx:TrackPointExtension>")
    if point.power is not None:
        extensions.append(tag("gpxpx:PowerInWatts", int(round(point.power))))
    if extensions:
        inner.append("<extensions>" + "".join(extensions) + "</extensions>")
    return f'{indent}<{name} lat="{fmt_coord(point.lat)}" lon="{fmt_coord(point.lon)}">{"".join(inner)}</{name}>\n'


def _coord_point(c) -> TrackPoint:
    return TrackPoint(lat=c[1], lon=c[0], ele=c[2] if len(c) > 2 else None)


def write_gpx(data: GeoData) -> tuple[bytes, list[str]]:
    """GPX 1.1 bytes and the notes about what GPX cannot hold."""
    if data.planar:
        raise GeoError("GPX needs longitude/latitude: this data is in a projected coordinate system "
                       f"({data.crs or 'unknown'}) and CarlEgid does not reproject")
    notes: list[str] = []
    parts = [HEADER]
    if data.name:
        parts.append(f"  <metadata>{tag('name', data.name)}</metadata>\n")
    lines: list[Track] = []
    polygons = 0
    for feature in data.features:
        name = feature.name
        if feature.kind in ("Point", "MultiPoint"):
            for c in ([feature.coords] if feature.kind == "Point" else feature.coords):
                point = _coord_point(c)
                point.time = feature.properties.get("time") if hasattr(feature.properties.get("time"), "isoformat") else None
                extra = (tag("name", name) if name else "") + "".join(
                    tag(key, feature.properties[key]) for key in ("desc", "sym", "type")
                    if feature.properties.get(key) not in (None, ""))
                parts.append(_pt("wpt", point, "  ", extra))
        elif feature.kind in ("LineString", "MultiLineString"):
            lines_coords = [feature.coords] if feature.kind == "LineString" else feature.coords
            lines.append(Track(name=name, segments=[[_coord_point(c) for c in line] for line in lines_coords]))
        else:
            polygons += 1
            rings = [feature.coords] if feature.kind == "Polygon" else feature.coords
            lines.append(Track(name=name, segments=[[_coord_point(c) for c in polygon[0]] for polygon in rings if polygon]))
    if polygons:
        notes.append(f"{polygons} polygon(s) written as closed tracks (GPX has no polygons; holes dropped)")
    for track in data.tracks:
        if track.kind == "route":
            parts.append("  <rte>" + (tag("name", track.name) if track.name else "") + "\n")
            parts.extend(_pt("rtept", p, "    ") for p in track.points)
            parts.append("  </rte>\n")
        else:
            lines.append(track)
    for track in lines:
        parts.append("  <trk>" + (tag("name", track.name) if track.name else "")
                     + (tag("type", track.properties["type"]) if track.properties.get("type") else "") + "\n")
        for segment in track.segments:
            parts.append("    <trkseg>\n")
            parts.extend(_pt("trkpt", p, "      ") for p in segment)
            parts.append("    </trkseg>\n")
        parts.append("  </trk>\n")
    parts.append("</gpx>\n")
    return "".join(parts).encode("utf-8"), notes


__all__ = ["read_gpx", "write_gpx", "escape", "quoteattr"]
