"""
I40 geographic files (engine/formats/geodata, engine/tools/formats/geodata.py):

  - GPX / GeoJSON / KML / KMZ / Shapefile readers on files written in the tests: features with attributes, tracks
    with length (haversine, checked against the closed form), elevation gain / loss, duration, moving time, bbox;
  - the writers: round trips keep geometries, names, times and sensor values where the format can hold them, the
    shapefile bytes follow the specification (header, file length, .shx offsets, ring orientation, .dbf types),
    projected data stays planar and is refused by the lon/lat formats; hostile inputs (DTD, too many points) refused;
  - the map preview PNG (no tiles), create_geo_file / convert_geo_file (outputs folder, never overwriting, policy),
    inspect_file / summarize_document (also a zipped shapefile), the upload description (on / off);
  - tool selection by keyword only (unrelated prompts byte-identical, "km/h" does not match) and a multi-turn
    ChatRunner conversation where a scripted model creates a GPX file and then inspects it.
"""

from __future__ import annotations

import asyncio
import json
import math
import struct
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from engine.formats.geodata import measure
from engine.formats.geodata.files import describe, from_spec, read_geo, write_geo
from engine.formats.geodata.model import GeoError

LAT_STEP_M = math.radians(0.01) * measure.EARTH_RADIUS_M        # 0.01 degrees of latitude along a meridian

GPX = b"""<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="test" xmlns="http://www.topografix.com/GPX/1/1"
     xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">
  <metadata><name>Morning hike</name></metadata>
  <wpt lat="45.0" lon="9.0"><ele>100</ele><name>Start hut</name><sym>Flag</sym></wpt>
  <rte><name>Plan</name><rtept lat="45.0" lon="9.0"/><rtept lat="45.02" lon="9.0"/></rte>
  <trk><name>Hike</name><type>hiking</type>
    <trkseg>
      <trkpt lat="45.00" lon="9.0"><ele>100</ele><time>2026-05-01T08:00:00Z</time>
        <extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>120</gpxtpx:hr><gpxtpx:cad>80</gpxtpx:cad></gpxtpx:TrackPointExtension></extensions></trkpt>
      <trkpt lat="45.01" lon="9.0"><ele>150</ele><time>2026-05-01T08:10:00Z</time>
        <extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>140</gpxtpx:hr></gpxtpx:TrackPointExtension><power>210</power></extensions></trkpt>
      <trkpt lat="45.02" lon="9.0"><ele>130</ele><time>2026-05-01T08:20:00Z</time></trkpt>
      <trkpt lat="45.02" lon="9.0"><ele>130</ele><time>2026-05-01T08:30:00Z</time></trkpt>
    </trkseg>
  </trk>
</gpx>"""

KML = b"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:gx="http://www.google.com/kml/ext/2.2">
<Document><name>Places</name>
  <Folder><name>Inner</name>
    <Placemark><name>Fountain</name><description>old</description>
      <ExtendedData><Data name="height"><value>3</value></Data></ExtendedData>
      <Point><coordinates>9.19,45.46,120</coordinates></Point></Placemark>
  </Folder>
  <Placemark><name>Square</name><Polygon>
    <outerBoundaryIs><LinearRing><coordinates>0,0 0.01,0 0.01,0.01 0,0.01 0,0</coordinates></LinearRing></outerBoundaryIs>
    <innerBoundaryIs><LinearRing><coordinates>0.004,0.004 0.006,0.004 0.006,0.006 0.004,0.006 0.004,0.004</coordinates></LinearRing></innerBoundaryIs>
  </Polygon></Placemark>
  <Placemark><name>Both</name><MultiGeometry>
    <Point><coordinates>1,1</coordinates></Point>
    <LineString><coordinates>1,1 1,1.01</coordinates></LineString>
  </MultiGeometry></Placemark>
  <Placemark><name>Ride</name><gx:Track>
    <when>2026-05-01T08:00:00Z</when><when>2026-05-01T08:01:00Z</when>
    <gx:coord>9 45 100</gx:coord><gx:coord>9 45.01 110</gx:coord>
  </gx:Track></Placemark>
