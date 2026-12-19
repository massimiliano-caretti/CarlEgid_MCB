"""
The computations of the Geography agent (engine/domains/humanities/geography), checked against values computed independently:

  - coordinates: DMS parsing / formatting, UTM (a published survey value, the central meridian, round trips in both
    hemispheres, the Norway / Svalbard zones), MGRS both ways, Vincenty against Vincenty's own test line (Flinders
    Peak - Buninyong), geodesic areas against the closed-form area of an ellipsoidal graticule cell;
  - climate: Köppen classes of well-known climates in both hemispheres, monthly normals from a daily series;
  - meteorology, seismology and the geologic time scale: textbook values;
  - rasters: ESRI ASCII, SRTM .hgt and GeoTIFF readers, slope / aspect of a known plane, profiles, hillshade,
    watersheds of a two-valley terrain, NDVI;
  - Moran's I against a hand-computed case; places (GeoNames dump, Nominatim and World Bank answers); web maps
    (choropleth classes, a safe page) and EXIF GPS of a photo.
"""

from __future__ import annotations

import json
import math
import zipfile

import numpy as np
import pytest
from PIL import Image, TiffImagePlugin

from engine.domains.humanities.geography import GeographyError


# --------------------------------------------------------------------------- #
# Coordinates
# --------------------------------------------------------------------------- #

def test_dms_parse_and_format():
    from engine.domains.humanities.geography.coords import format_dm, format_dms, parse_angle

    assert parse_angle("44°30'15.2\"N") == pytest.approx(44.504222, abs=1e-6)
    assert parse_angle("10 30 W") == -10.5 and parse_angle("10 30 O") == -10.5
    assert parse_angle("S 33° 51.4'") == pytest.approx(-33.856667, abs=1e-6)
    assert parse_angle(-12.25) == -12.25 and parse_angle("12,5") == 12.5
    assert format_dms(44.504222) == "44°30'15.20\"N" and format_dms(-10.5, "lon") == "10°30'00.00\"W"
    assert format_dm(-33.856667, "lat") == "33°51.400'S"
    with pytest.raises(GeographyError):
        parse_angle("44 75 N")
    with pytest.raises(GeographyError):
        parse_angle("north of here")


def test_utm_reference_values_and_round_trips():
    from engine.domains.humanities.geography.coords import from_utm, parse_angle, to_utm, utm_zone

    # Eiffel Tower, 48°51'29.5"N 2°17'40.2"E: 31U 448252 5411933 (published, to the metre)
    eiffel = to_utm(parse_angle("48°51'29.5\"N"), parse_angle("2°17'40.2\"E"))
    assert (eiffel["zone"], eiffel["band"]) == (31, "U")
    assert abs(eiffel["easting"] - 448252) < 1.5 and abs(eiffel["northing"] - 5411933) < 1.5
    centre = to_utm(0, 3)
    assert centre["easting"] == pytest.approx(500000, abs=1e-6) and centre["northing"] == pytest.approx(0, abs=1e-6)
    assert centre["scale"] == pytest.approx(0.9996) and centre["convergence_deg"] == 0
    for lat, lon in ((44.4949, 11.3426), (-33.8568, 151.2153), (64.1466, -21.9426), (-54.8, -68.3), (0.5, 179.9)):
        utm = to_utm(lat, lon)
        back = from_utm(utm["zone"], utm["easting"], utm["northing"], utm["hemisphere"])
        assert back[0] == pytest.approx(lat, abs=1e-8) and back[1] == pytest.approx(lon, abs=1e-8)
        assert from_utm(utm["zone"], utm["easting"], utm["northing"], utm["band"])[0] == pytest.approx(lat, abs=1e-8)
    assert utm_zone(60, 5) == 32 and utm_zone(78, 15) == 33 and utm_zone(78, 8) == 31 and utm_zone(44.5, 11.3) == 32
    with pytest.raises(GeographyError):
        to_utm(85, 0)


def test_mgrs_both_ways():
    from engine.domains.humanities.geography.coords import from_mgrs, to_mgrs

    assert to_mgrs(48.8582, 2.2945).startswith("31U DQ 48251 1")
    point = from_mgrs("31U DQ 48251 11932")
    assert (point["easting"], point["northing"]) == (448251, 5411932)
    assert point["lat"] == pytest.approx(48.85819, abs=1e-4) and point["lon"] == pytest.approx(2.29449, abs=1e-4)
    for lat, lon in ((44.4949, 11.3426), (-33.8568, 151.2153), (-0.5, 36.8), (70.0, 25.0)):
        back = from_mgrs(to_mgrs(lat, lon))
        assert back["lat"] == pytest.approx(lat, abs=2e-5) and back["lon"] == pytest.approx(lon, abs=2e-5)
    assert to_mgrs(44.4949, 11.3426, 1000) == to_mgrs(44.4949, 11.3426)[:6] + " " + to_mgrs(44.4949, 11.3426)[7:9] + \
        " " + to_mgrs(44.4949, 11.3426)[13:15]
    assert from_mgrs("32TPP1234")["precision_m"] == 1000
    with pytest.raises(GeographyError):
        from_mgrs("hello")


