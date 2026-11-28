"""
Geography: projected geographic files are reprojected to WGS84 instead of refused (engine/domains/humanities/geography/reproject.py):

  - UTM on WGS84 / ETRS89 / RDN2008 (EPSG codes, names, ESRI WKT) and Web Mercator converted built in, without pyproj;
    expected values computed independently (the meridian arc at 45°, the Web Mercator formula);
  - other datums (ED50, Monte Mario) refused with the pyproj install hint unless pyproj is in the engine;
  - geo_compute area / morans_i and geo_web_map read a projected GeoJSON / shapefile and say how it was converted.
"""

from __future__ import annotations

import asyncio
import json
import math

import pytest

from engine.formats.geodata.model import Feature, GeoData
from engine.domains.humanities.geography import GeographyError
from engine.domains.humanities.geography import reproject
from tests.unit.domains.humanities.geography.test_geography_agent import context_for, run

MERIDIAN_ARC_45 = 4_984_944.378           # WGS84 meridian distance equator -> 45° N (m), published value
ETRS_UTM32_WKT = ('PROJCS["ETRS_1989_UTM_Zone_32N",GEOGCS["GCS_ETRS_1989",DATUM["D_ETRS_1989",SPHEROID["GRS_1980",'
                  '6378137.0,298.257222101]],PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]],'
                  'PROJECTION["Transverse_Mercator"],PARAMETER["False_Easting",500000.0],PARAMETER["False_Northing",'
                  '0.0],PARAMETER["Central_Meridian",9.0],PARAMETER["Scale_Factor",0.9996],PARAMETER['
                  '"Latitude_Of_Origin",0.0],UNIT["Meter",1.0]]')
TM_ONLY_WKT = ETRS_UTM32_WKT.replace("ETRS_1989_UTM_Zone_32N", "Custom TM")
ED50_WKT = ETRS_UTM32_WKT.replace("ETRS_1989_UTM_Zone_32N", "ED50 / UTM zone 32N").replace(
    "D_ETRS_1989", "D_European_1950")


@pytest.fixture(autouse=True)
def no_pyproj(monkeypatch):
    """The built-in path is what these tests check (pyproj may or may not be in the engine of a machine)."""
    monkeypatch.setattr(reproject, "_pyproj_converter", lambda crs, wkt: None)


def _data(crs="", wkt="", coords=((500000.0, 0.0),)):
    data = GeoData(source_format="test", crs=crs, crs_wkt=wkt, planar=True)
    data.features = [Feature("Point", c, {}) for c in coords]
    return data


@pytest.mark.parametrize("crs,wkt", [("EPSG:32632", ""), ("urn:ogc:def:crs:EPSG::32632", ""),
                                     ("WGS 84 / UTM zone 32N", ""), ("EPSG:25832", ""), ("EPSG:7791", ""),
                                     ("ETRS_1989_UTM_Zone_32N", ETRS_UTM32_WKT), ("Custom TM", TM_ONLY_WKT)])
def test_utm_zone_32_recognised_and_converted(crs, wkt):
    data = _data(crs, wkt, ((500000.0, 0.0), (500000.0, MERIDIAN_ARC_45 * 0.9996)))
    notes = reproject.to_lon_lat(data)
    (lon0, lat0), (lon1, lat1) = data.features[0].coords, data.features[1].coords
    assert abs(lon0 - 9) < 1e-9 and abs(lat0) < 1e-9
    assert abs(lon1 - 9) < 1e-9 and abs(lat1 - 45) < 1e-5            # ~1 m
    assert not data.planar and data.crs.startswith("WGS 84 (from") and "UTM zone 32N" in notes[0]


def test_south_hemisphere_and_axis_order():
    south = _data("EPSG:32733", coords=((500000.0, 10_000_000.0),))
    reproject.to_lon_lat(south)
    assert south.features[0].coords == pytest.approx((15.0, 0.0), abs=1e-9)
    swapped = _data("RDN2008 / UTM zone 32N (N-E)", coords=((MERIDIAN_ARC_45 * 0.9996, 500000.0),))
    notes = reproject.to_lon_lat(swapped)
    assert swapped.features[0].coords == pytest.approx((9.0, 45.0), abs=1e-5) and "northing-easting" in notes[0]


