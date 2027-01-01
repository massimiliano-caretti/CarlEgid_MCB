"""
Geometries written as text or as a topology, read through GeoJSON objects (geojson.read_geojson_object) and written
from the GeoJSON form of the data (geojson.to_geojson_dict):

  TopoJSON   .topojson, or a .json whose type is "Topology": every member of "objects" (the geometries of a
             GeometryCollection are features with their properties and id); quantized arcs decoded with the
             "transform" (delta-encoded), a negative index ~i is arc i reversed, the point shared by two joined arcs
             kept once. Written without shared arcs and without quantization (every reader accepts it).
  WKT / EWKT .wkt: geometries one per line or separated by ";", an "SRID=n;" prefix, Z / M / ZM (M dropped),
             EMPTY skipped. Written one geometry per line; attributes have no place in WKT (said in a note).
  CSV / TSV  points from latitude / longitude columns (lat, latitude, lon, lng, longitude, Darwin Core
             decimalLatitude / decimalLongitude, Italian latitudine / longitudine...; x / y or easting / northing
             when there are no others), or geometries from a WKT column (wkt, geometry, geom, the_geom, wkt_geom); the
             other columns are the properties, numbers as numbers; a decimal comma is read with the ";" separator.
             Written with lat / lon for points and a wkt column for every geometry.
"""

from __future__ import annotations

import csv
import io
import json
import re

from engine.formats.geodata.model import MAX_FEATURES, GeoError, number

WKT_KINDS = ("POINT", "LINESTRING", "POLYGON", "MULTIPOINT", "MULTILINESTRING", "MULTIPOLYGON", "GEOMETRYCOLLECTION")
GEOJSON_KIND = {"POINT": "Point", "LINESTRING": "LineString", "POLYGON": "Polygon", "MULTIPOINT": "MultiPoint",
                "MULTILINESTRING": "MultiLineString", "MULTIPOLYGON": "MultiPolygon",
                "GEOMETRYCOLLECTION": "GeometryCollection"}
WKT_COLUMNS = ("wkt", "geometry", "geom", "the_geom", "wkt_geom", "geometria")
COORDINATE_COLUMNS = (
    (("lat", "latitude", "latitudine", "lat_dd", "decimallatitude", "breite", "y_lat"),
     ("lon", "lng", "long", "longitude", "longitudine", "lon_dd", "decimallongitude", "laenge", "länge", "x_lon")),
    (("y",), ("x",)),
    (("northing", "nord"), ("easting", "est")),
)
MAX_NESTING = 32
_TOKEN = re.compile(r"\s*(SRID=\d+|[A-Za-z]+|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|[(),;])", re.ASCII)


# --------------------------------------------------------------------------- #
# TopoJSON
# --------------------------------------------------------------------------- #

def topology_to_geojson(root: dict) -> dict:
    """A FeatureCollection with the objects of a TopoJSON Topology."""
    transform = root.get("transform") if isinstance(root.get("transform"), dict) else None
    try:
        sx, sy = (float(v) for v in transform["scale"]) if transform else (1.0, 1.0)
        tx, ty = (float(v) for v in transform["translate"]) if transform else (0.0, 0.0)
    except (KeyError, TypeError, ValueError) as exc:
        raise GeoError(f"TopoJSON transform without two scale and two translate numbers: {exc}") from exc
    arcs = []
    for raw in root.get("arcs") or []:
        x = y = 0.0
        points = []
        for position in raw if isinstance(raw, list) else []:
            if not isinstance(position, list) or len(position) < 2:
                raise GeoError("TopoJSON arc with a position that is not [x, y]")
            if transform:                                    # quantized: each position is a delta of the last
                x, y = x + float(position[0]), y + float(position[1])
                points.append([x * sx + tx, y * sy + ty, *position[2:]])
            else:
                points.append(list(position))
        arcs.append(points)

    def arc(index) -> list:
        if not isinstance(index, int) or not -len(arcs) <= index < len(arcs):
            raise GeoError(f"TopoJSON arc index {index!r} outside the {len(arcs)} arcs")
        return arcs[index] if index >= 0 else arcs[~index][::-1]

    def line(indices) -> list:
        coords: list = []
        for index in indices if isinstance(indices, list) else []:
            points = arc(index)
            coords.extend(points if not coords else points[1:])      # the joint point once
        return coords

    def point(position) -> list:
        if not isinstance(position, list) or len(position) < 2:
            raise GeoError("TopoJSON point that is not [x, y]")
        if transform:
            return [float(position[0]) * sx + tx, float(position[1]) * sy + ty, *position[2:]]
        return list(position)

    def geometry(item, depth: int = 0) -> dict | None:
        if depth > MAX_NESTING:
            raise GeoError("TopoJSON geometry collections nested too deep")
        kind, parts = item.get("type"), item.get("arcs")
        if kind == "Point":
            return {"type": kind, "coordinates": point(item.get("coordinates"))}
        if kind == "MultiPoint":
            return {"type": kind, "coordinates": [point(p) for p in item.get("coordinates") or []]}
        if kind == "LineString":
            return {"type": kind, "coordinates": line(parts)}
        if kind in ("MultiLineString", "Polygon"):
            return {"type": kind, "coordinates": [line(part) for part in parts or []]}
        if kind == "MultiPolygon":
            return {"type": kind, "coordinates": [[line(ring) for ring in polygon] for polygon in parts or []]}
        if kind == "GeometryCollection":
            members = [geometry(g, depth + 1) for g in item.get("geometries") or [] if isinstance(g, dict)]
            return {"type": kind, "geometries": [g for g in members if g]}
        return None                                          # a null geometry: the feature keeps its properties

    objects = root.get("objects") if isinstance(root.get("objects"), dict) else {}
    features = []
    for name, item in objects.items():
        if not isinstance(item, dict):
            continue
        members = item.get("geometries") if item.get("type") == "GeometryCollection" else [item]
        for member in members or []:
            if not isinstance(member, dict):
                continue
            if len(features) >= MAX_FEATURES:
                raise GeoError(f"too many features (more than {MAX_FEATURES:,})")
            properties = dict(member.get("properties") or {}) if isinstance(member.get("properties"), dict) else {}
            if len(objects) > 1:
                properties.setdefault("layer", name)
            feature = {"type": "Feature", "geometry": geometry(member), "properties": properties}
            if member.get("id") is not None:
                feature["id"] = member["id"]
            features.append(feature)
    return {"type": "FeatureCollection", "name": str(root.get("name") or ""), "features": features}