def test_vincenty_against_the_published_test_line():
    from engine.domains.humanities.geography.coords import compass_point, direct, inverse

    # Flinders Peak -> Buninyong (Vincenty 1975; Geoscience Australia): 54,972.271 m, 306°52'05.37", final 307°10'25.07"
    flinders = (-(37 + 57 / 60 + 3.72030 / 3600), 144 + 25 / 60 + 29.52440 / 3600)
    buninyong = (-(37 + 39 / 60 + 10.15610 / 3600), 143 + 55 / 60 + 35.38390 / 3600)
    line = inverse(*flinders, *buninyong)
    assert line["distance_m"] == pytest.approx(54972.271, abs=0.001)
    assert line["azimuth1_deg"] == pytest.approx(306 + 52 / 60 + 5.37 / 3600, abs=1e-5)
    assert line["azimuth2_deg"] == pytest.approx(307 + 10 / 60 + 25.07 / 3600, abs=1e-5)
    reached = direct(*flinders, line["azimuth1_deg"], line["distance_m"])
    assert reached["lat"] == pytest.approx(buninyong[0], abs=1e-8) and reached["lon"] == pytest.approx(buninyong[1], abs=1e-8)
    assert compass_point(306.87) == "NW" and compass_point(0) == "N" and compass_point(350) == "N"
    assert inverse(10, 10, 10, 10)["distance_m"] == 0



@pytest.mark.parametrize("points, metres, azimuth", [
    # reference values: Karney's algorithm (GeographicLib, through pyproj's Geod "WGS84"), to 0.1 mm
    ((0, 0, 0.5, 179.7), 19_944_127.4208, 15.55688),
    ((10, 20, -10.2, -160.1), 19_981_121.5978, 172.79576),
    ((45, 10, -44.9, -170.2), 19_990_063.1450, 20.27706),
    ((1, 0, -1, 179.9), 20_003_008.4215, None),          # symmetric: 9.547° and 170.453° tie
    ((0, 0, 0, 180), 20_003_931.4586, None),          # twice the meridian quadrant 10,001,965.7293 m (either pole)
    ((0, 0, 0, 179.5), 19_980_861.9089, None),        # two geodesics of equal length, north and south
])
def test_nearly_antipodal_points_are_solved_on_the_ellipsoid(points, metres, azimuth):
    from engine.domains.humanities.geography.coords import direct, inverse

    line = inverse(*points)
    assert "great circle" not in line["method"] and "nearly antipodal" in line["method"]
    assert line["distance_m"] == pytest.approx(metres, abs=0.001)        # the sphere was up to 11 km off
    if azimuth is not None:
        assert line["azimuth1_deg"] == pytest.approx(azimuth, abs=1e-4)
    reached = direct(points[0], points[1], line["azimuth1_deg"], line["distance_m"])
    assert reached["lat"] == pytest.approx(points[2], abs=1e-7)
    assert (reached["lon"] - points[3] + 180) % 360 - 180 == pytest.approx(0, abs=1e-7)


def _cell_area_km2(lat1: float, lat2: float, dlon: float) -> float:
    """Closed-form area of a graticule cell on the WGS84 ellipsoid (independent of the module's method)."""
    a, f = 6378137.0, 1 / 298.257223563
    e2 = f * (2 - f)
    e = math.sqrt(e2)
    b2 = a * a * (1 - e2)

    def zone(phi):
        s = math.sin(math.radians(phi))
        return b2 * (s / (2 * (1 - e2 * s * s)) + math.log((1 + e * s) / (1 - e * s)) / (4 * e))
    return math.radians(dlon) * (zone(lat2) - zone(lat1)) / 1e6


def test_polygon_area_on_the_ellipsoid():
    from engine.domains.humanities.geography.coords import polygon_area_m2

    def cell(west, south, east, north, steps=2000):
        """A graticule cell whose top and bottom edges follow the parallels (densified)."""
        bottom = [(west + (east - west) * i / steps, south) for i in range(steps + 1)]
        top = [(east - (east - west) * i / steps, north) for i in range(steps + 1)]
        return bottom + top

    # edges are geodesics: a densified cell is the graticule cell of the ellipsoid (closed form)
    assert polygon_area_m2(cell(0, 0, 1, 1)) / 1e6 == pytest.approx(_cell_area_km2(0, 1, 1), rel=1e-6)
    assert polygon_area_m2(cell(10, 43, 12, 44)) / 1e6 == pytest.approx(_cell_area_km2(43, 44, 2), rel=1e-6)
    # four corners only: the top / bottom edges are great circles, not parallels (a slightly different area)
    corners = [(10, 43), (12, 43), (12, 44), (10, 44)]
    graticule = polygon_area_m2(cell(10, 43, 12, 44))
    assert polygon_area_m2(corners) != graticule and polygon_area_m2(corners) == pytest.approx(graticule, rel=1e-3)
    # the octant of the sphere (equator, two meridians): exactly an eighth of the authalic sphere
    from engine.domains.humanities.geography.coords import AUTHALIC_RADIUS_M
    assert polygon_area_m2([(0, 0), (90, 0), (0, 90)]) == pytest.approx(
        4 * math.pi * AUTHALIC_RADIUS_M ** 2 / 8, rel=1e-12)
    assert polygon_area_m2(list(reversed(corners))) == polygon_area_m2(corners)
    assert polygon_area_m2([(0, 0), (1, 1)]) == 0


