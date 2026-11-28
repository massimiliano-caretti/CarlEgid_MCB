"""
The Geography tools' schemas are the real contract under strict argument validation (docs/TOOL_MODEL.md): the call
shapes the tools accept (and the tests of the tools use) pass, normalised where the framework normalises; the shapes
run() refuses are refused before the tool runs; geo_compute / geo_raster declare one catalogue entry per operation.
"""

from __future__ import annotations

import pytest

from engine.domains.humanities.geography.tools import (
    GeoComputeTool, GeoEarthquakesTool, GeoIndicatorsTool, GeoPlaceTool, GeoRasterTool, GeoWeatherTool, GeoWebMapTool,
)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_help, operation_specs

SQUARE = [[0, 0], [0, 1], [1, 1], [1, 0]]

ACCEPTED = [
    (GeoComputeTool, {"operation": "dms", "args": {"value": "44°30'15\"N"}}),
    (GeoComputeTool, {"operation": "dms", "args": {"value": -10.5, "axis": "lon"}}),
    (GeoComputeTool, {"operation": "dms", "args": {"lat": 43.8, "lon": 10.5}}),
    (GeoComputeTool, {"operation": "utm", "args": {"lat": "43°50'34.8\"N", "lon": "10°30'9.7\"E"}}),
    (GeoComputeTool, {"operation": "utm", "args": {"zone": 32, "easting": 621000, "northing": 4855000,
                                                   "hemisphere": "N"}}),
    (GeoComputeTool, {"operation": "mgrs", "args": {"latitude": 43.8, "longitude": 10.5, "precision_m": 10}}),
    (GeoComputeTool, {"operation": "mgrs", "args": {"mgrs": "32T PP 12345 67890"}}),
    (GeoComputeTool, {"operation": "distance", "args": {"points": [[43.8, 10.5], {"lat": 43.7, "lon": 10.4}]}}),
    (GeoComputeTool, {"operation": "distance", "args": {"from": [43.8, 10.5], "to": [43.7, 10.4]}}),
    (GeoComputeTool, {"operation": "destination", "args": {"lat": 43.8, "lon": 10.5, "azimuth_deg": 90,
                                                           "distance_m": 1000}}),
    (GeoComputeTool, {"operation": "area", "args": {"polygon": [[43, 10], [43, 12], [44, 12], [44, 10]]}}),
    (GeoComputeTool, {"operation": "area", "args": {"polygon": SQUARE, "holes": [[[0.2, 0.2], [0.2, 0.7],
                                                                                  [0.7, 0.7]]]}}),
    (GeoComputeTool, {"operation": "area", "path": "zones.geojson"}),
    (GeoComputeTool, {"operation": "area", "path": "zones.geojson", "args": {}}),
    (GeoComputeTool, {"operation": "timezone", "args": {"lat": 43.8, "lon": 10.5}}),
    (GeoComputeTool, {"operation": "koppen", "args": {"temperature_c": [7.5] * 12, "precipitation_mm": [60] * 12,
                                                      "latitude": 41.9}}),
    (GeoComputeTool, {"operation": "meteo", "args": {"quantity": "dew_point", "temperature_c": 20,
                                                     "relative_humidity": 50}}),
    (GeoComputeTool, {"operation": "seismic", "args": {"magnitude": 6.3, "compare_to": 5}}),
    (GeoComputeTool, {"operation": "seismic", "args": {"moment_nm": 3.5e18}}),
    (GeoComputeTool, {"operation": "geologic_time", "args": {"age_ma": 70}}),
    (GeoComputeTool, {"operation": "geologic_time", "args": {"unit": "Giurassico"}}),
    (GeoComputeTool, {"operation": "morans_i", "path": "zones.geojson", "args": {"attribute": "v", "k": 4}}),
    (GeoComputeTool, {"operation": "morans_i", "args": {"points": [[0, 0, 1], [0, 1, 2], {"lat": 1, "lon": 1,
                                                                                         "value": 3}, [1, 0, 4]],
                                                        "band_km": 200}}),
    (GeoRasterTool, {"operation": "hillshade", "path": "valley.asc"}),
    (GeoRasterTool, {"operation": "hillshade", "path": "valley.asc", "args": {"azimuth": 270, "altitude": 30}}),
    (GeoRasterTool, {"operation": "info", "path": "valley.asc"}),
    (GeoRasterTool, {"operation": "point", "path": "valley.asc", "args": {"lat": 44.01, "lon": 10.02}}),
    (GeoRasterTool, {"operation": "profile", "path": "valley.asc", "args": {"points": [[44.015, 10.0005],
                                                                                       [44.015, 10.0395]]}}),
    (GeoRasterTool, {"operation": "watershed", "path": "valley.asc", "args": {"lat": 44.0295, "lon": 10.0005}}),
    (GeoRasterTool, {"operation": "ndvi", "red_path": "b04.tif", "nir_path": "b08.tif"}),
    (GeoWeatherTool, {}),
    (GeoWeatherTool, {"mode": "forecast"}),
    (GeoWeatherTool, {"latitude": 43.84, "longitude": 10.5, "days": 2}),
    (GeoWeatherTool, {"mode": "normals", "latitude": 41.9, "longitude": 12.5, "start_year": 2023, "end_year": 2024}),
    (GeoWeatherTool, {"mode": "history", "start": "2024-05-01", "end": "2024-05-03", "place_name": "Bologna"}),
    (GeoEarthquakesTool, {"latitude": 44, "longitude": 10.4, "radius_km": 80, "min_magnitude": 4}),
    (GeoEarthquakesTool, {"bbox": [6, 36, 19, 47], "days": 7, "order": "magnitude", "limit": 20}),
    (GeoPlaceTool, {"query": "Bologna"}),
    (GeoPlaceTool, {"query": "Bologna", "source": "offline", "country": "IT"}),
    (GeoPlaceTool, {"latitude": 43.84, "longitude": 10.5, "limit": 3}),
    (GeoIndicatorsTool, {"countries": "ITA", "indicator": "EN.POP.DNST", "start_year": 2022}),
    (GeoWebMapTool, {"path": "walk.gpx", "title": "Walk"}),
    (GeoWebMapTool, {"data": {"waypoints": [{"name": "A", "lat": 43.8, "lon": 10.5}]}, "background": "none"}),
    (GeoWebMapTool, {"data": {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"v": 1},
                                                                         "geometry": {"type": "Point",
                                                                                      "coordinates": [10.5, 43.8]}}]},
                     "color_by": "v", "classes": 4, "palette": "Blues"}),
    (GeoWebMapTool, {"data": {"tracks": [{"name": "t", "points": [[43.8, 10.5], [43.9, 10.6]]}],
                              "polygons": [[[43, 10], [43, 11], [44, 11]]]}}),
    (GeoWebMapTool, {"photos": ["holiday"]}),
]