def write_topojson(collection: dict) -> tuple[bytes, list[str]]:
    """A Topology with one object "data" (every line or ring its own arc, coordinates not quantized)."""
    arcs: list = []

    def new_arc(coords) -> int:
        arcs.append([list(c) for c in coords])
        return len(arcs) - 1

    def topo(geom: dict | None) -> dict:
        if not geom:
            return {"type": None}
        kind, coords = geom.get("type"), geom.get("coordinates")
        if kind in ("Point", "MultiPoint"):
            return {"type": kind, "coordinates": coords}
        if kind == "LineString":
            return {"type": kind, "arcs": [new_arc(coords)]}
        if kind in ("MultiLineString", "Polygon"):
            return {"type": kind, "arcs": [[new_arc(part)] for part in coords]}
        if kind == "MultiPolygon":
            return {"type": kind, "arcs": [[[new_arc(ring)] for ring in polygon] for polygon in coords]}
        return {"type": "GeometryCollection", "geometries": [topo(g) for g in geom.get("geometries") or []]}

    geometries, dropped = [], 0
    for feature in collection.get("features") or []:
        properties = dict(feature.get("properties") or {})
        dropped += int(bool(properties.pop("coordinateProperties", None)))
        item = {**topo(feature.get("geometry")), "properties": properties}
        if feature.get("id") is not None:
            item["id"] = feature["id"]
        geometries.append(item)
    topology = {"type": "Topology", "objects": {"data": {"type": "GeometryCollection", "geometries": geometries}},
                "arcs": arcs}
    notes = [f"TopoJSON keeps no per-point times or sensor values ({dropped} tracks)"] if dropped else []
    return json.dumps(topology, ensure_ascii=False).encode("utf-8"), notes


# --------------------------------------------------------------------------- #
# WKT
# --------------------------------------------------------------------------- #