# --------------------------------------------------------------------------- #
# Climate, meteorology, seismology, geologic time
# --------------------------------------------------------------------------- #

ROME = ([7.5, 8.2, 10.2, 12.6, 16.9, 20.8, 23.7, 24.0, 20.5, 16.4, 11.7, 8.6],
        [67, 73, 58, 81, 53, 34, 19, 37, 73, 113, 111, 81])
CAIRO = ([14, 15, 17.5, 21, 24.5, 27, 28, 28, 26, 23.5, 19, 15.5], [5, 4, 4, 1, 0, 0, 0, 0, 0, 1, 3, 5])
MOSCOW = ([-6.5, -6.7, -1, 6.7, 13.2, 17, 19.2, 17, 11.3, 5.6, -1.2, -4.9],
          [52, 41, 35, 37, 49, 80, 85, 82, 68, 71, 55, 52])
SINGAPORE = ([26.5, 27.1, 27.5, 28.0, 28.3, 28.3, 27.9, 27.9, 27.6, 27.6, 26.9, 26.4],
             [242, 162, 186, 179, 172, 162, 158, 176, 169, 194, 256, 288])
SYDNEY = ([23, 23, 22, 19, 16, 14, 13, 14, 16, 18, 20, 22], [100, 120, 130, 128, 100, 130, 70, 80, 60, 75, 85, 78])
BARROW = ([-25, -27, -26, -18, -6, 2, 5, 4, -1, -10, -18, -23], [4, 4, 3, 4, 4, 8, 25, 25, 15, 10, 6, 4])


@pytest.mark.parametrize("data,latitude,expected", [
    (ROME, 41.9, "Csa"), (CAIRO, 30.0, "BWh"), (MOSCOW, 55.8, "Dfb"), (SINGAPORE, 1.3, "Af"),
    (SYDNEY, -33.9, "Cfa"), (BARROW, 71.3, "ET"),
])
def test_koppen_classes(data, latitude, expected):
    from engine.domains.humanities.geography.climate import koppen

    result = koppen(*data, latitude=latitude)
    assert result["class"] == expected, result
    assert result["name"] and "Peel" in result["method"]


def test_koppen_inputs_and_the_original_boundary():
    from engine.domains.humanities.geography.climate import koppen

    with pytest.raises(GeographyError):
        koppen([1] * 11, [1] * 12)
    with pytest.raises(GeographyError):
        koppen([1] * 12, [-1] * 12)
    cool = ([-2, -1, 3, 8, 13, 17, 19, 19, 15, 10, 4, 0], [60] * 12)
    assert koppen(*cool)["class"].startswith("D") and koppen(*cool, cold_threshold_c=-3)["class"].startswith("C")


def test_monthly_normals_from_daily_series():
    from datetime import date, timedelta

    from engine.domains.humanities.geography.climate import monthly_normals

    days, temps, rain = [], [], []
    day = date(2020, 1, 1)
    while day <= date(2021, 12, 31):
        days.append(day.isoformat())
        temps.append(float(day.month))                # mean of month m = m
        rain.append(1.0 if day.year == 2020 else 3.0)  # monthly total = days x 1 or x 3 -> mean = 2 x days
        day += timedelta(days=1)
    normals = monthly_normals(days, temps, rain)
    assert normals["temperature_c"] == [float(m) for m in range(1, 13)]
    assert normals["precipitation_mm"][0] == 62.0 and normals["precipitation_mm"][1] == pytest.approx((29 + 28 * 3) / 2)
    assert normals["years"] == "2020-2021" and normals["incomplete_months_skipped"] == 0
    with pytest.raises(GeographyError):
        monthly_normals(days[:40], temps[:40], rain[:40])