REFUSED = [
    (GeoComputeTool, {"operation": "horoscope"}),
    (GeoComputeTool, {"operation": "meteo", "args": {"temperature_c": 20}}),                  # no quantity
    (GeoComputeTool, {"operation": "meteo", "args": {"quantity": "rainbow"}}),
    (GeoComputeTool, {"operation": "destination", "args": {"lat": 43.8, "lon": 10.5}}),       # no azimuth / distance
    (GeoComputeTool, {"operation": "mgrs", "args": {"lat": 1, "lon": 2, "precision_m": 7}}),
    (GeoComputeTool, {"operation": "koppen", "args": {"temperature_c": [1, 2], "precipitation_mm": [1] * 12}}),
    (GeoComputeTool, {"operation": "geologic_time", "args": {"age_ma": 5000}}),
    (GeoRasterTool, {"operation": "hillshade", "path": "valley.asc", "args": {"azimuth": "west"}}),
    (GeoRasterTool, {"operation": "erosion", "path": "valley.asc"}),
    (GeoWeatherTool, {"mode": "weekly"}),
    (GeoWeatherTool, {"mode": "normals", "start_year": 1900}),
    (GeoEarthquakesTool, {"order": "random"}),
    (GeoEarthquakesTool, {"bbox": [6, 36, 19]}),
    (GeoPlaceTool, {"query": "Bologna", "source": "cloud"}),
    (GeoIndicatorsTool, {"countries": "ITA"}),                                                # no indicator
    (GeoWebMapTool, {"path": "walk.gpx", "palette": "Reds"}),
    (GeoWebMapTool, {"path": "walk.gpx", "background": "satellite"}),
]


