"""
TopoJSON, WKT and CSV / TSV geographic data (engine/formats/geodata/textgeo.py through read_geo / write_geo):

  - TopoJSON: quantized delta arcs decoded with the transform (values worked out by hand), reversed arcs (~i), the
    joint point of two arcs kept once, a polygon whose ring is two arcs, properties / id / layer, a .json Topology;
  - WKT / EWKT: every geometry kind, Z / M / ZM, both MULTIPOINT spellings, EMPTY, SRID prefix, errors named;
  - CSV: lat / lon columns with a decimal comma and ";" separator, Darwin Core names, a WKT column, rows without
    coordinates skipped and counted, x / y planar data, a table without coordinates refused;
  - writers: CSV / WKT / TopoJSON round trips keep the geometries (and the attributes where the format holds them).
"""

from __future__ import annotations

import json

import pytest

from engine.formats.geodata.files import is_geo_file, read_geo, write_geo
from engine.formats.geodata.model import GeoError
from engine.formats.geodata.textgeo import geometry_to_wkt, parse_wkt, topology_to_geojson

TOPOLOGY = {
    "type": "Topology",
    "transform": {"scale": [0.5, 0.25], "translate": [10.0, 40.0]},
    # arc 0: quantized (0,0) (2,0) (2,4) -> (10, 40) (11, 40) (11, 41); arc 1: (2,4) (0,4) (0,0) -> (11,41) (10,41) (10,40)
    "arcs": [[[0, 0], [2, 0], [0, 4]], [[2, 4], [-2, 0], [0, -4]]],
    "objects": {
        "regions": {"type": "GeometryCollection", "geometries": [
            {"type": "Polygon", "arcs": [[0, 1]], "properties": {"name": "square", "pop": 7}, "id": "A"},
            {"type": "LineString", "arcs": [~1], "properties": {"name": "back"}},
        ]},
        "towns": {"type": "Point", "coordinates": [4, 8], "properties": {"name": "town"}},
    },
}


def test_topojson_arcs_decoded_with_the_transform_and_joined_once(tmp_path):
    collection = topology_to_geojson(TOPOLOGY)
    square, back, town = collection["features"]
    assert square["geometry"]["coordinates"] == [[[10.0, 40.0], [11.0, 40.0], [11.0, 41.0], [10.0, 41.0],
                                                  [10.0, 40.0]]]        # 3 + 3 points, the joint once: closed ring
    assert square["properties"] == {"name": "square", "pop": 7, "layer": "regions"} and square["id"] == "A"
    assert back["geometry"]["coordinates"] == [[10.0, 40.0], [10.0, 41.0], [11.0, 41.0]]      # arc 1 reversed
    assert town["geometry"] == {"type": "Point", "coordinates": [12.0, 42.0]}                  # 4 * 0.5 + 10
    path = tmp_path / "regions.topojson"
    path.write_text(json.dumps(TOPOLOGY))
    data = read_geo(path)
    assert data.source_format == "TopoJSON" and len(data.features) == 3 and is_geo_file(path)
    as_json = tmp_path / "regions.json"
    as_json.write_text(json.dumps(TOPOLOGY))
    assert read_geo(as_json).source_format == "TopoJSON"
    with pytest.raises(GeoError, match="arc index"):
        topology_to_geojson({"type": "Topology", "arcs": [], "objects": {"x": {"type": "LineString", "arcs": [3]}}})