def test_meteorological_calculations():
    from engine.domains.humanities.geography import meteo

    assert meteo.dew_point(20, 50) == pytest.approx(9.26, abs=0.01)
    assert meteo.relative_humidity(20, meteo.dew_point(20, 50)) == pytest.approx(50, abs=1e-9)
    assert meteo.heat_index((90 - 32) * 5 / 9, 70) * 9 / 5 + 32 == pytest.approx(105.9, abs=0.5)   # NWS table: 106 °F
    assert meteo.wind_chill(-10, 20) == pytest.approx(-17.9, abs=0.05) and meteo.wind_chill(15, 20) is None
    assert meteo.beaufort(10.0) == (5, "fresh breeze") and meteo.beaufort(40)[0] == 12 and meteo.beaufort(0.2)[0] == 0
    isa = meteo.standard_atmosphere(1000)
    assert isa["temperature_c"] == 8.5 and isa["pressure_hpa"] == pytest.approx(898.75, abs=0.05)
    assert meteo.sea_level_pressure(1013.25 * (1 - 2.25577e-5 * 500) ** 5.25588, 500, 15 - 3.25) == \
        pytest.approx(1013.25, abs=0.5)
    assert meteo.cloud_base_m(25, 15) == 1250 and meteo.potential_temperature(20, 1000) == pytest.approx(20)
    assert meteo.calculate("humidex", {"temperature_c": 30, "dew_point_c": 15})["humidex"] == pytest.approx(34.0, abs=0.5)
    with pytest.raises(GeographyError):
        meteo.calculate("dew_point", {"temperature_c": 20})
    assert meteo.describe_code(95) == "thunderstorm"


def test_open_meteo_urls_and_summary():
    from urllib.parse import parse_qs, urlparse

    from engine.domains.humanities.geography import meteo

    query = parse_qs(urlparse(meteo.forecast_url(43.84, 10.5, 30, hourly=True)).query)
    assert query["forecast_days"] == ["16"] and "hourly" in query and query["timezone"] == ["auto"]
    archive = parse_qs(urlparse(meteo.archive_url(43.84, 10.5, "2015-01-01", "2024-12-31")).query)
    assert archive["start_date"] == ["2015-01-01"] and "precipitation_sum" in archive["daily"][0]
    answer = {"latitude": 43.84, "longitude": 10.5, "timezone": "Europe/Rome",
              "current": {"temperature_2m": 18.2, "weather_code": 3}, "current_units": {"temperature_2m": "°C"},
              "daily": {"time": ["2026-10-10", "2026-10-11"], "temperature_2m_max": [21.0, 19.5], "weather_code": [61, 0]},
              "daily_units": {"temperature_2m_max": "°C"}}
    summary = meteo.summarise_forecast(answer)
    assert summary["current"]["weather"] == "overcast" and summary["daily"][0]["weather"] == "slight rain"
    assert summary["daily"][1]["temperature_2m_max"] == 19.5
    with pytest.raises(GeographyError):
        meteo.summarise_forecast({"error": True, "reason": "bad latitude"})


def test_seismology():
    from urllib.parse import parse_qs, urlparse

    from engine.domains.humanities.geography import seismo

    six = seismo.magnitude_facts({"magnitude": 6, "compare_to": 5})
    assert six["energy_j"] == pytest.approx(10 ** 13.8, rel=1e-3)
    assert six["comparison"]["amplitude_ratio"] == 10 and six["comparison"]["energy_ratio"] == pytest.approx(31.62, abs=0.01)
    assert seismo.magnitude_facts({"moment_nm": 1e18})["mw"] == pytest.approx(5.93, abs=0.005)
    assert seismo.mw_from_moment(seismo.moment_from_mw(7.3)) == pytest.approx(7.3)
    query = parse_qs(urlparse(seismo.query_url({"latitude": 43.8, "longitude": 10.5, "radius_km": 100,
                                                "min_magnitude": 4, "starttime": "2026-01-01", "limit": 9999})).query)
    assert query["maxradiuskm"] == ["100.0"] and query["minmagnitude"] == ["4.0"] and query["limit"] == ["500"]
    assert query["format"] == ["geojson"] and query["starttime"] == ["2026-01-01"]
    assert "starttime" in parse_qs(urlparse(seismo.query_url({"days": 7})).query)
    with pytest.raises(GeographyError):
        seismo.query_url({"order": "random"})
    events = seismo.parse_events({"features": [{"id": "us7000", "geometry": {"coordinates": [13.4, 42.3, 9.5]},
                                                "properties": {"mag": 6.1, "magType": "mww", "place": "L'Aquila",
                                                               "time": 1238975442000, "url": "https://x"}}]})
    assert events[0]["time_utc"] == "2009-04-05T23:50:42+00:00" and events[0]["depth_km"] == 9.5
    # the length of a list that reached the limit is not the number of earthquakes: said so
    assert seismo.limit_of({}) == 100 and seismo.limit_of({"limit": 9999}) == 500
    assert seismo.count_summary(events, 100) == {"count": 1, "limit": 100, "complete": True}
    full = seismo.count_summary(events * 20, 20, "magnitude")
    assert full["complete"] is False and full["count"] == 20 and "the 20 largest events" in full["note"]


