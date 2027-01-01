"""
KML 2.2 and KMZ (a zip with doc.kml, or the first .kml inside, opened within the archive limits of
engine/knowledge/format_safety.SafeZip).

Read: every Placemark in any Folder / Document with its name, description and ExtendedData (Data and SchemaData);
geometries Point, LineString, LinearRing, Polygon (outer + inner boundaries), MultiGeometry, and the time-stamped
gx:Track / gx:MultiTrack (read as tracks). Styles, overlays and network links are ignored (network links are never
fetched). Write: a Document with one Placemark per feature, tracks with times as gx:Track (Google Earth shows the
time slider), without times as LineString.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from engine.formats.geodata.measure import fmt_coord, iso, parse_time
from engine.formats.geodata.model import Feature, GeoData, GeoError, PointBudget, Track, TrackPoint, number
from engine.formats.geodata.xmlutil import child, children, descendants, local, parse, path_text, tag, text_of

MAX_KML_BYTES = 256 * 1024 * 1024


def read_kmz(path: Path, budget: PointBudget | None = None) -> GeoData:
    from engine.formats.common.safety import SafeZip, UnsafeDocument

    try:
        with SafeZip(path) as archive:
            names = archive.namelist()
            inner = archive.find("doc.kml") or next((n for n in names if n.lower().endswith(".kml")), None)
            if inner is None:
                raise GeoError("KMZ without a .kml document inside")
            data = archive.read(inner, MAX_KML_BYTES)
    except UnsafeDocument as exc:
        raise GeoError(f"KMZ refused: {exc}") from exc
    except zipfile.BadZipFile as exc:
        raise GeoError(f"KMZ is not a valid zip: {exc}") from exc
    result = read_kml(data, budget)
    result.source_format = "KMZ"
    return result


def read_kml(data: bytes, budget: PointBudget | None = None) -> GeoData:
    budget = budget or PointBudget()
    root = parse(data, "KML")
    if local(root.tag) != "kml":
        raise GeoError(f"not a KML file (root element <{local(root.tag)}>)")
    document = child(root, "Document")
    if document is None:
        document = child(root, "Folder")
    result = GeoData(source_format="KML", name=text_of(document, "name") if document is not None else "")
    for placemark in descendants(root, "Placemark"):
        properties = _properties(placemark)
        for geometry in [g for g in placemark if local(g.tag) in GEOMETRY_TAGS]:
            _geometry(result, geometry, properties, budget)
    return result


GEOMETRY_TAGS = {"Point", "LineString", "LinearRing", "Polygon", "MultiGeometry", "Track", "MultiTrack"}


def _properties(placemark) -> dict:
    properties = {key: text_of(placemark, key) for key in ("name", "description") if text_of(placemark, key)}
    extended = child(placemark, "ExtendedData")
    if extended is not None:
        for data in descendants(extended, "Data"):
            if data.get("name"):
                properties[data.get("name")] = text_of(data, "value")
        for simple in descendants(extended, "SimpleData"):
            if simple.get("name"):
                properties[simple.get("name")] = (simple.text or "").strip()
    when = path_text(placemark, "TimeStamp", "when")
    if when:
        properties["time"] = when
    return properties


def _parse_coordinates(text: str, budget: PointBudget) -> list[tuple]:
    result = []
    for chunk in text.split():
        values = [number(v) for v in chunk.split(",")]
        if len(values) < 2 or values[0] is None or values[1] is None:
            raise GeoError(f"invalid KML coordinate {chunk[:40]!r}")
        budget.take()
        result.append((values[0], values[1], values[2]) if len(values) > 2 and values[2] is not None else (values[0], values[1]))
    return result


def _coords_of(element, budget: PointBudget) -> list[tuple]:
    return _parse_coordinates(text_of(element, "coordinates"), budget)


MAX_NESTING = 32                    # MultiGeometry inside MultiGeometry (a hostile file cannot overflow the stack)


def _geometry(result: GeoData, element, properties: dict, budget: PointBudget, depth: int = 0) -> None:
    kind = local(element.tag)
    if kind == "Point":
        coords = _coords_of(element, budget)
        if coords:
            result.features.append(Feature("Point", coords[0], dict(properties)))
    elif kind in ("LineString", "LinearRing"):
        result.features.append(Feature("LineString", _coords_of(element, budget), dict(properties)))
    elif kind == "Polygon":
        rings = []
        for boundary_name in ("outerBoundaryIs", "innerBoundaryIs"):
            for boundary in children(element, boundary_name):
                ring = child(boundary, "LinearRing")
                if ring is not None:
                    rings.append(_coords_of(ring, budget))
        if rings:
            result.features.append(Feature("Polygon", rings, dict(properties)))
    elif kind == "MultiGeometry":
        if depth >= MAX_NESTING:
            raise GeoError(f"MultiGeometry nested more than {MAX_NESTING} levels")
        for inner in element:
            if local(inner.tag) in GEOMETRY_TAGS:
                _geometry(result, inner, properties, budget, depth + 1)
    elif kind == "Track":
        result.tracks.append(Track(name=str(properties.get("name") or ""), segments=[_gx_track(element, budget)],
                                   properties={k: v for k, v in properties.items() if k != "name"}))
    elif kind == "MultiTrack":
        segments = [_gx_track(inner, budget) for inner in children(element, "Track")]
        result.tracks.append(Track(name=str(properties.get("name") or ""), segments=segments,
                                   properties={k: v for k, v in properties.items() if k != "name"}))


def _gx_track(element, budget: PointBudget) -> list[TrackPoint]:
    times = [parse_time(w.text) for w in children(element, "when")]
    points = []
    for index, coord in enumerate(children(element, "coord")):
        values = [number(v) for v in (coord.text or "").split()]
        if len(values) < 2 or values[0] is None or values[1] is None:
            raise GeoError(f"invalid gx:coord {(coord.text or '')[:40]!r}")
        budget.take()
        points.append(TrackPoint(lat=values[1], lon=values[0], ele=values[2] if len(values) > 2 else None,
                                 time=times[index] if index < len(times) else None))
    return points


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

def _coord_text(coords) -> str:
    return " ".join(",".join(fmt_coord(v) for v in c) for c in coords)


def _geometry_xml(kind: str, coords) -> str:
    if kind == "Point":
        return f"<Point><coordinates>{_coord_text([coords])}</coordinates></Point>"
    if kind == "LineString":
        return f"<LineString><tessellate>1</tessellate><coordinates>{_coord_text(coords)}</coordinates></LineString>"
    if kind == "Polygon":
        rings = [f"<{name}><LinearRing><coordinates>{_coord_text(ring)}</coordinates></LinearRing></{name}>"
                 for name, ring in zip(["outerBoundaryIs"] + ["innerBoundaryIs"] * (len(coords) - 1), coords)]
        return "<Polygon>" + "".join(rings) + "</Polygon>"
    single = {"MultiPoint": "Point", "MultiLineString": "LineString", "MultiPolygon": "Polygon"}[kind]
    return "<MultiGeometry>" + "".join(_geometry_xml(single, part) for part in coords) + "</MultiGeometry>"


def _extended(properties: dict, skip=("name", "description")) -> str:
    items = [(k, v) for k, v in properties.items() if k not in skip and v is not None and not isinstance(v, (dict, list))]
    if not items:
        return ""
    return "<ExtendedData>" + "".join(f'<Data name="{_attr(k)}">{tag("value", v.isoformat() if hasattr(v, "isoformat") else v)}</Data>'
                                      for k, v in items) + "</ExtendedData>"


def _attr(text) -> str:
    from xml.sax.saxutils import escape

    return escape(str(text), {'"': "&quot;"})


def _placemark(name: str, properties: dict, geometry: str) -> str:
    head = (tag("name", name) if name else "") + (tag("description", properties["description"])
                                                  if properties.get("description") else "")
    return f"  <Placemark>{head}{_extended(properties)}{geometry}</Placemark>\n"


def write_kml(data: GeoData) -> bytes:
    if data.planar:
        raise GeoError("KML needs longitude/latitude: this data is in a projected coordinate system "
                       f"({data.crs or 'unknown'}) and CarlEgid does not reproject")
    parts = ['<?xml version="1.0" encoding="UTF-8"?>\n'
             '<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:gx="http://www.google.com/kml/ext/2.2">\n<Document>'
             + (tag("name", data.name) if data.name else "") + "\n"]
    for feature in data.features:
        parts.append(_placemark(feature.name, feature.properties, _geometry_xml(feature.kind, feature.coords)))
    for track in data.tracks:
        segments = [s for s in track.segments if s]
        if not segments:
            continue
        if all(p.time for s in segments for p in s):
            tracks = []
            for segment in segments:
                whens = "".join(tag("when", iso(p.time)) for p in segment)
                coords = "".join(tag("gx:coord", " ".join(fmt_coord(v) for v in ((p.lon, p.lat, p.ele) if p.ele is not None
                                                                                  else (p.lon, p.lat))))
                                 for p in segment)
                tracks.append(f"<gx:Track>{whens}{coords}</gx:Track>")
            geometry = tracks[0] if len(tracks) == 1 else "<gx:MultiTrack>" + "".join(tracks) + "</gx:MultiTrack>"
        else:
            lines = [[(p.lon, p.lat, p.ele) if p.ele is not None else (p.lon, p.lat) for p in s] for s in segments]
            geometry = _geometry_xml("LineString", lines[0]) if len(lines) == 1 else _geometry_xml("MultiLineString", lines)
        parts.append(_placemark(track.name, track.properties, geometry))
    parts.append("</Document>\n</kml>\n")
    return "".join(parts).encode("utf-8")


def write_kmz(data: GeoData) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("doc.kml", write_kml(data))
    return buffer.getvalue()
