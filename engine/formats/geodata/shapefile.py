"""
ESRI Shapefile (pure Python, struct only): the .shp geometries, the .shx index, the .dbf attribute table (dBase III),
the .prj coordinate system (WKT) and the .cpg code page.

Read: shape types Null, Point, MultiPoint, PolyLine, Polygon and their Z and M variants (M values ignored; MultiPatch
skipped with a note); polygon rings grouped by orientation (clockwise = outer ring, counter-clockwise = hole of the
preceding outer ring, as the specification says) and returned in GeoJSON order (outer counter-clockwise); the .dbf
row of each record as its properties (C / N / F / L / D fields, deleted rows skipped, text decoded with the .cpg code
page, else UTF-8, else cp1252). A .prj with PROJCS (or coordinates outside the longitude / latitude range) marks the
data as planar: lengths and areas are then measured in the projection's units, and the formats that need longitude /
latitude refuse it (CarlEgid does not reproject).

Write: one shapefile per geometry family (points, lines, polygons: a shapefile holds a single shape type; with more
than one family the files get _points / _lines / _polygons suffixes), Z variants when any coordinate has an elevation,
outer rings clockwise, the .shx, a .dbf with typed fields (names cut to 10 characters, made unique), a WGS84 .prj and
a UTF-8 .cpg.
"""

from __future__ import annotations

import struct
from datetime import date
from pathlib import Path

from engine.formats.geodata.measure import signed_area, track_points_as_coords
from engine.formats.geodata.model import Feature, GeoData, GeoError, PointBudget, iter_coords
from engine.formats.common.budget import check_size

MAX_SHP_BYTES = 1024 * 1024 * 1024
SHAPE_NAMES = {0: "Null", 1: "Point", 3: "PolyLine", 5: "Polygon", 8: "MultiPoint", 11: "PointZ", 13: "PolyLineZ",
               15: "PolygonZ", 18: "MultiPointZ", 21: "PointM", 23: "PolyLineM", 25: "PolygonM", 28: "MultiPointM",
               31: "MultiPatch"}
WGS84_PRJ = ('GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",SPHEROID["WGS_1984",6378137.0,298.257223563]],'
             'PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]]')


def sibling(path: Path, suffix: str) -> Path | None:
    """The file next to path with the given suffix, in either case (.dbf / .DBF)."""
    for candidate in (path.with_suffix(suffix), path.with_suffix(suffix.upper())):
        if candidate.is_file():
            return candidate
    return None


def read_shapefile(path: Path, budget: PointBudget | None = None) -> GeoData:
    budget = budget or PointBudget()
    path = Path(path)
    shp = path if path.suffix.lower() == ".shp" else sibling(path, ".shp")
    if shp is None:
        raise GeoError(f"no .shp file next to {path.name} (a shapefile needs its .shp)")
    check_size(shp, MAX_SHP_BYTES, GeoError, "{name} is too large ({size:,} bytes)")
    data = shp.read_bytes()
    result = GeoData(source_format="Shapefile", name=shp.stem)
    geometries, shape_type = _read_shp(data, budget, result.notes)
    result.source_format = f"Shapefile ({SHAPE_NAMES.get(shape_type, shape_type)})"
    if sibling(shp, ".shx") is None:
        result.notes.append("the .shx index is missing (the .shp was read sequentially)")
    rows: list[dict | None] = []
    dbf = sibling(shp, ".dbf")
    if dbf is not None:
        cpg = sibling(shp, ".cpg")
        encoding = cpg.read_text(errors="replace").strip() if cpg is not None else ""
        rows = read_dbf(dbf.read_bytes(), encoding)
        if len(rows) != len(geometries):
            result.notes.append(f"the .dbf has {len(rows)} rows for {len(geometries)} shapes")
    else:
        result.notes.append("no .dbf attribute table")
    prj = sibling(shp, ".prj")
    if prj is not None:
        wkt = prj.read_text(errors="replace").strip()
        result.crs, result.crs_wkt = _wkt_name(wkt), wkt
        result.planar = wkt.upper().startswith("PROJCS")
    for index, geometry in enumerate(geometries):
        row = rows[index] if index < len(rows) else {}
        if row is None or geometry is None:                # deleted row or null shape
            continue
        result.features.append(Feature(geometry[0], geometry[1], row))
    if prj is None:
        outside = any(abs(c[0]) > 180 or abs(c[1]) > 90 for f in result.features for c in iter_coords(f.coords))
        if outside:
            result.planar = True
            result.notes.append("no .prj and coordinates outside longitude/latitude: treated as planar (unknown units)")
        else:
            result.notes.append("no .prj: coordinates assumed to be longitude/latitude (WGS84)")
    return result