def _violations(tool_class, arguments):
    return tool_argument_check(tool_class(), arguments, strict=True).violations


@pytest.mark.parametrize("tool_class, arguments", ACCEPTED)
def test_real_call_shapes_pass_strict_validation(tool_class, arguments):
    assert _violations(tool_class, arguments) == [], arguments


@pytest.mark.parametrize("tool_class, arguments", REFUSED)
def test_wrong_shapes_are_refused_before_the_tool_runs(tool_class, arguments):
    assert _violations(tool_class, arguments), arguments


def test_small_model_spellings_are_normalised():
    check = tool_argument_check(GeoComputeTool(), {"operation": "UTM", "args": {"zone": "32", "easting": "621000",
                                                                                "northing": 4855000}}, strict=True)
    assert not check.violations and check.arguments["operation"] == "utm"
    assert check.arguments["args"]["zone"] == 32 and check.arguments["args"]["easting"] == 621000
    weather = tool_argument_check(GeoWeatherTool(), {"mode": "Forecast", "days": "5"}, strict=True)
    assert not weather.violations and weather.arguments == {"mode": "forecast", "days": 5}
    photos = tool_argument_check(GeoWebMapTool(), {"photos": "holiday"}, strict=True)
    assert not photos.violations and photos.arguments["photos"] == ["holiday"]


def test_catalogues_cover_every_operation_the_code_runs():
    for tool in (GeoComputeTool(), GeoRasterTool()):
        specs = operation_specs(tool)
        assert tuple(specs) == tool.OPERATIONS
        assert tool.definition().input_schema["properties"]["operation"]["enum"] == list(tool.OPERATIONS)
        assert all(spec.summary for spec in specs.values())
    assert '"quantity"' in operation_help(GeoComputeTool(), "meteo")
    assert '"snap_cells"' in operation_help(GeoRasterTool(), "watershed")


def test_annotations_state_the_verified_behaviour():
    hints = {tool.name: tool.definition().annotations for tool in (
        GeoComputeTool(), GeoRasterTool(), GeoWeatherTool(), GeoEarthquakesTool(), GeoPlaceTool(),
        GeoIndicatorsTool(), GeoWebMapTool())}
    assert hints["geo_compute"].open_world_hint is False and hints["geo_compute"].read_only_hint is True
    assert hints["geo_raster"].open_world_hint is False and hints["geo_raster"].destructive_hint is False
    for name in ("geo_weather", "geo_earthquakes", "geo_place", "geo_indicators"):
        assert hints[name].open_world_hint is True and hints[name].read_only_hint is True, name
    assert hints["geo_web_map"].destructive_hint is False and hints["geo_web_map"].read_only_hint is False


@pytest.mark.parametrize("tool_class, arguments", [
    (GeoWeatherTool, {"days": 30}),                                         # clamped to 16 by meteo.forecast_url
    (GeoEarthquakesTool, {"limit": 1000, "days": 50000, "radius_km": 30000}),   # clamped by seismo.query_url
    (GeoPlaceTool, {"query": "Roma", "limit": 50}),                         # clamped to 20
    (GeoRasterTool, {"operation": "profile", "path": "dem.asc",
                     "args": {"points": [[45, 9], [46, 10]], "samples": 9000}}),    # clamped to 5000
    (GeoWebMapTool, {"path": "walk.gpx", "color_by": "x", "classes": 9}),   # clamped to the palette's colours
    (GeoComputeTool, {"operation": "morans_i", "args": {"points": [[45, 9, 1], [45, 10, 2], [46, 9, 3],
                                                                   [46, 10, 4]], "k": 50, "permutations": 20000}}),
])
def test_values_the_code_clamps_are_not_refused(tool_class, arguments):
    assert _violations(tool_class, arguments) == [], arguments