def test_geologic_time_scale():
    from engine.domains.humanities.geography import geotime

    kt = geotime.at_age(66.5)
    assert kt["period"]["name"] == "Cretaceous" and kt["era"]["name"] == "Mesozoic"
    assert kt["eon"]["name"] == "Phanerozoic" and kt["epoch"]["name"] == "Late Cretaceous"
    assert geotime.at_age(66.0)["period"]["name"] == "Paleogene"         # a boundary belongs to the younger unit
    assert geotime.at_age(0.005)["epoch"]["name"] == "Holocene" and geotime.at_age(0)["period"]["name"] == "Quaternary"
    assert geotime.at_age(3000)["era"]["name"] == "Mesoarchean" and "ICS" in kt["source"]
    jurassic = geotime.unit("Giurassico")
    assert (jurassic["base_ma"], jurassic["top_ma"]) == (201.3, 145.0) and "Late Jurassic" in jurassic["children"]
    assert geotime.unit("cenozoic")["children"] == ["Quaternary", "Neogene", "Paleogene"]
    with pytest.raises(GeographyError):
        geotime.at_age(5000)
    with pytest.raises(GeographyError):
        geotime.unit("Jurassic Park")


# --------------------------------------------------------------------------- #
# Rasters
# --------------------------------------------------------------------------- #

def _asc(path, values, cell=100.0, x0=600000.0, y0=4800000.0, nodata=-9999):
    rows, cols = values.shape
    header = f"ncols {cols}\nnrows {rows}\nxllcorner {x0}\nyllcorner {y0}\ncellsize {cell}\nNODATA_value {nodata}\n"
    path.write_text(header + "\n".join(" ".join(f"{v:g}" for v in row) for row in values) + "\n")
    return path


def test_ascii_grid_reader_stats_slope_aspect(tmp_path):
    from engine.domains.humanities.geography import raster as rasters

    plane = np.tile(np.arange(30) * 10.0, (20, 1))                     # rises 10 m per 100 m cell towards east
    plane[0, 0] = -9999
    grid = rasters.read_raster(_asc(tmp_path / "plane.asc", plane))
    assert grid.shape == (20, 30) and not grid.geographic and np.isnan(grid.values[0, 0])
    stats = rasters.stats(grid)
    assert stats["no_data_cells"] == 1 and stats["max"] == 290 and stats["bounds"]["north"] == 4802000
    slope, aspect = rasters.slope_aspect(grid)
    assert slope[10, 10] == pytest.approx(math.degrees(math.atan(0.1))) and aspect[10, 10] == pytest.approx(270)
    summary = rasters.slope_summary(grid)
    assert summary["aspect_pct"]["W"] > 90 and summary["slope_classes_pct"]["5-15°"] > 90
    north_facing = rasters.Raster(np.tile(np.arange(20)[:, None] * 10.0, (1, 5)), 0, 2000, 100, 100, False)
    assert rasters.slope_aspect(north_facing)[1][10, 2] == pytest.approx(0)      # higher to the south: faces north
    assert rasters.value_at(grid, 600000 + 105, 4802000 - 150) == pytest.approx(5.5)
    assert rasters.value_at(grid, 600000 + 140, 4802000 - 40) == 10           # next to a no-data cell: nearest
    assert rasters.value_at(grid, 600000 + 40, 4802000 - 40) is None          # on the no-data cell
    assert rasters.value_at(grid, 0, 0) is None
    profile = rasters.profile(grid, [(600050, 4801050), (602950, 4801050)], 30)
    assert profile["gain_m"] == pytest.approx(290, abs=0.5) and profile["loss_m"] == 0
    assert profile["length_m"] == pytest.approx(2900)
    shade = rasters.hillshade(grid)
    assert 0 <= float(np.nanmin(shade)) and float(np.nanmax(shade)) <= 255
    bad = tmp_path / "bad.asc"
    bad.write_text("ncols 2\nnrows 2\nxllcorner 0\nyllcorner 0\ncellsize 1\n1 2 3\n")
    with pytest.raises((GeographyError, ValueError)):
        rasters.read_raster(bad)