def test_wkt_every_kind_and_dimension():
    (point,) = parse_wkt("SRID=4326;POINT Z (1 2 3)")
    assert point == {"type": "Point", "coordinates": [1.0, 2.0, 3.0]}
    assert parse_wkt("POINT M (1 2 9)")[0]["coordinates"] == [1.0, 2.0]                     # the measure dropped
    assert parse_wkt("POINTZM (1 2 3 4)")[0]["coordinates"] == [1.0, 2.0, 3.0]
    assert parse_wkt("MULTIPOINT ((1 2), (3 4))") == parse_wkt("MULTIPOINT (1 2, 3 4)")
    polygon = parse_wkt("POLYGON ((0 0, 4 0, 4 4, 0 0), (1 1, 2 1, 2 2, 1 1))")[0]
    assert polygon["type"] == "Polygon" and len(polygon["coordinates"]) == 2
    multi = parse_wkt("MULTIPOLYGON (((0 0, 1 0, 1 1, 0 0)), ((5 5, 6 5, 6 6, 5 5)))")[0]
    assert len(multi["coordinates"]) == 2 and multi["coordinates"][1][0][0] == [5.0, 5.0]
    collection = parse_wkt("GEOMETRYCOLLECTION (POINT (1 2), LINESTRING (0 0, 1e1 -2.5E0))")[0]
    assert collection["geometries"][1]["coordinates"] == [[0.0, 0.0], [10.0, -2.5]]
    assert len(parse_wkt("POINT (1 2)\nLINESTRING EMPTY\nPOINT (3 4);POINT (5 6)")) == 3
    for bad, words in (("CIRCLE (1 2)", "unknown geometry"), ("POINT (1)", "x and y"), ("POINT (1 2", "expected")):
        with pytest.raises(GeoError, match=words):
            parse_wkt(bad)
    assert geometry_to_wkt(polygon) == "POLYGON ((0 0, 4 0, 4 4, 0 0), (1 1, 2 1, 2 2, 1 1))"


def test_wkt_file(tmp_path):
    path = tmp_path / "shapes.wkt"
    path.write_text("POINT (9.19 45.46)\nLINESTRING (9 45, 9 45.01)\n")
    data = read_geo(path)
    assert data.source_format == "WKT" and len(data.features) == 2 and is_geo_file(path)


def test_csv_points_with_decimal_comma_and_skipped_rows(tmp_path):
    path = tmp_path / "stations.csv"
    path.write_text("Nome;Latitudine;Longitudine;Quota\nMilano;45,4642;9,1900;120\nRoma;41,9028;12,4964;21\n"
                    "Senza;;;0\n", encoding="utf-8")
    data = read_geo(path)
    assert data.source_format == "CSV" and len(data.features) == 2 and not data.planar
    milano = data.features[0]
    assert milano.coords == pytest.approx((9.19, 45.4642))
    assert milano.properties["Quota"] == 120 and milano.properties["Nome"] == "Milano"
    assert any("1 rows without readable coordinates" in note for note in data.notes)
    assert not is_geo_file(path)                    # a table is read only when a geographic tool is asked to

    gbif = tmp_path / "occurrences.tsv"
    gbif.write_text("species\tdecimalLatitude\tdecimalLongitude\nParus major\t44.5\t11.3\n", encoding="utf-8")
    assert read_geo(gbif).features[0].properties == {"species": "Parus major"}

    planar = tmp_path / "survey.csv"
    planar.write_text("id,x,y\n1,500000,4500000\n", encoding="utf-8")
    assert read_geo(planar).planar

    shapes = tmp_path / "shapes.csv"
    shapes.write_text('name,WKT\nfield,"POLYGON ((9 45, 9.01 45, 9.01 45.01, 9 45))"\n', encoding="utf-8")
    assert read_geo(shapes).features[0].kind == "Polygon"

    with pytest.raises(GeoError, match="no latitude / longitude columns"):
        (tmp_path / "plain.csv").write_text("a,b\n1,2\n")
        read_geo(tmp_path / "plain.csv")


@pytest.mark.parametrize("fmt", ["csv", "wkt", "topojson"])
def test_writers_round_trip(tmp_path, fmt):
    source = tmp_path / "regions.topojson"
    source.write_text(json.dumps(TOPOLOGY))
    data = read_geo(source)
    written, notes = write_geo(data, fmt, tmp_path / "out" / "regions")
    back = read_geo(written[0])
    assert [f.kind for f in back.features] == [f.kind for f in data.features]
    assert back.features[0].coords == data.features[0].coords == [[(10.0, 40.0), (11.0, 40.0), (11.0, 41.0),
                                                                    (10.0, 41.0), (10.0, 40.0)]]
    if fmt == "wkt":
        assert notes and "attributes" in notes[0]
    else:
        assert back.features[0].properties.get("name") == "square"
    with pytest.raises(GeoError, match="already exists"):
        write_geo(data, fmt, tmp_path / "out" / "regions")
