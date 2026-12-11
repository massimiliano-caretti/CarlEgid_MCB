"""
The Astronomy agent's computations (engine/sandbox/helpers/pylib/carlegid_astro/, astropy + numpy) checked against
published values:

  - sunrise / sunset (London on the 2024 June solstice 04:43 / 21:21 BST; Rome on 2024-12-21 07:33 / 16:42 CET),
    equinoxes and solstices of 2024 (USNO: 03:06, 20:51, 12:44, 09:21 UTC), perihelion / aphelion 2024;
  - Easter (Gregorian and Julian), Julian Day Numbers and the 1582 calendar reform, J2000 = JD 2451545.0 TT;
  - Moon phases (full moon 2024-09-18 02:34 UTC, new moon 2026-10-10 15:50 UTC);
  - eclipses from the NASA / Espenak catalogue: the total solar eclipse of 2027-08-02 (greatest 10:07:50 TD,
    gamma 0.1421, magnitude 1.0790, 25.5° N 33.2° E; totality at Luxor ~6 min), the annular one of 2027-02-06
    (gamma -0.2952), the hybrid of 2023-04-20, the total lunar eclipses of 2025-03-14 (umbral magnitude 1.1784,
    totality 65 min) and 2025-09-07 (1.3619, 82 min);
  - sundial hour lines against the classical formulas, tide constituent speeds against Doodson / Schureman,
    Kepler's third law, WGS84 / Somigliana gravity, the embedded star list against the IAU constellation
    boundaries, the iCalendar writer.
The computations need astropy and numpy (both in the engine's and the agent's environment here); charts and SGP4
run through the helper in an interpreter that has matplotlib / sgp4 (skipped when none is found).
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[5]
PYLIB = ROOT / "engine" / "sandbox" / "helpers" / "pylib"
HELPER = ROOT / "engine" / "sandbox" / "helpers" / "astronomy_engine.py"
pytest.importorskip("astropy")
if str(PYLIB) not in sys.path:
    sys.path.insert(0, str(PYLIB))

import carlegid_astro as ga  # noqa: E402

ga.setup()
BOLOGNA = ga.Place(44.49, 11.34, 54, "Europe/Rome", "Bologna")
ISS_TLE = """ISS (ZARYA)
1 25544U 98067A   19343.69339541  .00001764  00000-0  38792-4 0  9991
2 25544  51.6439 211.2001 0007417  17.6667  85.6398 15.50103472202482"""


def minutes_between(iso_a: str, iso_b: str) -> float:
    import datetime as dt
    a = dt.datetime.fromisoformat(iso_a.replace("Z", "+00:00"))
    b = dt.datetime.fromisoformat(iso_b.replace("Z", "+00:00"))
    return abs((a - b).total_seconds()) / 60


def find_python(*modules: str) -> str | None:
    import os
    for candidate in (os.environ.get("CARLEGID_AGENT_PYTHON"),
                      str(Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python"), sys.executable):
        if candidate and Path(candidate).exists() and subprocess.run(
                [candidate, "-c", "import " + ", ".join(modules)], capture_output=True, timeout=120).returncode == 0:
            return candidate
    return None


# --------------------------------------------------------------------------- #
# The Sun, seasons, time, calendars
# --------------------------------------------------------------------------- #

def test_sunrise_sunset_against_published_times():
    london = ga.Place(51.5074, -0.1278, 0, "Europe/London", "London")
    day = ga.sun_day(london, "2024-06-21")
    assert minutes_between(day["sunrise"]["local"], "2024-06-21T04:43:00+01:00") < 1.5
    assert minutes_between(day["sunset"]["local"], "2024-06-21T21:21:00+01:00") < 1.5
    assert day["day_length"].startswith("16h 3")
    assert 61.5 < day["sun_noon_altitude"] < 62.3                                 # 90 - 51.51 + 23.44
    rome = ga.sun_day(ga.Place(41.9028, 12.4964, 0, "Europe/Rome"), "2024-12-21")
    assert minutes_between(rome["sunrise"]["local"], "2024-12-21T07:33:30+01:00") < 1.5
    assert minutes_between(rome["sunset"]["local"], "2024-12-21T16:42:00+01:00") < 1.5
    assert set(rome["twilight"]) == {"civil", "nautical", "astronomical"}
    insolation = rome["insolation_top_of_atmosphere"]
    assert 130 < insolation["mean_w_m2"] < 160 and insolation["sun_distance_au"] < 0.99


def test_polar_day_and_night():
    tromso = ga.Place(69.65, 18.96, 0, "Europe/Oslo")
    assert ga.sun_day(tromso, "2026-06-21")["polar"].startswith("midnight sun")
    assert ga.sun_day(tromso, "2026-12-21")["polar"].startswith("polar night")
    rows = ga.day_length_year(tromso, 2026, 30)
    assert rows[0]["day_length_hours"] == 0.0 and max(r["day_length_hours"] for r in rows) == 24.0


def test_equinoxes_solstices_perihelion_2024():
    events = {e["event"]: e["utc"] for e in ga.seasons(2024)["events"]}
    expected = {"March equinox": "2024-03-20T03:06:00Z", "June solstice": "2024-06-20T20:51:00Z",
                "September equinox": "2024-09-22T12:44:00Z", "December solstice": "2024-12-21T09:21:00Z",
                "perihelion": "2024-01-03T00:39:00Z", "aphelion": "2024-07-05T05:06:00Z"}
    for name, when in expected.items():
        assert minutes_between(events[name], when) < 2, (name, events[name])


def test_easter_calendars_and_julian_dates():
    assert [ga.easter(y)["gregorian_easter"] for y in (2024, 2025, 2026, 2027)] == \
           ["2024-03-31", "2025-04-20", "2026-04-05", "2027-03-28"]
    assert [ga.easter(y)["julian_easter_gregorian_date"] for y in (2024, 2025, 2026, 2027)] == \
           ["2024-05-05", "2025-04-20", "2026-04-12", "2027-05-02"]
    reform = ga.convert_calendar("1582-10-04", "julian")
    assert reform["gregorian"] == "1582-10-14" and reform["weekday"] == "Thursday"
    assert ga.convert_calendar("1582-10-15")["julian"] == "1582-10-05"
    assert ga.convert_calendar("2000-01-01")["julian_date_0h"] == 2451544.5
    assert ga.convert_calendar("-4712-01-01", "julian")["jdn"] == 0
    j2000 = ga.time_scales("2000-01-01T11:58:55.816Z")                          # 12:00 TT
    assert abs(j2000["jd_tt"] - 2451545.0) < 1e-6 and j2000["tai_minus_utc_s"] == 32.0


def test_equation_of_time_and_sidereal_time():
    assert abs(ga.equation_of_time(ga.parse_time("2024-11-03T12:00Z")) - 16.4) < 0.15     # yearly maximum
    assert abs(ga.equation_of_time(ga.parse_time("2024-02-11T12:00Z")) + 14.2) < 0.15     # yearly minimum
    scales = ga.time_scales("2024-03-20T00:00:00Z", BOLOGNA)
    assert scales["gmst"].startswith("11h 5")                                       # ~11h 52m at the equinox
    assert scales["utc_offset_hours"] == 1.0 and scales["zone_meridian_minus_longitude_minutes"] == 14.64


# --------------------------------------------------------------------------- #
# The Moon and eclipses
# --------------------------------------------------------------------------- #

def test_moon_phases_and_libration():
    phases = ga.moon_phases(ga.parse_time("2024-09-15T00:00Z"), ga.parse_time("2024-09-20T00:00Z"))
    full = [p for p in phases if p["event"] == "full moon"]
    assert len(full) == 1 and minutes_between(full[0]["utc"], "2024-09-18T02:34:00Z") < 2
    new = [p for p in ga.moon_phases(ga.parse_time("2026-10-09T00:00Z"), ga.parse_time("2026-10-12T00:00Z"))
           if p["event"] == "new moon"]
    assert minutes_between(new[0]["utc"], "2026-10-10T15:50:00Z") < 2
    info = ga.moon_info("2024-09-18T02:34Z", BOLOGNA)
    assert info["phase"] == "full moon" and info["illuminated_percent"] > 99.5
    assert 355_000 < info["distance_km"] < 360_000                                  # a "supermoon"
    assert abs(info["libration"]["longitude_deg"]) <= 8 and abs(info["libration"]["latitude_deg"]) <= 7
    assert info["constellation"] == "Pisces"


def test_total_solar_eclipse_2027_august_2():
    found = ga.eclipses("2027-08-01", "2027-08-03", ga.Place(25.6872, 32.6396, 80, "Africa/Cairo", "Luxor"))
    assert len(found) == 1
    eclipse = found[0]
    assert eclipse["type"] == "solar" and eclipse["kind"] == "total"
    assert minutes_between(eclipse["greatest_eclipse"]["utc"], "2027-08-02T10:06:40Z") < 1.0   # 10:07:50 TD - ΔT
    assert abs(eclipse["gamma"] - 0.1421) < 0.002 and abs(eclipse["magnitude"] - 1.0790) < 0.004
    assert abs(eclipse["greatest_point"]["latitude"] - 25.5) < 0.3
    assert abs(eclipse["greatest_point"]["longitude"] - 33.2) < 0.3
    local = eclipse["local"]
    assert local["kind_at_place"] == "total" and local["sun_altitude_at_maximum"] > 75
    assert 6 * 60 <= local["central_duration_s"] <= 6 * 60 + 35                      # ~6m 20s at Luxor
    path = ga.central_line(ga.solar_eclipse_at(ga.parse_time("2027-08-02T10:06Z")), 10)
    assert len(path) > 10 and any(abs(lat - 36.0) < 2 and abs(lon + 6) < 6 for lat, lon, _ in path)   # Gibraltar


def test_other_eclipse_kinds_and_lunar_eclipses():
    annular = ga.eclipses("2027-02-05", "2027-02-07", None, ("solar",))[0]
    assert annular["kind"] == "annular" and abs(annular["gamma"] + 0.2952) < 0.002
    hybrid = ga.eclipses("2023-04-19", "2023-04-21", None, ("solar",))[0]
    assert hybrid["kind"] == "hybrid" and abs(hybrid["gamma"] + 0.3953) < 0.003
    march = ga.eclipses("2025-03-13", "2025-03-15", BOLOGNA, ("lunar",))[0]
    assert march["kind"] == "total" and abs(march["umbral_magnitude"] - 1.1784) < 0.005
    assert minutes_between(march["greatest_eclipse"]["utc"], "2025-03-14T06:58:43Z") < 1.5
    assert march["totality"].startswith("1h 05m") or march["totality"].startswith("1h 04m")
    september = ga.eclipses("2025-09-06", "2025-09-08", BOLOGNA, ("lunar",))[0]
    assert abs(september["umbral_magnitude"] - 1.3619) < 0.005 and september["totality"].startswith("1h 22m")
    assert september["visible_at_place"] is True                                     # rose eclipsed over Italy
    assert ga.eclipses("2026-05-01", "2026-05-31", None) == []                       # none that month


# --------------------------------------------------------------------------- #
# Sundials, tides, Kepler, the Earth, stars, exports
# --------------------------------------------------------------------------- #

def test_sundial_hour_lines_match_the_classical_formulas():
    for latitude in (40.0, 45.0, 52.0):
        horizontal = {line["time"]: line["angle_deg"] for line in ga.sundial(latitude, 0, "horizontal")["hour_lines"]}
        vertical = {line["time"]: line["angle_deg"] for line in ga.sundial(latitude, 0, "vertical", 180)["hour_lines"]}
        for hour in (9, 10, 11, 13, 14, 15):
            h = math.radians(15 * (hour - 12))
            label = f"{hour:02d}:00"
            assert abs(horizontal[label] - math.degrees(math.atan(math.sin(math.radians(latitude)) * math.tan(h)))) < 1e-3
            assert abs(vertical[label] - math.degrees(math.atan(math.cos(math.radians(latitude)) * math.tan(h)))) < 1e-3
    declining = ga.sundial(45, 0, "vertical", 225)
    assert abs(declining["style_angle_deg"] - 30.0) < 1e-6                        # asin(cos φ cos 45°)
    assert {line["time"]: line.get("note") for line in declining["hour_lines"]}["08:00"] == "Sun behind the dial"
    corrected = ga.sundial(43.84, 10.5, "horizontal", zone_meridian=15)
    assert corrected["longitude_correction_minutes"] == 18.0
    assert {line["time"]: line["angle_deg"] for line in corrected["hour_lines"]}["12:00"] < 0   # noon line before 12
    svg = ga.sundial_svg(ga.sundial(45, 0, "horizontal"))
    assert svg.startswith("<svg") and svg.count("<line") >= 13


def test_tide_constituent_speeds_and_prediction():
    standard = {"M2": 28.9841042, "S2": 30.0, "N2": 28.4397295, "K2": 30.0821373, "K1": 15.0410686,
                "O1": 13.9430356, "P1": 14.9589314, "Q1": 13.3986609, "M4": 57.9682084, "MF": 1.0980331,
                "MM": 0.5443747, "2N2": 27.8953548, "NU2": 28.5125831, "L2": 29.5284789, "MS4": 58.9841042}
    for name, speed in standard.items():
        assert abs(ga.constituent_speed(name) - speed) < 2e-6, name
    result = ga.tide_prediction([{"name": "M2", "amplitude": 1.0, "phase": 0.0}], "2026-10-10T00:00Z", 50, 5)
    highs = [e for e in result["extremes"] if e["event"] == "high water"]
    assert len(highs) in (3, 4) and all(0.95 < e["level"] < 1.05 for e in highs)   # f(M2) ~ 0.96-1.04
    assert minutes_between(highs[1]["time"], highs[0]["time"]) == pytest.approx(
        360 / 28.9841042 * 60, abs=6)
    with pytest.raises(ga.AstroError):
        ga.tide_prediction([{"name": "ZZ9", "amplitude": 1, "phase": 0}], "2026-10-10T00:00Z")


def test_earth_and_milankovitch():
    earth = ga.earth_facts(45.0)
    assert abs(earth["normal_gravity_m_s2"] - 9.806199) < 1e-5                    # Somigliana at 45°
    assert abs(earth["one_degree_of_latitude_km"] - 111.132) < 0.01
    assert abs(earth["foucault_pendulum_turn_hours"] - 33.85) < 0.05
    assert abs(earth["mean_obliquity_now_deg"] - 23.436) < 0.002
    assert abs(ga.milankovitch(2000)["obliquity_deg"] - 23.4393) < 1e-3
    with pytest.raises(ga.AstroError):
        ga.milankovitch(-50_000)


def test_embedded_stars_are_in_their_constellations():
    from astropy.coordinates import SkyCoord, get_constellation
    import astropy.units as u

    rows = ga.star_table()
    coords = SkyCoord([r["ra"] for r in rows] * u.deg, [r["dec"] for r in rows] * u.deg, frame="icrs")
    found = get_constellation(coords, short_name=True)
    assert [r["constellation"] for r in rows] == list(found)
    assert ga.find_star("stella polare")["name"] == "Polaris" and ga.find_star("Sirio")["mag"] == -1.46
    vega = ga.convert_coordinates({"object": "vega", "time": "2026-10-10T20:00Z"}, BOLOGNA)
    assert vega["constellation"] == "Lyra" and 50 < vega["horizontal"]["altitude"] < 55


def test_latitude_from_polaris_and_coordinates_roundtrip():
    t = "2026-10-10T20:00Z"
    position = ga.convert_coordinates({"object": "polaris", "time": t}, BOLOGNA)
    measured = position["horizontal"]["altitude"]
    found = ga.latitude_from_polaris(measured, t, BOLOGNA.longitude, refraction_corrected=True)
    assert abs(found["latitude"] - BOLOGNA.latitude) < 0.01
    galactic = ga.convert_coordinates({"frame": "galactic", "lon": 0.0, "lat": 0.0})
    assert galactic["constellation"] == "Sagittarius"                             # the galactic centre
    assert abs(galactic["icrs_j2000"]["ra_deg"] - 266.405) < 0.01


def test_ics_writer_is_valid_icalendar():
    text = ga.ics([{"title": "Total solar eclipse, Luxor", "start": "2027-08-02T10:01:59Z",
                    "end": "2027-08-02T10:08:26Z", "description": "Computed; magnitude 1.035", "location": "Luxor"}])
    assert text.startswith("BEGIN:VCALENDAR\r\n") and text.endswith("END:VCALENDAR\r\n")
    assert "DTSTART:20270802T100159Z" in text and "SUMMARY:Total solar eclipse\\, Luxor" in text
    try:
        import icalendar
    except ImportError:
        return
    event = next(c for c in icalendar.Calendar.from_ical(text).walk() if c.name == "VEVENT")
    assert str(event["LOCATION"]) == "Luxor"


def test_catalogue_readers(tmp_path):
    hip = tmp_path / "hip_main.dat"
    hip.write_text("H|       32349|  |06 45 08.92|-16 42 58.0|-1.44|1|H|101.28715533|-16.71611586|\n"
                   "H|       99999|  |00 00 00.00|+00 00 00.0| 9.00|1|H|  1.0|  1.0|\n", encoding="latin-1")
    assert ga.load_catalogue(str(hip)) == 1
    hyg = tmp_path / "stars.csv"
    hyg.write_text("proper,ra_deg,dec,mag\nSirius,101.287,-16.716,-1.44\nfaint,1,1,8\n", encoding="utf-8")
    assert ga.load_catalogue(str(hyg)) == 1 and ga._external[0][0] == "Sirius"
    ga._external.clear()


# --------------------------------------------------------------------------- #
# The helper in an agent environment (charts, SGP4)
# --------------------------------------------------------------------------- #

AGENT_PY = find_python("astropy", "numpy", "matplotlib", "sgp4")
needs_agent_env = pytest.mark.skipif(AGENT_PY is None, reason="no Python with astropy, matplotlib and sgp4")


def helper(request: dict) -> dict:
    out = subprocess.run([AGENT_PY, "-I", str(HELPER), json.dumps(request)], capture_output=True, text=True, timeout=300)
    line = [x for x in out.stdout.splitlines() if x.startswith("CARLEGID_ASTRO_RESULT ")][-1]
    return json.loads(line[len("CARLEGID_ASTRO_RESULT "):])


@needs_agent_env
def test_helper_charts_ics_and_satellite_passes(tmp_path):
    place = BOLOGNA.describe() | {"elevation": 54}
    chart = helper({"operation": "sky_chart", "args": {"time": "2026-10-10T22:00", "format": "svg"}, "place": place,
                    "outputs": str(tmp_path)})
    assert chart["ok"] and Path(chart["files"][0]).read_text().startswith("<?xml")
    assert any(b["body"] == "saturn" for b in chart["result"]["bodies_up"])
    again = helper({"operation": "sky_chart", "args": {"time": "2026-10-10T22:00", "format": "svg"}, "place": place,
                    "outputs": str(tmp_path)})
    assert again["files"][0] != chart["files"][0]                                 # never overwritten
    passes = helper({"operation": "calendar_ics", "args": {"source": "satellite_passes", "tle": ISS_TLE,
                                                             "start": "2019-12-10", "days": 1}, "place": place,
                     "outputs": str(tmp_path)})
    assert passes["ok"] and passes["result"]["events"] >= 3
    computed = passes["result"]["computed"]
    assert computed["satellite"] == "ISS (ZARYA)" and abs(computed["tle_epoch_age_days"]) < 1
    for item in computed["passes"]:
        assert 10 <= item["culmination"]["altitude"] <= 90
        assert minutes_between(item["rise"]["utc"], item["set"]["utc"]) < 12        # a LEO pass lasts minutes
    assert Path(passes["files"][0]).read_text().count("BEGIN:VEVENT") == passes["result"]["events"]
    bad = helper({"operation": "sun", "args": {}, "place": None, "outputs": str(tmp_path)})
    assert not bad["ok"] and "needs a place" in bad["error"]