def test_web_mercator_inverse():
    y45 = 6378137.0 * math.log(math.tan(math.pi / 4 + math.radians(45) / 2))
    data = _data("EPSG:3857", coords=((6378137.0 * math.radians(10), y45, 12.0),))
    reproject.to_lon_lat(data)
    assert data.features[0].coords == pytest.approx((10.0, 45.0, 12.0), abs=1e-9)   # the height kept


@pytest.mark.parametrize("crs,wkt", [("ED50 / UTM zone 32N", ED50_WKT), ("Monte Mario / Italy zone 1", ""),
                                     ("EPSG:3003", ""), ("unknown", "")])
def test_other_datums_refused_without_pyproj(crs, wkt):
    data = _data(crs, wkt)
    with pytest.raises(GeographyError, match="only with pyproj"):
        reproject.to_lon_lat(data)
    assert data.planar and data.features[0].coords == (500000.0, 0.0)          # untouched


def test_out_of_zone_values_refused():
    with pytest.raises(GeographyError, match="not a UTM"):
        reproject.to_lon_lat(_data("EPSG:32632", coords=((9e9, 1.0),)))


def test_pyproj_used_when_installed(monkeypatch):
    calls = []

    def fake(crs, wkt):
        calls.append((crs, wkt))
        return (lambda x, y: (x / 1000, y / 1000)), "Monte Mario / Italy zone 1"
    monkeypatch.setattr(reproject, "_pyproj_converter", fake)
    data = _data("EPSG:3003", coords=((10_000.0, 44_000.0),))
    notes = reproject.to_lon_lat(data)
    assert calls == [("EPSG:3003", "")] and data.features[0].coords == (10.0, 44.0) and "pyproj" in notes[0]


def _square_utm(tmp_path, crs="EPSG:32632"):
    """A 10 km x 10 km square in UTM 32N near Bologna, as GeoJSON with a 2008 "crs" member."""
    e, n = 620_000.0, 4_850_000.0
    ring = [[e, n], [e + 10_000, n], [e + 10_000, n + 10_000], [e, n + 10_000], [e, n]]
    path = tmp_path / "square_utm.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": crs}},
                                "features": [{"type": "Feature", "properties": {"v": 1},
                                              "geometry": {"type": "Polygon", "coordinates": [ring]}}]}))
    return path


def test_geo_compute_area_of_a_projected_file(services, tmp_path):
    from engine.domains.humanities.geography.tools import GeoComputeTool

    path = _square_utm(tmp_path)
    result = run(GeoComputeTool(), {"operation": "area", "path": str(path), "args": {}}, context_for(services))
    assert result.ok, result.output
    area = float(result.output.split('"area_km2": ')[1].split(",")[0].split("}")[0])
    # 100 km² of grid; the UTM scale factor near 621 km easting is ~0.99974 -> true area ~ 100 / 0.99974² ≈ 100.05
    assert 99.5 < area < 100.6
    assert "UTM zone 32N" in result.output


def test_projected_file_with_other_datum_gives_install_hint(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.humanities.geography.tools import GeoComputeTool

    monkeypatch.setattr(dependencies, "_engine_module", lambda name: False)
    dependencies.clear_cache()
    path = _square_utm(tmp_path, "EPSG:3003")
    result = run(GeoComputeTool(), {"operation": "area", "path": str(path), "args": {}}, context_for(services))
    assert not result.ok and "pyproj" in result.output and "pip install pyproj" in result.output


def test_web_map_of_a_projected_file(services, tmp_path):
    from engine.domains.humanities.geography.tools import GeoWebMapTool

    path = _square_utm(tmp_path)
    context = context_for(services)
    result = run(GeoWebMapTool(), {"path": str(path), "background": "none"}, context)
    assert result.ok, result.output
    assert "reprojected from UTM zone 32N" in result.output
    page = result.files[0].read_text()
    assert "10.5" in page or "10.4" in page                                  # longitudes, not metres
    assert json.loads(path.read_text())["crs"]["properties"]["name"] == "EPSG:32632"     # the source untouched


def test_dependency_declared_with_hints():
    from engine.domains.framework import dependencies, registry

    dep = next(d for d in registry.get("geography").dependencies if d.key == "pyproj_engine")
    for os_name in ("linux", "windows", "macos"):
        assert "pip install pyproj" in dependencies.missing_message(dep, os_name)
    asyncio.run(asyncio.sleep(0))