def test_srtm_tile_and_geotiff_readers(tmp_path):
    from engine.domains.humanities.geography import raster as rasters

    values = np.full((1201, 1201), 100, dtype=">i2")
    values[0, 0] = -32768
    values[600, 600] = 500
    tile = tmp_path / "N44E010.hgt"
    values.tofile(tile)
    grid = rasters.read_raster(tile)
    assert grid.geographic and np.isnan(grid.values[0, 0]) and grid.dx == pytest.approx(1 / 1200)
    assert rasters.value_at(grid, 10.5, 44.5) == pytest.approx(500)       # the tile's centre sample
    dxm, dym = grid.cell_metres()
    assert dym == pytest.approx(92.6, abs=0.2) and dxm[600] == pytest.approx(66.2, abs=0.3)   # 3" at 44.5°N
    small = rasters.read_raster(tile, max_cells=400_000)
    assert small.shape[0] < 1201 and "decimated" in small.notes[-1]
    with pytest.raises(GeographyError):
        (tmp_path / "tile.hgt").write_bytes(b"\x00" * 10)
        rasters.read_raster(tmp_path / "tile.hgt")

    image = Image.fromarray(np.arange(600, dtype=np.float32).reshape(20, 30), "F")
    ifd = TiffImagePlugin.ImageFileDirectory_v2()
    for tag, value, kind in ((33550, (0.001, 0.001, 0.0), 12), (33922, (0.0, 0.0, 0.0, 10.0, 45.0, 0.0), 12),
                             (34735, (1, 1, 0, 2, 1024, 0, 1, 2, 1025, 0, 1, 1), 3), (42113, "599", 2)):
        ifd[tag] = value
        ifd.tagtype[tag] = kind
    image.save(tmp_path / "dem.tif", tiffinfo=ifd)
    geotiff = rasters.read_raster(tmp_path / "dem.tif")
    assert (geotiff.x0, geotiff.y0, geotiff.dx) == (10.0, 45.0, 0.001) and geotiff.geographic
    assert geotiff.values[1, 2] == 32 and np.isnan(geotiff.values[19, 29])
    Image.fromarray(np.zeros((4, 4), dtype=np.float32), "F").save(tmp_path / "plain.tif")
    assert "no georeference" in rasters.read_raster(tmp_path / "plain.tif").notes[0]


def test_geotiff_with_a_model_transformation_matrix(tmp_path):
    """GeoTIFF tag 34264 (no scale / tie point): north-up, south-up (rows flipped) and a rotated grid (refused)."""
    from engine.domains.humanities.geography import raster as rasters

    def save(name, matrix):
        ifd = TiffImagePlugin.ImageFileDirectory_v2()
        ifd[34264], ifd.tagtype[34264] = matrix, 12
        Image.fromarray(np.arange(12, dtype=np.float32).reshape(3, 4), "F").save(tmp_path / name, tiffinfo=ifd)
        return rasters.read_raster(tmp_path / name)

    north_up = save("a.tif", (0.5, 0.0, 0.0, 10.0, 0.0, -0.25, 0.0, 46.0, 0, 0, 0, 0, 0, 0, 0, 1))
    assert (north_up.x0, north_up.y0, north_up.dx, north_up.dy) == (10.0, 46.0, 0.5, 0.25)
    assert north_up.geographic and north_up.values[0, 0] == 0 and "34264" in north_up.notes[0]
    south_up = save("b.tif", (0.5, 0.0, 0.0, 10.0, 0.0, 0.25, 0.0, 45.25, 0, 0, 0, 0, 0, 0, 0, 1))
    assert south_up.y0 == 46.0 and south_up.values[0, 0] == 8          # the last stored row is the northernmost
    rotated = save("c.tif", (0.5, 0.1, 0.0, 10.0, 0.1, -0.25, 0.0, 46.0, 0, 0, 0, 0, 0, 0, 0, 1))
    assert any("rotates or shears" in note for note in rotated.notes)


def test_watershed_of_two_valleys():
    from engine.domains.humanities.geography import raster as rasters

    rows, cols = 60, 80
    y, x = np.mgrid[0:rows, 0:cols]
    # two valleys draining south, separated by a ridge at column 40; valley floors at columns 20 and 60
    ridge = np.where(x < 40, np.abs(x - 20), np.abs(x - 60)) * 2.0
    terrain = ridge + (rows - y) * 1.0 + np.where(x == 40, 50.0, 0.0)
    terrain[30, 20] -= 8                                                   # a pit on the western valley floor
    grid = rasters.Raster(terrain.astype(float), 0, rows * 30.0, 30.0, 30.0, False)
    summary, arrays = rasters.watershed(grid, 20 * 30 + 15, 15, stream_threshold_cells=200)
    assert summary["outlet"]["x"] == 615 and summary["depressions_filled_cells"] >= 1
    mask = arrays["mask"]
    assert mask[:, :40].mean() > 0.95 and not mask[:, 41:].any()
    assert summary["catchment_area_km2"] == pytest.approx(mask.sum() * 900 / 1e6)
    assert arrays["streams"][:, 20].sum() > 20 and summary["stream_cells_in_catchment"] > 0
    with pytest.raises(GeographyError):
        rasters.watershed(grid, -1000, -1000)