def _wkt_name(wkt: str) -> str:
    start = wkt.find('"')
    end = wkt.find('"', start + 1)
    return wkt[start + 1:end] if 0 <= start < end else wkt[:60]


def _read_shp(data: bytes, budget: PointBudget, notes: list[str]) -> tuple[list, int]:
    if len(data) < 100 or struct.unpack(">i", data[:4])[0] != 9994:
        raise GeoError("not a shapefile (.shp header missing)")
    shape_type = struct.unpack("<i", data[32:36])[0]
    if shape_type not in SHAPE_NAMES:
        raise GeoError(f"unknown shape type {shape_type}")
    geometries: list = []
    offset = 100
    skipped_patches = 0
    while offset + 8 <= len(data):
        _number, words = struct.unpack(">ii", data[offset:offset + 8])
        start, end = offset + 8, offset + 8 + 2 * words
        if words < 2 or end > len(data):
            notes.append(f"the .shp ends with a damaged record at byte {offset}")
            break
        content = data[start:end]
        kind = struct.unpack("<i", content[:4])[0]
        try:
            if kind == 31:
                skipped_patches += 1
                geometries.append(None)
            else:
                geometries.append(_shape(kind, content, budget))
        except struct.error as exc:
            raise GeoError(f"damaged shape record at byte {offset}: {exc}") from exc
        offset = end
    if skipped_patches:
        notes.append(f"{skipped_patches} MultiPatch shapes skipped (3D surfaces are not read)")
    return geometries, shape_type


def _shape(kind: int, content: bytes, budget: PointBudget):
    if kind not in SHAPE_NAMES:
        raise GeoError(f"unknown shape type {kind} in a record")
    base = kind % 10 if kind else 0
    has_z = 10 < kind < 20
    if base == 0:
        return None
    if base == 1:                                   # Point, PointZ, PointM
        x, y = struct.unpack("<2d", content[4:20])
        budget.take()
        if has_z:
            return "Point", (x, y, struct.unpack("<d", content[20:28])[0])
        return "Point", (x, y)
    if base == 8:                                   # MultiPoint
        count = struct.unpack("<i", content[36:40])[0]
        _check_count(count, len(content))
        budget.take(count)
        xy = struct.unpack(f"<{2 * count}d", content[40:40 + 16 * count])
        points = [(xy[2 * i], xy[2 * i + 1]) for i in range(count)]
        if has_z:
            zs = struct.unpack(f"<{count}d", content[40 + 16 * count + 16:40 + 16 * count + 16 + 8 * count])
            points = [(p[0], p[1], z) for p, z in zip(points, zs)]
        return "MultiPoint", points
    # PolyLine (3) / Polygon (5) and their Z / M variants
    parts_count, count = struct.unpack("<2i", content[36:44])
    _check_count(count, len(content))
    _check_count(parts_count, len(content))
    budget.take(count)
    parts = list(struct.unpack(f"<{parts_count}i", content[44:44 + 4 * parts_count]))
    at = 44 + 4 * parts_count
    xy = struct.unpack(f"<{2 * count}d", content[at:at + 16 * count])
    points = [(xy[2 * i], xy[2 * i + 1]) for i in range(count)]
    if has_z:
        z_at = at + 16 * count + 16
        zs = struct.unpack(f"<{count}d", content[z_at:z_at + 8 * count])
        points = [(p[0], p[1], z) for p, z in zip(points, zs)]
    bounds = parts + [count]
    rings = [points[bounds[i]:bounds[i + 1]] for i in range(parts_count) if bounds[i] < bounds[i + 1]]
    if not rings:                                   # no part holds a point: an empty shape
        return None
    if base == 3:
        return ("LineString", rings[0]) if len(rings) == 1 else ("MultiLineString", rings)
    polygons: list[list] = []
    for ring in rings:
        if signed_area(ring) <= 0 or not polygons:  # clockwise: a new outer ring (GeoJSON wants it counter-clockwise)
            polygons.append([list(reversed(ring)) if signed_area(ring) < 0 else ring])
        else:                                       # counter-clockwise: a hole of the last outer ring (clockwise in GeoJSON)
            polygons[-1].append(list(reversed(ring)))
    return ("Polygon", polygons[0]) if len(polygons) == 1 else ("MultiPolygon", polygons)