class _WktReader:
    def __init__(self, text: str):
        self.tokens: list[str] = []
        position = 0
        text = text.rstrip()
        while position < len(text):
            match = _TOKEN.match(text, position)
            if not match:
                raise GeoError(f"WKT: unexpected text at character {position + 1}: {text[position:position + 20]!r}")
            self.tokens.append(match.group(1))
            position = match.end()
        self.at = 0

    def peek(self) -> str:
        return self.tokens[self.at] if self.at < len(self.tokens) else ""

    def take(self, expected: str = "") -> str:
        token = self.peek()
        if not token or (expected and token != expected):
            raise GeoError(f"WKT: expected {expected or 'more text'!r}, found {token or 'the end'!r}")
        self.at += 1
        return token

    def geometries(self) -> list[dict]:
        found = []
        while self.peek():
            if self.peek() == ";":
                self.take()
                continue
            if self.peek().upper().startswith("SRID="):
                self.take()
                continue
            geometry = self.geometry()
            if geometry:
                found.append(geometry)
                if len(found) > MAX_FEATURES:
                    raise GeoError(f"too many WKT geometries (more than {MAX_FEATURES:,})")
        return found

    def geometry(self, depth: int = 0) -> dict | None:
        if depth > MAX_NESTING:
            raise GeoError("WKT geometry collections nested too deep")
        word = self.take().upper()
        base = next((k for k in WKT_KINDS if word in (k, k + "Z", k + "M", k + "ZM")), "")
        if not base:
            raise GeoError(f"WKT: unknown geometry {word!r} (one of {', '.join(WKT_KINDS)})")
        dims = word[len(base):]
        if self.peek().upper() in ("Z", "M", "ZM"):
            dims = self.take().upper()
        if self.peek().upper() == "EMPTY":
            self.take()
            return None
        if base == "GEOMETRYCOLLECTION":
            self.take("(")
            members = [self.geometry(depth + 1)]
            while self.peek() == ",":
                self.take()
                members.append(self.geometry(depth + 1))
            self.take(")")
            return {"type": "GeometryCollection", "geometries": [m for m in members if m]}
        nesting = {"POINT": 0, "LINESTRING": 1, "MULTIPOINT": 1, "POLYGON": 2, "MULTILINESTRING": 2,
                   "MULTIPOLYGON": 3}[base]
        if base == "POINT":
            self.take("(")
            coords = self.position(dims)
            self.take(")")
        else:
            coords = self.nested(nesting, dims, base == "MULTIPOINT")
        return {"type": GEOJSON_KIND[base], "coordinates": coords}

    def nested(self, level: int, dims: str, multipoint: bool) -> list:
        self.take("(")
        items = []
        while True:
            if level == 1:
                bare = not (multipoint and self.peek() == "(")      # MULTIPOINT ((1 2), (3 4)) or (1 2, 3 4)
                if not bare:
                    self.take("(")
                items.append(self.position(dims))
                if not bare:
                    self.take(")")
            else:
                items.append(self.nested(level - 1, dims, False))
            if self.peek() != ",":
                break
            self.take()
        self.take(")")
        return items

    def position(self, dims: str) -> list[float]:
        values = []
        while self.peek() not in ("", ",", ")"):
            value = number(self.take())
            if value is None:
                raise GeoError("WKT: a coordinate is not a number")
            values.append(value)
        if len(values) < 2:
            raise GeoError("WKT: a position needs x and y")
        return values[:2] if dims == "M" else values[:3]      # the measure (M, the 4th of ZM) has no GeoJSON place


def parse_wkt(text: str) -> list[dict]:
    """GeoJSON geometries of a WKT / EWKT text (several separated by new lines or ";")."""
    return _WktReader(text).geometries()


def wkt_to_geojson(raw: bytes) -> dict:
    geometries = parse_wkt(raw.decode("utf-8-sig", errors="replace"))
    if not geometries:
        raise GeoError("no WKT geometry found")
    return {"type": "FeatureCollection",
            "features": [{"type": "Feature", "geometry": g, "properties": {}} for g in geometries]}


def _number_text(value) -> str:
    return f"{float(value):.15g}"


def geometry_to_wkt(geom: dict | None) -> str:
    if not geom:
        return "GEOMETRYCOLLECTION EMPTY"
    kind, coords = geom.get("type"), geom.get("coordinates")

    def position(p) -> str:
        return " ".join(_number_text(v) for v in p[:3])

    def ring(points) -> str:
        return "(" + ", ".join(position(p) for p in points) + ")"

    if kind == "Point":
        return f"POINT ({position(coords)})"
    if kind == "MultiPoint":
        return "MULTIPOINT (" + ", ".join(f"({position(p)})" for p in coords) + ")"
    if kind == "LineString":
        return "LINESTRING " + ring(coords)
    if kind in ("MultiLineString", "Polygon"):
        return ("MULTILINESTRING " if kind == "MultiLineString" else "POLYGON ") + \
            "(" + ", ".join(ring(r) for r in coords) + ")"
    if kind == "MultiPolygon":
        return "MULTIPOLYGON (" + ", ".join("(" + ", ".join(ring(r) for r in p) + ")" for p in coords) + ")"
    return "GEOMETRYCOLLECTION (" + ", ".join(geometry_to_wkt(g) for g in geom.get("geometries") or []) + ")"


def write_wkt(collection: dict) -> tuple[bytes, list[str]]:
    features = collection.get("features") or []
    text = "".join(geometry_to_wkt(f.get("geometry")) + "\n" for f in features)
    with_attributes = sum(1 for f in features if any(k != "coordinateProperties" for k in f.get("properties") or {}))
    notes = [f"WKT keeps the geometries only: the attributes of {with_attributes} features are not written "
             "(CSV keeps them)"] if with_attributes else []
    return text.encode("utf-8"), notes