def test_ndvi(tmp_path):
    from engine.domains.humanities.geography import raster as rasters

    red = rasters.Raster(np.array([[0.1, 0.1], [0.3, 0.0]]), 0, 2, 1, 1, False)
    nir = rasters.Raster(np.array([[0.5, 0.1], [0.1, 0.0]]), 0, 2, 1, 1, False)
    index, summary = rasters.ndvi(red, nir)
    assert index[0, 0] == pytest.approx(0.4 / 0.6) and index[0, 1] == 0 and index[1, 0] == pytest.approx(-0.5)
    assert np.isnan(index[1, 1]) and summary["classes_pct"]["water / non-vegetated (< 0)"] == pytest.approx(33.33)
    with pytest.raises(GeographyError):
        rasters.ndvi(red, rasters.Raster(np.zeros((3, 3)), 0, 3, 1, 1, False))
    target = rasters.save_png(index, tmp_path / "ndvi.png", "ndvi")
    assert Image.open(target).size == (2, 2)


# --------------------------------------------------------------------------- #
# Spatial statistics, places, maps
# --------------------------------------------------------------------------- #

def test_morans_i_hand_computed_and_signs():
    from engine.domains.humanities.geography.spatial import morans_i

    # 4 points 1° apart on the equator (~111 km), values 1..4, neighbours within 120 km, row-standardised:
    # sum w_ij z_i z_j = 2.0, sum z^2 = 5, S0 = 4 -> I = 4 / 4 * 2 / 5 = 0.4
    line = morans_i([1, 2, 3, 4], [0, 1, 2, 3], [0, 0, 0, 0], band_km=120, permutations=0)
    assert line["morans_i"] == pytest.approx(0.4) and line["expected_i"] == pytest.approx(-1 / 3)
    xs, ys = np.meshgrid(np.arange(8) * 0.1, np.arange(8) * 0.1)
    gradient = morans_i((xs + ys).ravel(), xs.ravel(), ys.ravel(), k=4)
    checker = morans_i(((np.round(xs * 10) + np.round(ys * 10)) % 2).ravel(), xs.ravel(), ys.ravel(), k=4)
    assert gradient["morans_i"] > 0.5 and gradient["p_value_permutation"] < 0.01
    assert checker["morans_i"] < -0.5 and checker["p_value_permutation"] < 0.01
    again = morans_i((xs + ys).ravel(), xs.ravel(), ys.ravel(), k=4)
    assert again["p_value_permutation"] == gradient["p_value_permutation"]           # seeded
    with pytest.raises(GeographyError):
        morans_i([1, 1, 1, 1], [0, 1, 2, 3], [0, 0, 0, 0])
    with pytest.raises(GeographyError):
        morans_i([1, 2, 3, 4], [0, 10, 20, 30], [0, 0, 0, 0], band_km=1)


GEONAMES_ROWS = [
    ["3181928", "Bologna", "Bologna", "Bolonia,Bologne", "44.49381", "11.33875", "P", "PPLA", "IT", "", "05", "BO", "",
     "", "366133", "", "54", "Europe/Rome", "2024-01-01"],
    ["3169070", "Roma", "Roma", "Rome,Rom,Rzym", "41.89193", "12.51133", "P", "PPLC", "IT", "", "07", "RM", "", "",
     "2318895", "", "20", "Europe/Rome", "2024-01-01"],
    ["2643743", "London", "London", "Londra,Londres", "51.50853", "-0.12574", "P", "PPLC", "GB", "", "ENG", "", "",
     "", "8961989", "", "25", "Europe/London", "2024-01-01"],
    ["3170647", "Città di Castello", "Citta di Castello", "", "43.45", "12.24", "P", "PPL", "IT", "", "18", "PG", "",
     "", "40000", "", "288", "Europe/Rome", "2024-01-01"],
]


def test_geonames_search_and_nearest(tmp_path):
    from engine.domains.humanities.geography import places

    dump = tmp_path / "cities15000.txt"
    dump.write_text("\n".join("\t".join(r) for r in GEONAMES_ROWS) + "\n", encoding="utf-8")
    assert places.geonames_search(dump, "rome")[0]["name"] == "Roma"                    # alternate name
    assert places.geonames_search(dump, "CITTA DI CASTELLO")[0]["admin2"] == "PG"     # accent-insensitive
    assert places.geonames_search(dump, "Lond", "IT") == []
    assert places.geonames_search(dump, "bologna")[0]["latitude"] == 44.49381
    nearest = places.geonames_nearest(dump, 44.5, 11.34, limit=2)
    assert nearest[0]["name"] == "Bologna" and nearest[0]["distance_km"] < 1 and len(nearest) == 2
    packed = tmp_path / "cities15000.zip"
    with zipfile.ZipFile(packed, "w") as archive:
        archive.write(dump, "cities15000.txt")
    assert places.geonames_search(packed, "London")[0]["country"] == "GB"
    with pytest.raises(GeographyError):
        places.geonames_search(dump, "  ")