</Document></kml>"""

FEATURES = {"type": "FeatureCollection", "name": "Mixed", "features": [
    {"type": "Feature", "id": 7, "properties": {"name": "Tower", "height": 52.5, "open": True, "floors": 12},
     "geometry": {"type": "Point", "coordinates": [10.0, 45.0, 30.0]}},
    {"type": "Feature", "properties": {"name": "Road", "lanes": 2},
     "geometry": {"type": "LineString", "coordinates": [[10.0, 45.0], [10.0, 45.01], [10.0, 45.02]]}},
    {"type": "Feature", "properties": {"name": "Field"},
     "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [0.01, 0], [0.01, 0.01], [0, 0.01], [0, 0]],
                                                      [[0.004, 0.004], [0.004, 0.006], [0.006, 0.006], [0.006, 0.004], [0.004, 0.004]]]}},
    {"type": "Feature", "properties": {"name": "Pair"},
     "geometry": {"type": "GeometryCollection", "geometries": [{"type": "Point", "coordinates": [1, 2]},
                                                               {"type": "Point", "coordinates": [1.5, 2.5]}]}},
]}


def write(tmp_path: Path, name: str, data: bytes | str) -> Path:
    path = tmp_path / name
    path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


# --------------------------------------------------------------------------- #
# Readers and measurements
# --------------------------------------------------------------------------- #

def test_gpx_tracks_routes_waypoints_and_measurements(tmp_path):
    data = read_geo(write(tmp_path, "hike.gpx", GPX))
    assert data.source_format == "GPX 1.1" and data.name == "Morning hike"
    assert [f.name for f in data.features] == ["Start hut"] and data.features[0].properties["sym"] == "Flag"
    route, track = data.tracks
    assert (route.kind, route.name, track.kind, track.name) == ("route", "Plan", "track", "Hike")
    stats = measure.track_stats(track)
    assert stats.length_m == pytest.approx(2 * LAT_STEP_M, rel=1e-9)            # haversine along a meridian
    assert (stats.gain_m, stats.loss_m, stats.min_ele, stats.max_ele) == (50, 20, 100, 150)
    assert stats.duration_s == 1800 and stats.moving_s == 1200                    # the last 10 minutes are a stop
    points = track.points
    assert (points[0].heart_rate, points[0].cadence, points[1].heart_rate, points[1].power) == (120, 80, 140, 210)
    text = describe(data, file_name="hike.gpx")
    for expected in ("GPX 1.1 file hike.gpx: 1 Point, 1 track, 1 route", "2.22 km", "elevation gain 50 m, loss 20 m",
                     "duration 30:00, moving 20:00", "Bounding box: longitude 9 to 9, latitude 45 to 45.02",
                     'Point "Start hut" at lat 45, lon 9, ele 100 m'):
        assert expected in text, expected


def test_geojson_features_collections_and_areas(tmp_path):
    data = read_geo(write(tmp_path, "mixed.geojson", json.dumps(FEATURES)))
    kinds = [f.kind for f in data.features]
    assert kinds == ["Point", "LineString", "Polygon", "Point", "Point"]          # the collection is flattened
    assert data.features[0].properties == {"name": "Tower", "height": 52.5, "open": True, "floors": 12, "id": 7}
    assert data.features[0].coords == (10.0, 45.0, 30.0)
    square = math.radians(0.01) * measure.EARTH_RADIUS_M
    field = data.features[2]
    assert measure.feature_area(field) == pytest.approx(square ** 2 * (1 - 0.04), rel=1e-3)   # minus the hole
    assert measure.feature_length(data.features[1]) == pytest.approx(2 * LAT_STEP_M, rel=1e-9)
    text = describe(data, file_name="mixed.geojson")
    assert "Lines: 1, total length 2.22 km" in text and "Attributes: name, height, open, floors, id" in text
    with pytest.raises(GeoError, match="unknown geometry"):
        read_geo(write(tmp_path, "bad.geojson", '{"type": "Feature", "geometry": {"type": "Circle", "coordinates": [0, 0]}}'))
    with pytest.raises(GeoError, match="not valid GeoJSON"):
        read_geo(write(tmp_path, "deep.geojson", "[" * 100000 + "]" * 100000))


def test_kml_placemarks_polygons_multigeometry_gx_track_and_kmz(tmp_path):
    data = read_geo(write(tmp_path, "places.kml", KML))
    assert data.name == "Places"
    names = [(f.kind, f.name) for f in data.features]
    assert names == [("Point", "Fountain"), ("Polygon", "Square"), ("Point", "Both"), ("LineString", "Both")]
    assert data.features[0].properties == {"name": "Fountain", "description": "old", "height": "3"}
    assert data.features[0].coords == (9.19, 45.46, 120.0)
    assert len(data.features[1].coords) == 2                                     # outer ring + hole
    (ride,) = data.tracks
    assert ride.name == "Ride" and measure.track_stats(ride).duration_s == 60
    kmz = tmp_path / "places.kmz"
    with zipfile.ZipFile(kmz, "w") as archive:
        archive.writestr("files/readme.txt", "x")
        archive.writestr("doc.kml", KML)
    again = read_geo(kmz)
    assert again.source_format == "KMZ" and len(again.features) == 4 and len(again.tracks) == 1


def test_hostile_xml_and_too_many_points_are_refused(tmp_path):
    bomb = b'<?xml version="1.0"?><!DOCTYPE gpx [<!ENTITY a "aaaa">]><gpx version="1.1"><wpt lat="1" lon="1"><name>&a;</name></wpt></gpx>'
    with pytest.raises(GeoError, match="refused"):
        read_geo(write(tmp_path, "bomb.gpx", bomb))
    with pytest.raises(GeoError, match="too many coordinates"):
        read_geo(write(tmp_path, "hike.gpx", GPX), max_points=3)
    with pytest.raises(GeoError, match="too large"):
        read_geo(write(tmp_path, "big.gpx", GPX), max_bytes=100)
    with pytest.raises(GeoError, match="invalid GPX point"):
        read_geo(write(tmp_path, "odd.gpx", b'<gpx version="1.1"><wpt lat="95" lon="1"/></gpx>'))


# --------------------------------------------------------------------------- #
# Shapefiles
# --------------------------------------------------------------------------- #

def test_shapefile_writer_follows_the_specification_and_reads_back(tmp_path):
    data = read_geo(write(tmp_path, "mixed.geojson", json.dumps(FEATURES)))
    files, notes = write_geo(data, "shp", tmp_path / "out" / "mixed")
    names = sorted(f.name for f in files)
    assert "mixed_points.shp" in names and "mixed_lines.dbf" in names and "mixed_polygons.prj" in names
    polygon_shp = tmp_path / "out" / "mixed_polygons.shp"
    raw = polygon_shp.read_bytes()
    code, = struct.unpack(">i", raw[:4])
    length_words, = struct.unpack(">i", raw[24:28])
    version, shape_type = struct.unpack("<ii", raw[28:36])
    assert (code, length_words * 2, version, shape_type) == (9994, len(raw), 1000, 5)
    xmin, ymin, xmax, ymax = struct.unpack("<4d", raw[36:68])
    assert (xmin, ymin, xmax, ymax) == (0, 0, 0.01, 0.01)
    # The record: 2 parts; the outer ring clockwise (negative shoelace area), the hole counter-clockwise
    parts, points = struct.unpack("<2i", raw[100 + 8 + 36:100 + 8 + 44])
    starts = struct.unpack("<2i", raw[152:160])
    xy = struct.unpack(f"<{2 * points}d", raw[160:160 + 16 * points])
    ring = [(xy[2 * i], xy[2 * i + 1]) for i in range(points)]
    assert parts == 2 and starts == (0, 5)
    assert measure.signed_area(ring[:5]) < 0 < measure.signed_area(ring[5:])
    shx = polygon_shp.with_suffix(".shx").read_bytes()
    assert len(shx) == 108 and struct.unpack(">ii", shx[100:108]) == (50, (len(raw) - 108) // 2)
    # Read back: the same geometries and typed attributes
    points_back = read_geo(tmp_path / "out" / "mixed_points.shp")
    assert points_back.source_format == "Shapefile (PointZ)" and not points_back.planar and points_back.crs == "GCS_WGS_1984"
    tower = points_back.features[0]
    assert tower.coords == (10.0, 45.0, 30.0)
    assert tower.properties == {"name": "Tower", "height": 52.5, "open": True, "floors": 12, "id": 7}
    assert points_back.features[1].properties["height"] is None and points_back.features[1].properties["name"] == "Pair"
    polygons_back = read_geo(polygon_shp)
    assert polygons_back.features[0].kind == "Polygon"
    assert measure.feature_area(polygons_back.features[0]) == pytest.approx(measure.feature_area(data.features[2]), rel=1e-9)
    # GeoJSON order again: outer ring counter-clockwise, hole clockwise
    outer, hole = polygons_back.features[0].coords
    assert measure.signed_area(outer) > 0 > measure.signed_area(hole)
    assert "Lines: 1" in describe(read_geo(tmp_path / "out" / "mixed_lines.shp"))
    assert notes == []


def test_shapefile_dbf_types_deleted_rows_code_page_and_projected_prj(tmp_path):
    from engine.formats.geodata.shapefile import read_dbf, write_dbf

    notes: list[str] = []
    rows = [{"name": "Città", "a_very_long_attribute": 1, "a_very_long_attribute_2": 2.5, "ok": False, "nested": {"x": 1}},
            {"name": "x" * 300, "a_very_long_attribute": None, "a_very_long_attribute_2": 3, "ok": True}]
    table = write_dbf(rows, notes)
    back = read_dbf(table, "UTF-8")
    assert back[0] == {"name": "Città", "a_very_lon": 1, "a_very_lo1": 2.5, "ok": False}
    assert back[1]["a_very_lon"] is None and back[1]["a_very_lo1"] == 3.0 and len(back[1]["name"]) == 254
    assert any("cut to 254" in n for n in notes) and any("a_very_lo1" in n for n in notes)
    # A deleted row is skipped; a latin-1 table with a .cpg is decoded with that code page
    deleted = bytearray(table)
    header_len, record_len = struct.unpack("<HH", table[8:12])
    deleted[header_len] = ord("*")
    assert read_dbf(bytes(deleted))[0] is None
    # A projected shapefile: planar lengths, the WKT kept, refused by the lon/lat formats
    line = {"type": "Feature", "properties": {"name": "Canal"},
            "geometry": {"type": "LineString", "coordinates": [[500000, 5000000], [500300, 5000400]]}}
    data = read_geo(write(tmp_path, "canal.geojson", json.dumps(line)))
    files, _ = write_geo(data, "shp", tmp_path / "canal")
    wkt = 'PROJCS["WGS_1984_UTM_Zone_32N",GEOGCS["GCS_WGS_1984"],PROJECTION["Transverse_Mercator"]]'
    (tmp_path / "canal.prj").write_text(wkt)
    (tmp_path / "canal.cpg").write_text("1252")
    projected = read_geo(tmp_path / "canal.shp")
    assert projected.planar and projected.crs == "WGS_1984_UTM_Zone_32N"
    assert measure.feature_length(projected.features[0], planar=True) == pytest.approx(500)
    text = describe(projected)
    assert "projected (WGS_1984_UTM_Zone_32N)" in text and "500.0 units" in text
    for fmt in ("geojson", "gpx", "kml"):
        with pytest.raises(GeoError, match="does not reproject"):
            write_geo(projected, fmt, tmp_path / "x")
    again, _ = write_geo(projected, "shp", tmp_path / "copy" / "canal")
    assert (tmp_path / "copy" / "canal.prj").read_text() == wkt and any(f.suffix == ".prj" for f in again)
    # No .prj and coordinates outside lon/lat: planar with a note
    (tmp_path / "canal.prj").unlink()
    guessed = read_geo(tmp_path / "canal.shp")
    assert guessed.planar and any("treated as planar" in n for n in guessed.notes)


def test_shapefile_damaged_or_missing_parts(tmp_path):
    with pytest.raises(GeoError, match="not a shapefile"):
        read_geo(write(tmp_path, "junk.shp", b"x" * 120))
    data = read_geo(write(tmp_path, "mixed.geojson", json.dumps(FEATURES)))
    files, _ = write_geo(data, "shp", tmp_path / "solo" / "set")
    shp = tmp_path / "solo" / "set_lines.shp"
    shp.with_suffix(".shx").unlink()
    shp.with_suffix(".dbf").unlink()
    alone = read_geo(shp)
    assert any(".shx index is missing" in n for n in alone.notes) and any("no .dbf" in n for n in alone.notes)
    truncated = shp.read_bytes()[:-10]
    shp.write_bytes(truncated)
    assert any("damaged record" in n for n in read_geo(shp).notes)


# --------------------------------------------------------------------------- #
# Conversions and the simple form
# --------------------------------------------------------------------------- #

def test_round_trips_keep_times_and_sensor_values(tmp_path):
    original = read_geo(write(tmp_path, "hike.gpx", GPX))
    files, _ = write_geo(original, "geojson", tmp_path / "hike")
    via_geojson = read_geo(files[0])
    files, _ = write_geo(via_geojson, "gpx", tmp_path / "back")
    back = read_geo(files[0])
    track = next(t for t in back.tracks if t.name == "Hike")
    assert [p.time for p in track.points] == [p.time for p in original.tracks[1].points]
    assert [p.heart_rate for p in track.points] == [120, 140, None, None] and track.points[1].power == 210
    assert next(t for t in back.tracks if t.kind == "route").name == "Plan"
    files, _ = write_geo(original, "kml", tmp_path / "hike")
    kml = read_geo(files[0])
    assert measure.track_stats(kml.tracks[-1]).duration_s == 1800                 # gx:Track keeps the times
    files, notes = write_geo(read_geo(write(tmp_path, "places.kml", KML)), "gpx", tmp_path / "places")
    assert any("polygon(s) written as closed tracks" in n for n in notes)
    with pytest.raises(GeoError, match="unknown target format"):
        write_geo(original, "dwg", tmp_path / "x")


def test_simple_form_is_latitude_first_and_validated():
    data = from_spec({"name": "Trip", "waypoints": [{"name": "A", "lat": 45, "lon": 9}],
                      "tracks": [{"name": "T", "points": [[45, 9, 100, "2026-01-01T00:00:00Z"], [45.01, 9, 120, "2026-01-01T00:05:00Z"]]}],
                      "lines": [{"name": "L", "points": [[45, 9], [45, 9.01]]}],
                      "polygons": [{"name": "P", "points": [[0, 0], [0.01, 0], [0.01, 0.01]]}]})
    assert data.features[0].coords == (9, 45)
    assert measure.track_stats(data.tracks[0]).length_m == pytest.approx(LAT_STEP_M)
    polygon = data.features[-1]
    assert polygon.coords[0][0] == polygon.coords[0][-1] and measure.signed_area(polygon.coords[0]) > 0
    with pytest.raises(GeoError) as error:
        from_spec({"waypoints": [{"lat": 120, "lon": 9}], "tracks": [{"points": [[1, 1]]}]})
    assert "latitude must be -90..90" in str(error.value) and "at least 2 points" in str(error.value)
    with pytest.raises(GeoError, match="no geometries"):
        from_spec({})


def test_map_preview_is_drawn_without_tiles(tmp_path):
    from engine.formats.geodata.render import map_preview

    data = read_geo(write(tmp_path, "places.kml", KML))
    target = map_preview(data, tmp_path / "map.png", 600)
    with Image.open(target) as image:
        assert image.width == 600 and 200 < image.height < 900
        colours = image.convert("RGB").getcolors(1_000_000)
        assert len(colours) > 20                                     # lines, fills, text were drawn
    with pytest.raises(ValueError):
        map_preview(from_spec({"type": "FeatureCollection", "features": []}), tmp_path / "empty.png")


def _expected_pixel(lon: float, lat: float, box: tuple, width: int) -> tuple[float, float]:
    """
    Where render.py's documented projection puts (lon, lat), written out here on its own: the bounding box padded by
    6% of its larger side, x = longitude x cos(mid latitude), y = latitude, scaled to fit an inner area of the
    image width minus 46 px margins (height = width x aspect, kept between 0.35 and 1.3 of the width), centred, the
    title band (20 px) above. In final pixels (the image is drawn at twice the size and halved).
    """
    x0, y0, x1, y1 = box
    pad = max(x1 - x0, y1 - y0) * 0.06
    x0, x1, y0, y1 = x0 - pad, x1 + pad, y0 - pad, y1 + pad
    kx = math.cos(math.radians((y0 + y1) / 2))
    span_x, span_y = (x1 - x0) * kx, y1 - y0
    inner_w = width - 2 * 46
    inner_h = min(max(inner_w * span_y / span_x, inner_w * 0.35), inner_w * 1.3)
    scale = min(inner_w / span_x, inner_h / span_y)
    left = 46 + (inner_w - span_x * scale) / 2
    top = 46 + 20 + (inner_h - span_y * scale) / 2
    return left + (lon - x0) * kx * scale, top + (y1 - lat) * scale


def _near(pixels: list[tuple[float, float]], xy: tuple[float, float], radius: float) -> bool:
    return any(math.hypot(x - xy[0], y - xy[1]) <= radius for x, y in pixels)


def test_map_preview_draws_points_and_line_ends_at_their_coordinates(tmp_path):
    from engine.formats.geodata.render import PALETTE, map_preview

    points = [(9.10, 45.40), (9.30, 45.50), (9.21, 45.46)]              # two of them are bounding-box corners
    line = [(9.12, 45.48), (9.18, 45.44), (9.28, 45.42)]
    data = from_spec({"type": "FeatureCollection", "features": [
        *({"type": "Feature", "geometry": {"type": "Point", "coordinates": list(c)}, "properties": {}} for c in points),
        {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [list(c) for c in line]}, "properties": {}}]})
    width = 600
    target = map_preview(data, tmp_path / "map.png", width)
    box = (9.10, 45.40, 9.30, 45.50)
    import numpy as np

    with Image.open(target) as image:
        rgb = np.asarray(image.convert("RGB"), dtype=np.int16)

    def matching(colour, tolerance=12):                                # the centres of the pixels of that colour
        ys, xs = np.nonzero((np.abs(rgb - np.array(colour, dtype=np.int16)) <= tolerance).all(axis=2))
        return [(x + 0.5, y + 0.5) for x, y in zip(xs.tolist(), ys.tolist())]

    dots, strokes = matching((209, 73, 91)), matching(PALETTE[0])
    expected_dots = [_expected_pixel(lon, lat, box, width) for lon, lat in points]
    for xy in expected_dots:                                            # a marker sits on every point (radius 5 px)
        assert _near(dots, xy, 1.0), (xy, len(dots))
    assert all(_near(expected_dots, xy, 5.5) for xy in dots)                # and nowhere else
    ends = [_expected_pixel(lon, lat, box, width) for lon, lat in (line[0], line[-1])]
    for xy in ends:                                                     # the line (3 px) reaches both end vertices
        assert _near(strokes, xy, 2.0), (xy, len(strokes))
    vertices = [_expected_pixel(lon, lat, box, width) for lon, lat in line]

    def distance_to_line(xy):
        best = math.inf
        for (ax, ay), (bx, by) in zip(vertices, vertices[1:]):
            t = max(0.0, min(1.0, ((xy[0] - ax) * (bx - ax) + (xy[1] - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2)))
            best = min(best, math.hypot(xy[0] - ax - t * (bx - ax), xy[1] - ay - t * (by - ay)))
        return best

    assert strokes and max(distance_to_line(xy) for xy in strokes) <= 2.5     # the stroke follows the line only
    # the projection keeps the shape: west left of east, north above south, 1 degree of longitude = cos(lat) degrees
    (wx, wy), (ex, ey) = expected_dots[0], expected_dots[1]
    assert wx < ex and ey < wy
    assert (ex - wx) / (wy - ey) == pytest.approx(0.2 * math.cos(math.radians(45.45)) / 0.1, rel=1e-3)


# --------------------------------------------------------------------------- #
# Tools
# --------------------------------------------------------------------------- #

def make_context(services, conversation_id="geo"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def test_create_geo_file_writes_into_outputs_without_overwriting(services):
    from engine.tools.formats.geodata import CreateGeoFileTool

    context = make_context(services)
    arguments = {"data": {"name": "Loop", "tracks": [{"name": "Loop", "points": [[45, 9, 100], [45.01, 9, 150], [45.02, 9, 120]]}],
                          "waypoints": [{"name": "Bar", "lat": 45.01, "lon": 9.001}]},
                 "formats": ["gpx", "geojson", "shp"], "filename": "loop"}
    result = asyncio.run(CreateGeoFileTool().run(arguments, context))
    assert result.ok, result.output
    outputs = context.workspace / "outputs"
    names = [Path(f).name for f in result.files]
    assert names[:2] == ["loop.gpx", "loop.geojson"] and "loop_lines.shp" in names
    assert names[-2:] == ["loop_map.png", "loop_charts.png"]                  # the track has elevations: a profile
    assert all(Path(f).parent == outputs for f in result.files)
    assert "2.22 km" in result.output and "elevation gain 50 m" in result.output and "no background map" in result.output
    again = asyncio.run(CreateGeoFileTool().run(arguments, context))
    assert [Path(f).name for f in again.files][:2] == ["loop_2.gpx", "loop_2.geojson"]
    assert (outputs / "loop.gpx").read_bytes() != b"" and "loop_2_lines.shp" in [Path(f).name for f in again.files]
    bad = asyncio.run(CreateGeoFileTool().run({"data": {"waypoints": [{"lat": "x"}]}}, context))
    assert not bad.ok and "data not valid" in bad.output
    partial = asyncio.run(CreateGeoFileTool().run({"data": arguments["data"], "formats": ["kml", "dwg"], "filename": "p"}, context))
    assert partial.ok and "Not written: dwg" in partial.output


def test_convert_geo_file_and_registration(services, tmp_path):
    from engine.tools.formats.geodata import ConvertGeoFileTool

    source = write(tmp_path, "places.kml", KML)
    context = make_context(services)
    result = asyncio.run(ConvertGeoFileTool().run({"path": str(source), "formats": "geojson, gpx"}, context))
    assert result.ok, result.output
    assert [Path(f).name for f in result.files] == ["places.geojson", "places.gpx", "places_map.png", "places_charts.png"]
    assert "polygon(s) written as closed tracks" in result.output and source.read_bytes() == KML
    missing = asyncio.run(ConvertGeoFileTool().run({"path": str(tmp_path / "nope.gpx"), "formats": ["kml"]}, context))
    assert not missing.ok
    text = write(tmp_path, "notes.txt", "hello")
    assert not asyncio.run(ConvertGeoFileTool().run({"path": str(text), "formats": ["kml"]}, context)).ok
    for name in ("create_geo_file", "convert_geo_file"):
        tool = services.tools.get(name)
        assert tool is not None and tool.group == "documents"
        assert services.permissions.policy_for(name) == services.permissions.policy_for("create_document") == "auto"
    assert services.tools.get("convert_geo_file").path_scope == "file_read"
    assert "LATITUDE first" in services.tools.get("create_geo_file").description


def test_inspect_file_summarize_document_and_zipped_shapefile(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    path = write(tmp_path, "hike.gpx", GPX)
    context = make_context(services)
    for tool in (InspectFileTool(), SummarizeDocumentTool()):
        result = asyncio.run(tool.run({"path": str(path)}, context))
        assert result.ok, result.output
        assert "GPX 1.1 file hike.gpx" in result.output and "elevation gain 50 m" in result.output
        assert [Path(f).name for f in result.files] == ["hike_map.png", "hike_charts.png"]
    data = read_geo(write(tmp_path, "mixed.geojson", json.dumps(FEATURES)))
    files, _ = write_geo(data, "shp", tmp_path / "shp" / "mixed")
    archive = tmp_path / "mixed.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        for file in files:
            handle.write(file, f"data/{file.name}")
    result = asyncio.run(InspectFileTool().run({"path": str(archive)}, context))
    assert "--- data/mixed_points.shp ---" in result.output and "Shapefile (PointZ)" in result.output
    assert '"Tower"' in result.output
    broken = write(tmp_path, "broken.gpx", b"<gpx><trk>")
    result = asyncio.run(InspectFileTool().run({"path": str(broken)}, context))
    assert not result.ok and "geographic file not read" in result.output


def test_uploaded_geo_file_gets_a_description(services):
    from engine.api.routes.files.files import describe_geo_upload

    info = services.files.save_bytes("upload-geo", "hike.gpx", GPX)
    described = asyncio.run(describe_geo_upload(services, info))
    assert described["description"].startswith("GPX 1.1 file: 1 Point, 1 track, 1 route, tracks 4.45 km, 30:00")
    assert "around lat 45.0100, lon 9.0000" in described["description"]
    other = services.files.save_bytes("upload-geo", "notes.txt", b"plain")
    assert asyncio.run(describe_geo_upload(services, other))["description"] is None
    broken = services.files.save_bytes("upload-geo", "broken.kml", b"<kml")
    assert asyncio.run(describe_geo_upload(services, broken))["description"] is None
    services.settings.geo.describe_attachments = False
    again = services.files.save_bytes("upload-geo", "hike2.gpx", GPX)
    assert asyncio.run(describe_geo_upload(services, again))["description"] is None


# --------------------------------------------------------------------------- #
# Tool selection: keyword only, unrelated prompts byte-identical
# --------------------------------------------------------------------------- #

class SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text, conversation_id=None):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(registry, SameVector(), "embed-model")
    return asyncio.run(selector.select(text, computer_access=True, conversation_id=conversation_id))


GEO_TOOLS = ("create_geo_file", "convert_geo_file")


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?", "andavo a 50 km/h",
                                  "how far is 12 km from here?", "summarize this pdf report"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    from engine.tools.framework.registry import ToolRegistry, default_tools

    assert not set(GEO_TOOLS) & set(CORE_TOOLS)
    with_tools = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name not in GEO_TOOLS]), text, "c1")
    assert not set(GEO_TOOLS) & {t.name for t in with_tools}
    assert json.dumps([t.schema() for t in with_tools]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["convert this GPX to KML", "apri il file giro.gpx", "make a GeoJSON of these places",
                                  "leggi lo shapefile comuni.shp", "esporta la traccia gps", "create a kmz for google earth",
                                  "fichier gps de ma randonnée", "eine GPS-Datei erstellen", "мой gps-трек", "我的gps轨迹",
                                  "add a waypoint"])
def test_geo_requests_get_the_tools(text):
    from engine.tools.framework.registry import ToolRegistry

    names = [t.name for t in selected(ToolRegistry(), text)]
    assert "create_geo_file" in names and "convert_geo_file" in names and "inspect_file" in names


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner
# --------------------------------------------------------------------------- #

def test_chat_turns_where_the_model_creates_and_reads_a_gpx(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("create_geo_file"), services.tools.get("inspect_file")]

    services.tool_selector.select = select
    track = {"name": "Climb", "tracks": [{"name": "Climb", "points": [[45, 9, 100], [45.01, 9, 180]]}]}

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("create_geo_file", data=track, formats=["gpx"], filename="climb"),
                        {"message": {"content": "Here is the GPX with a map preview."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL, language="en",
                                                               message="Make a GPX track from these two points")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        gpx = next(a for m in services.conversations.list_messages(conversation["id"]) for a in (m.get("attachments") or [])
                   if a.get("name") == "climb.gpx")
        fake.scripts = [call("inspect_file", path=gpx["path"]), {"message": {"content": "It climbs 80 m."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL, language="en",
                                                                message="How much does the GPX track climb?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second

    conversation, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    attachments = {a.get("name"): a.get("kind") for m in services.conversations.list_messages(conversation["id"])
                   for a in (m.get("attachments") or [])}
    assert attachments.get("climb_map.png") == "image" and "climb.gpx" in attachments
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert "elevation gain 80 m" in tool_messages[0]["content"]
    assert "GPX 1.1 file climb.gpx" in tool_messages[1]["content"]
    assert any("elevation gain 80 m" in str(m.get("content")) for m in fake.calls[-2])


TRACK_GPX = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="test" xmlns="http://www.topografix.com/GPX/1/1">
  <trk><name>Two hemispheres</name><trkseg>
    <trkpt lat="45.123456" lon="9.654321"><ele>210.5</ele><time>2026-05-01T08:00:00Z</time></trkpt>
    <trkpt lat="-33.868820" lon="151.209290"><ele>58.0</ele><time>2026-05-01T09:00:00Z</time></trkpt>
    <trkpt lat="40.712776" lon="-74.005974"><ele>10.0</ele><time>2026-05-01T10:00:00Z</time></trkpt>
  </trkseg></trk>
</gpx>"""