def _check_count(count: int, size: int) -> None:
    if count < 0 or count * 4 > size:
        raise GeoError(f"damaged shape record (count {count})")


# --------------------------------------------------------------------------- #
# dBase III attribute table
# --------------------------------------------------------------------------- #

def read_dbf(data: bytes, encoding: str = "") -> list[dict | None]:
    """The rows (None for deleted ones), values typed by the field descriptors."""
    if len(data) < 33:
        raise GeoError("the .dbf is too short")
    count, header_len, record_len = struct.unpack("<IHH", data[4:12])
    fields = []
    offset = 32
    while offset + 32 <= min(header_len, len(data)) and data[offset] != 0x0D:
        raw = data[offset:offset + 32]
        name = raw[:11].split(b"\x00", 1)[0].decode("latin-1").strip()
        fields.append((name, chr(raw[11]), raw[16], raw[17]))
        offset += 32
    codec = _codec(encoding)
    rows: list[dict | None] = []
    if record_len <= 0 or count * record_len > len(data):
        count = max(0, (len(data) - header_len) // max(1, record_len))
    for index in range(count):
        start = header_len + index * record_len
        record = data[start:start + record_len]
        if len(record) < record_len:
            break
        if record[:1] == b"*":
            rows.append(None)
            continue
        row = {}
        at = 1
        for name, kind, length, decimals in fields:
            row[name] = _dbf_value(record[at:at + length], kind, decimals, codec)
            at += length
        rows.append(row)
    return rows


def _codec(encoding: str) -> str:
    import codecs

    name = (encoding or "utf-8").strip().lower()
    if name.isdigit():                              # an ANSI code page number such as 1252
        name = f"cp{name}"
    try:
        codecs.lookup(name)
    except LookupError:
        return "utf-8"
    return name


def _dbf_value(raw: bytes, kind: str, decimals: int, codec: str):
    if kind in "NF":
        text = raw.decode("ascii", errors="ignore").strip()
        if not text or text.startswith("*"):
            return None
        try:
            value = float(text)
        except ValueError:
            return None
        return int(value) if decimals == 0 and value.is_integer() and "." not in text else value
    if kind == "L":
        text = raw.decode("ascii", errors="ignore").strip().upper()
        return True if text in ("T", "Y") else False if text in ("F", "N") else None
    if kind == "D":
        text = raw.decode("ascii", errors="ignore").strip()
        return f"{text[:4]}-{text[4:6]}-{text[6:8]}" if len(text) == 8 and text.isdigit() else None
    try:
        text = raw.decode(codec)
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    return text.rstrip(" \x00")


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

def write_shapefile(data: GeoData, target: Path) -> tuple[list[Path], list[str]]:
    """Writes target.shp/.shx/.dbf/.prj/.cpg (one set per geometry family); returns (files, notes)."""
    target = Path(target)
    notes: list[str] = []
    families: dict[str, list[Feature]] = {"points": [], "lines": [], "polygons": []}
    exploded = 0
    for feature in data.features:
        if feature.kind == "Point":
            families["points"].append(feature)
        elif feature.kind == "MultiPoint":
            exploded += 1
            families["points"].extend(Feature("Point", c, feature.properties) for c in feature.coords)
        elif feature.kind in ("LineString", "MultiLineString"):
            families["lines"].append(feature)
        else:
            families["polygons"].append(feature)
    for track in data.tracks:
        lines = [track_points_as_coords(s) for s in track.segments if len(s) >= 2]
        if lines:
            properties = {"name": track.name, "kind": track.kind, **track.properties}
            families["lines"].append(Feature("LineString" if len(lines) == 1 else "MultiLineString",
                                             lines[0] if len(lines) == 1 else lines, properties))
    if data.tracks:
        notes.append("track times and sensor values are not kept (a shapefile stores geometries and one row per shape)")
    if exploded:
        notes.append(f"{exploded} MultiPoint feature(s) written as separate points")
    used = {name: items for name, items in families.items() if items}
    if not used:
        raise GeoError("nothing to write: no geometries")
    files: list[Path] = []
    for name, items in used.items():
        stem = target.with_suffix("") if len(used) == 1 else target.with_name(f"{target.stem}_{name}")
        files += _write_set(stem, name, items, data, notes)
    return files, notes


def _write_set(stem: Path, family: str, features: list[Feature], data: GeoData, notes: list[str]) -> list[Path]:
    has_z = any(len(c) > 2 for f in features for c in iter_coords(f.coords))
    base = {"points": 1, "lines": 3, "polygons": 5}[family]
    shape_type = base + 10 if has_z else base
    records = [_encode(shape_type, f) for f in features]
    coords = [c for f in features for c in iter_coords(f.coords)]
    box = (min(c[0] for c in coords), min(c[1] for c in coords), max(c[0] for c in coords), max(c[1] for c in coords))
    zs = [c[2] if len(c) > 2 else 0.0 for c in coords] if has_z else [0.0]
    shp_body, shx_body = bytearray(), bytearray()
    offset_words = 50
    for number, content in enumerate(records, start=1):
        shp_body += struct.pack(">ii", number, len(content) // 2) + content
        shx_body += struct.pack(">ii", offset_words, len(content) // 2)
        offset_words += 4 + len(content) // 2
    paths = [stem.with_suffix(s) for s in (".shp", ".shx", ".dbf", ".cpg")]
    paths[0].write_bytes(_header(shape_type, 50 + len(shp_body) // 2, box, (min(zs), max(zs))) + shp_body)
    paths[1].write_bytes(_header(shape_type, 50 + len(shx_body) // 2, box, (min(zs), max(zs))) + shx_body)
    paths[2].write_bytes(write_dbf([f.properties for f in features], notes))
    paths[3].write_text("UTF-8", encoding="ascii")
    # longitude / latitude data gets a WGS84 .prj; projected data keeps the WKT it was read with (none when unknown)
    wkt = data.crs_wkt if data.planar else WGS84_PRJ
    if wkt:
        paths.append(stem.with_suffix(".prj"))
        paths[-1].write_text(wkt, encoding="utf-8")
    elif "no .prj written: the coordinate system is unknown" not in notes:
        notes.append("no .prj written: the coordinate system is unknown")
    return paths


def _header(shape_type: int, length_words: int, box, zrange) -> bytes:
    return (struct.pack(">i", 9994) + b"\x00" * 20 + struct.pack(">i", length_words)
            + struct.pack("<ii", 1000, shape_type) + struct.pack("<4d", *box) + struct.pack("<2d", *zrange)
            + struct.pack("<2d", 0.0, 0.0))


def _encode(shape_type: int, feature: Feature) -> bytes:
    has_z = shape_type > 10
    if shape_type in (1, 11):
        c = feature.coords
        if has_z:
            return struct.pack("<i4d", shape_type, c[0], c[1], c[2] if len(c) > 2 else 0.0, 0.0)
        return struct.pack("<i2d", shape_type, c[0], c[1])
    if feature.kind == "LineString":
        parts = [feature.coords]
    elif feature.kind == "MultiLineString":
        parts = list(feature.coords)
    else:
        polygons = [feature.coords] if feature.kind == "Polygon" else feature.coords
        parts = []
        for polygon in polygons:
            for index, ring in enumerate(polygon):
                ring = list(ring)
                if ring and ring[0][:2] != ring[-1][:2]:
                    ring.append(ring[0])
                clockwise = signed_area(ring) < 0
                if (index == 0) != clockwise:       # outer rings clockwise, holes counter-clockwise
                    ring.reverse()
                parts.append(ring)
    points = [c for part in parts for c in part]
    xs, ys = [c[0] for c in points], [c[1] for c in points]
    content = struct.pack("<i4d2i", shape_type, min(xs), min(ys), max(xs), max(ys), len(parts), len(points))
    starts, total = [], 0
    for part in parts:
        starts.append(total)
        total += len(part)
    content += struct.pack(f"<{len(parts)}i", *starts)
    content += struct.pack(f"<{2 * len(points)}d", *[v for c in points for v in (c[0], c[1])])
    if has_z:
        zs = [c[2] if len(c) > 2 else 0.0 for c in points]
        content += struct.pack(f"<2d{len(zs)}d", min(zs), max(zs), *zs)
        content += struct.pack(f"<2d{len(zs)}d", 0.0, 0.0, *([0.0] * len(zs)))
    return content


def _field_name(key: str, taken: set[str]) -> str:
    clean = "".join(ch if ch.isascii() and (ch.isalnum() or ch == "_") else "_" for ch in str(key))[:10] or "FIELD"
    name, counter = clean, 1
    while name.upper() in taken:
        suffix = str(counter)
        name = clean[:10 - len(suffix)] + suffix
        counter += 1
    taken.add(name.upper())
    return name


def write_dbf(rows: list[dict], notes: list[str]) -> bytes:
    keys: list[str] = []
    for row in rows:
        for key, value in row.items():
            if key not in keys and not isinstance(value, (dict, list, tuple)):
                keys.append(key)
    if len(keys) > 255:
        notes.append(f"only the first 255 of {len(keys)} attributes were written")
        keys = keys[:255]
    taken: set[str] = set()
    fields = []                                     # (key, dbf name, type, length, decimals)
    for key in keys:
        values = [row.get(key) for row in rows if row.get(key) is not None]
        name = _field_name(key, taken)
        if name != key:
            notes.append(f"attribute {key!r} written as field {name}")
        if values and all(isinstance(v, bool) for v in values):
            fields.append((key, name, "L", 1, 0))
        elif values and all(isinstance(v, int) and not isinstance(v, bool) for v in values) \
                and max(len(str(v)) for v in values) <= 18:
            fields.append((key, name, "N", max(len(str(v)) for v in values), 0))
        elif values and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values):
            decimals = min(8, max(_decimals(v) for v in values))
            width = max(len(f"{float(v):.{decimals}f}") for v in values)
            if width <= 19:
                fields.append((key, name, "N", width, decimals))
                continue
            fields.append((key, name, "C", min(254, width), 0))
        else:
            width = max([len(_text(v).encode("utf-8")) for v in values] + [1])
            if width > 254:
                notes.append(f"values of {key!r} cut to 254 bytes")
            fields.append((key, name, "C", min(254, width), 0))
    record_len = 1 + sum(f[3] for f in fields)
    header_len = 32 + 32 * len(fields) + 1
    today = date.today()
    out = bytearray(struct.pack("<BBBBIHH", 0x03, today.year - 1900, today.month, today.day, len(rows), header_len,
                                record_len) + b"\x00" * 20)
    for _key, name, kind, length, decimals in fields:
        out += name.encode("ascii").ljust(11, b"\x00") + kind.encode("ascii") + b"\x00" * 4 \
            + bytes([length, decimals]) + b"\x00" * 14
    out += b"\x0D"
    for row in rows:
        out += b" "
        for key, _name, kind, length, decimals in fields:
            value = row.get(key)
            if value is None:
                cell = b" " * length
            elif kind == "L":
                cell = b"T" if value else b"F"
            elif kind == "N":
                cell = (f"{value:d}" if decimals == 0 else f"{float(value):.{decimals}f}").encode("ascii").rjust(length)
            else:
                cell = _cut(_text(value), length).ljust(length, b" ")
            out += cell[:length]
    out += b"\x1A"
    return bytes(out)


def _decimals(value) -> int:
    if isinstance(value, int):
        return 0
    text = repr(float(value))
    return len(text.split(".", 1)[1]) if "." in text and "e" not in text else 6


def _text(value) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _cut(text: str, length: int) -> bytes:
    """UTF-8 bytes of text cut at a character boundary within length."""
    raw = text.encode("utf-8")
    if len(raw) <= length:
        return raw
    return raw[:length].decode("utf-8", errors="ignore").encode("utf-8")