def test_nominatim_and_world_bank_parsing():
    from engine.domains.humanities.geography import places

    assert "countrycodes=it" in places.nominatim_search_url("Bologna", "IT")
    assert "reverse?lat=44.494000&lon=11.343000" in places.nominatim_reverse_url(44.494, 11.343)
    rows = places.parse_nominatim([{"display_name": "Bologna, Emilia-Romagna, Italia", "lat": "44.4940",
                                    "lon": "11.3430", "category": "boundary", "type": "administrative",
                                    "osm_type": "relation", "osm_id": 42}])
    assert rows[0]["latitude"] == 44.494 and rows[0]["osm"] == "relation/42"
    assert places.parse_nominatim({"error": "Unable to geocode"}) == []
    url = places.world_bank_url("ita, fra", "SP.POP.TOTL", 2020, 2022)
    assert "/country/ITA;FRA/indicator/SP.POP.TOTL" in url and "date=2020%3A2022" in url
    parsed = places.parse_world_bank([{"page": 1}, [
        {"country": {"value": "Italy"}, "countryiso3code": "ITA", "date": "2022", "value": 58940425,
         "indicator": {"value": "Population, total"}},
        {"country": {"value": "Italy"}, "countryiso3code": "ITA", "date": "2021", "value": None,
         "indicator": {"value": "Population, total"}}]])
    assert parsed["indicator"] == "Population, total" and parsed["rows"][0]["value"] == 58940425
    assert parsed["missing_years"] == 1
    with pytest.raises(GeographyError):
        places.parse_world_bank([{"message": [{"value": "Invalid value"}]}])
    with pytest.raises(GeographyError):
        places.world_bank_url("", "SP.POP.TOTL")


def test_web_map_choropleth_and_safe_page(tmp_path):
    from engine.domains.humanities.geography import webmap

    assert webmap.quantile_classes([1, 2, 3, 4, 5], 4) == [1, 2, 3, 4, 5]
    collection = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [10 + i, 43]},
         "properties": {"name": f"</script><b>{i}</b>", "pop": i * 10}} for i in range(10)]}
    info = webmap.write_map(collection, tmp_path / "map.html", "Pop <test>", tiles=True, color_by="pop", classes=5)
    page = (tmp_path / "map.html").read_text()
    assert info["features"] == 10 and info["legend"]["counts"] == [2, 2, 2, 2, 2]
    assert "</script><b>" not in page and "Pop &lt;test&gt;" in page and "tile.openstreetmap.org" in page
    assert page.count("<script") == 2 and "unpkg.com/leaflet@1.9.4" in page
    # both CDN files carry their Subresource Integrity hash (a changed copy is refused by the browser)
    assert ('leaflet.css" integrity="sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=" crossorigin=""' in page
            and 'leaflet.js" integrity="sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=" crossorigin=""' in page)
    webmap.write_map({"type": "FeatureCollection", "features": collection["features"][:1]}, tmp_path / "blank.html",
                     tiles=False)
    assert "tileLayer" not in (tmp_path / "blank.html").read_text()
    with pytest.raises(GeographyError):
        webmap.write_map({"features": []}, tmp_path / "empty.html")
    with pytest.raises(GeographyError):
        webmap.choropleth(collection, "missing")


def test_photo_exif_gps(tmp_path):
    from engine.domains.humanities.geography import webmap

    exif = Image.Exif()
    exif[0x8825] = {1: "N", 2: (44.0, 30.0, 15.0), 3: "W", 4: (10.0, 15.0, 0.0), 6: 120.5}
    Image.new("RGB", (8, 8)).save(tmp_path / "summit.jpg", exif=exif)
    Image.new("RGB", (8, 8)).save(tmp_path / "plain.jpg")
    assert webmap.photo_position(tmp_path / "summit.jpg") == {"lat": 44.5041667, "lon": -10.25, "altitude_m": 120.5,
                                                              "time": None}
    collection, without = webmap.photo_features([tmp_path / "summit.jpg", tmp_path / "plain.jpg"])
    assert len(collection["features"]) == 1 and without == ["plain.jpg"]
    assert json.dumps(collection["features"][0]["geometry"]) == '{"type": "Point", "coordinates": [-10.25, 44.5041667]}'


def test_reading_a_geotiff_never_switches_off_pillows_bomb_limit(tmp_path):
    """Regression (review 2026-10-11): _read_tiff set Image.MAX_IMAGE_PIXELS = None process-wide, disabling Pillow's
    decompression-bomb protection for every later Image.open in the engine."""
    import numpy as np
    from PIL import Image

    from engine.domains.humanities.geography import raster

    path = tmp_path / "dem.tif"
    Image.fromarray(np.arange(16, dtype=np.float32).reshape(4, 4), mode="F").save(path)
    before = Image.MAX_IMAGE_PIXELS
    assert before is not None
    raster._read_tiff(path)
    assert Image.MAX_IMAGE_PIXELS == before