# --------------------------------------------------------------------------- #
# CSV / TSV
# --------------------------------------------------------------------------- #

def _cell_value(text: str, decimal_comma: bool):
    text = text.strip()
    candidate = text.replace(",", ".") if decimal_comma and re.fullmatch(r"[-+]?\d+,\d+", text) else text
    if re.fullmatch(r"[-+]?\d+", candidate) and len(candidate) < 16:
        return int(candidate)
    if re.fullmatch(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?", candidate):
        value = number(candidate)
        return value if value is not None else text
    return text


def csv_to_geojson(raw: bytes, tab: bool = False) -> tuple[dict, list[str]]:
    """(FeatureCollection, notes) of a table with coordinates or a WKT column."""
    text = raw.decode("utf-8-sig", errors="replace")
    delimiter = "\t" if tab else ","
    if not tab:
        try:
            delimiter = csv.Sniffer().sniff(text[:65536], delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ","
    rows = csv.reader(io.StringIO(text), delimiter=delimiter)
    header = next(rows, None)
    if not header:
        raise GeoError("empty table")
    names = [name.strip() for name in header]
    lowered = [name.lower().replace(" ", "_") for name in names]
    wkt_column = next((i for i, name in enumerate(lowered) if name in WKT_COLUMNS), None)
    lat_column = lon_column = None
    if wkt_column is None:
        for lat_names, lon_names in COORDINATE_COLUMNS:
            lat_column = next((i for i, name in enumerate(lowered) if name in lat_names), None)
            lon_column = next((i for i, name in enumerate(lowered) if name in lon_names), None)
            if lat_column is not None and lon_column is not None:
                break
        else:
            raise GeoError("no latitude / longitude columns (lat / lon, latitude / longitude, x / y...) and no WKT "
                           f"column ({', '.join(WKT_COLUMNS)}) in the header: {', '.join(names[:12])}")
    used = {wkt_column, lat_column, lon_column}
    decimal_comma = delimiter == ";"
    features, skipped = [], 0
    for row in rows:
        if not any(cell.strip() for cell in row):
            continue
        if len(features) >= MAX_FEATURES:
            raise GeoError(f"too many rows (more than {MAX_FEATURES:,})")
        cells = row + [""] * (len(names) - len(row))
        try:
            if wkt_column is not None:
                found = parse_wkt(cells[wkt_column]) if cells[wkt_column].strip() else []
                geometry = found[0] if len(found) == 1 else (
                    {"type": "GeometryCollection", "geometries": found} if found else None)
            else:
                lat = number(cells[lat_column].strip().replace(",", ".") if decimal_comma else cells[lat_column])
                lon = number(cells[lon_column].strip().replace(",", ".") if decimal_comma else cells[lon_column])
                geometry = {"type": "Point", "coordinates": [lon, lat]} if lat is not None and lon is not None \
                    else None
        except GeoError:
            geometry = None
        if geometry is None:
            skipped += 1
            continue
        properties = {names[i]: _cell_value(cells[i], decimal_comma) for i in range(len(names))
                      if i not in used and names[i]}
        features.append({"type": "Feature", "geometry": geometry, "properties": properties})
    if not features:
        raise GeoError("no row with readable coordinates")
    source = names[wkt_column] if wkt_column is not None else f"{names[lat_column]} / {names[lon_column]}"
    notes = [f"table read as {len(features)} features (geometry from {source})"]
    if skipped:
        notes.append(f"{skipped} rows without readable coordinates skipped")
    return {"type": "FeatureCollection", "features": features}, notes


def write_csv(collection: dict) -> tuple[bytes, list[str]]:
    features = collection.get("features") or []
    keys: list[str] = []
    for feature in features:
        for key in feature.get("properties") or {}:
            if key not in keys and key != "coordinateProperties" and key not in ("lat", "lon", "wkt"):
                keys.append(key)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["lat", "lon", "wkt", *keys])
    for feature in features:
        geom = feature.get("geometry") or {}
        properties = feature.get("properties") or {}
        lat = lon = ""
        if geom.get("type") == "Point":
            lon, lat = (_number_text(v) for v in geom["coordinates"][:2])
        writer.writerow([lat, lon, geometry_to_wkt(geom),
                         *[_csv_value(properties.get(key)) for key in keys]])
    timed = sum(1 for f in features if (f.get("properties") or {}).get("coordinateProperties"))
    notes = [f"CSV keeps no per-point times or sensor values ({timed} tracks)"] if timed else []
    return buffer.getvalue().encode("utf-8"), notes


def _csv_value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)