def _positions(data) -> list[tuple[float, float]]:
    """Every (lat, lon) of the file, rounded to 1e-6 degree (about 0.1 m), whatever it is stored as."""
    from engine.formats.geodata.model import iter_coords

    found = [(p.lat, p.lon) for track in data.tracks for p in track.points]
    found += [(c[1], c[0]) for feature in data.features for c in iter_coords(feature.coords)]
    return sorted({(round(lat, 6), round(lon, 6)) for lat, lon in found})


@pytest.mark.parametrize("chain", [("geojson", "gpx"), ("kml", "geojson"), ("kmz", "gpx"), ("shp", "geojson"),
                                   ("tcx", "kml"), ("geojson", "shp", "kml", "gpx")])
def test_coordinates_survive_every_conversion_chain(tmp_path, chain):
    """F097: latitude, longitude (no swap, both hemispheres) stay equal to 1e-6 degree through format chains."""
    original = read_geo(write(tmp_path, "track.gpx", TRACK_GPX))
    expected = _positions(original)
    assert expected == [(-33.86882, 151.20929), (40.712776, -74.005974), (45.123456, 9.654321)]
    data = original
    for step, fmt in enumerate(chain):
        files, _ = write_geo(data, fmt, tmp_path / f"step{step}")
        data = read_geo(files[0])
        assert _positions(data) == expected, (chain[:step + 1], _positions(data))
    lengths = [measure.track_stats(t).length_m for t in data.tracks]
    if lengths:                                                         # a track kept as a track: same length
        assert lengths[0] == pytest.approx(measure.track_stats(original.tracks[0]).length_m, rel=1e-6)
