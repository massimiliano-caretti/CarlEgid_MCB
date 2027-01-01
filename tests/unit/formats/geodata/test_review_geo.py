"""
Review round 10, engine/formats/geodata: a projected GeoJSON (named crs or metre coordinates) is planar, hostile nesting
(GeometryCollection / MultiGeometry) and huge JSON integers are refused cleanly, damaged shapefile records are
GeoError, write_geo never replaces an existing file, and the activity texts / TCX writer handle missing values.
"""

from __future__ import annotations

import json
import struct

import pytest

from engine.formats.geodata.files import describe, read_geo, write_geo
from engine.formats.geodata.geojson import read_geojson
from engine.formats.geodata.kml import read_kml
from engine.formats.geodata.model import Activity, Feature, GeoData, GeoError, Lap, TrackPoint, number
from engine.formats.geodata.shapefile import _shape
from engine.formats.geodata.sport import describe_activity, write_tcx


def test_projected_geojson_is_planar():
    named = {"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::3857"}},
             "features": [{"type": "Feature", "properties": {},
                           "geometry": {"type": "LineString", "coordinates": [[0, 0], [1000, 0]]}}]}
    data = read_geojson(json.dumps(named).encode())
    assert data.planar
    assert "1,000.0 units" in describe(data)
    metres = {"type": "LineString", "coordinates": [[500000, 4500000], [501000, 4500000]]}
    assert read_geojson(json.dumps(metres).encode()).planar
    wgs84 = {"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
             "features": [{"type": "Feature", "properties": {}, "geometry": {"type": "Point", "coordinates": [9, 45]}}]}
    assert not read_geojson(json.dumps(wgs84).encode()).planar


def test_nested_geometry_collections_are_refused():
    geometry = {"type": "Point", "coordinates": [9, 45]}
    for _ in range(200):
        geometry = {"type": "GeometryCollection", "geometries": [geometry]}
    with pytest.raises(GeoError, match="nested"):
        read_geojson(json.dumps(geometry).encode())


def test_nested_kml_multigeometry_is_refused():
    inner = "<Point><coordinates>9,45</coordinates></Point>"
    for _ in range(200):
        inner = f"<MultiGeometry>{inner}</MultiGeometry>"
    kml = f'<kml xmlns="http://www.opengis.net/kml/2.2"><Placemark>{inner}</Placemark></kml>'.encode()
    with pytest.raises(GeoError, match="nested"):
        read_kml(kml)


def test_huge_json_integer_is_not_a_number():
    assert number(10 ** 400) is None


def test_damaged_shapefile_records_are_geo_errors():
    with pytest.raises(GeoError, match="unknown shape type"):
        _shape(7, struct.pack("<i", 7) + bytes(40), None)
    empty_polyline = struct.pack("<i4d2i", 3, 0, 0, 0, 0, 0, 0)        # no parts, no points
    assert _shape(3, empty_polyline, _NoBudget()) is None


class _NoBudget:
    def take(self, count: int = 1) -> None:
        return None


def test_write_geo_never_replaces_a_file(tmp_path):
    data = GeoData(source_format="data")
    data.features.append(Feature("Point", (9.0, 45.0), {}))
    existing = tmp_path / "out.geojson"
    existing.write_text("the user's file")
    with pytest.raises(GeoError, match="already exists"):
        write_geo(data, "geojson", tmp_path / "out")
    assert existing.read_text() == "the user's file"
    (tmp_path / "shapes_points.dbf").write_text("keep")
    with pytest.raises(GeoError, match="already exists"):
        write_geo(data, "shp", tmp_path / "shapes")
    written, _ = write_geo(data, "kml", tmp_path / "fresh")
    assert written == [tmp_path / "fresh.kml"] and written[0].is_file()


def test_activity_text_with_an_average_but_no_maximum():
    activity = Activity(sport="running", session=Lap(avg_heart_rate=150, avg_power=200, distance_m=1000, timer_s=300))
    text = describe_activity(GeoData(source_format="FIT", activity=activity))
    assert "Heart rate average 150 bpm; power average 200 W." in text


def test_tcx_of_an_activity_without_times_is_a_geo_error():
    activity = Activity(sport="cycling", samples=[TrackPoint(lat=45.0, lon=9.0), TrackPoint(lat=45.1, lon=9.1)])
    with pytest.raises(GeoError, match="needs times"):
        write_tcx(GeoData(source_format="FIT", activity=activity))
