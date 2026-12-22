"""
Correctness bugs verified by the agent review of 2026-10-10 (docs/AGENT_REVIEW_2026-10-10.md 1.2 and sections 2-7),
each with the failing case of the review as its test. All offline and mocked (no model, no network, no device).
"""

from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path

import numpy as np
import pytest

from tests.unit.domains.humanities.geography.test_geography_agent import context_for, run
from tests.unit.domains.science.mathematics.test_mathematics_lab import needs_lab, run_many

# --------------------------------------------------------------------------- #
# Geography: holes, geodesic edges, decimated rasters, Köppen hemisphere
# --------------------------------------------------------------------------- #

PERTH_T = [24.5, 24.9, 23.4, 20.4, 17.2, 14.7, 13.6, 14.0, 15.2, 17.3, 20.3, 22.4]
PERTH_P = [17, 12, 19, 40, 98, 141, 148, 123, 82, 48, 24, 13]


def _payload(result):
    line = next(line for line in result.output.splitlines() if line.startswith("Result: "))
    return json.loads(line[len("Result: "):])


def test_area_subtracts_holes_of_a_file_and_of_the_arguments(services, tmp_path):
    from engine.domains.humanities.geography.tools import GeoComputeTool

    square = [[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]
    hole = [[0.25, 0.25], [0.25, 0.75], [0.75, 0.75], [0.75, 0.25], [0.25, 0.25]]
    path = tmp_path / "ring.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": [{
        "type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [square, hole]}}]}),
        encoding="utf-8")
    context = context_for(services)
    result = run(GeoComputeTool(), {"operation": "area", "path": str(path)}, context)
    assert result.ok, result.output
    data = _payload(result)
    total = data["total_km2"]
    assert 9_200 < total < 9_260 and data["polygons"][0]["holes"] == 1          # ~9,231 km², not 15,386
    inline = run(GeoComputeTool(), {"operation": "area", "args": {
        "polygon": [[lat, lon] for lon, lat in square], "holes": [[[lat, lon] for lon, lat in hole]]}}, context)
    assert _payload(inline)["total_km2"] == pytest.approx(total, rel=1e-9)


def test_area_edges_are_geodesics():
    from engine.domains.humanities.geography.coords import AUTHALIC_RADIUS_M, polygon_area_m2

    # a big triangle: the band formula (edges as latitude bands) gave the wrong answer; the octant is exact
    octant = 4 * math.pi * AUTHALIC_RADIUS_M ** 2 / 8
    assert polygon_area_m2([(0, 0), (90, 0), (0, 90)]) == pytest.approx(octant, rel=1e-12)
    # near the pole: three points at 80 N joined by great circles (spherical triangle, independent formula)
    lat = math.radians(80.0)
    pts = [np.array([math.cos(lat) * math.cos(math.radians(lon)), math.cos(lat) * math.sin(math.radians(lon)),
                     math.sin(lat)]) for lon in (0, 120, 240)]
    a, b, c = pts
    excess = 2 * math.atan2(abs(np.dot(a, np.cross(b, c))), 1 + np.dot(a, b) + np.dot(b, c) + np.dot(c, a))
    from engine.domains.humanities.geography.coords import authalic_latitude
    assert abs(authalic_latitude(80.0) - 80.0) < 0.2
    approx = polygon_area_m2([(0, 80), (120, 80), (240, 80)])
    assert approx == pytest.approx(excess * AUTHALIC_RADIUS_M ** 2, rel=0.01)


def test_koppen_without_latitude_reads_the_seasons_from_the_temperatures():
    from engine.domains.humanities.geography.climate import koppen

    perth = koppen(PERTH_T, PERTH_P)
    assert perth["class"] == "Csa" and perth["criteria"]["hemisphere"].startswith("southern")
    assert koppen(PERTH_T, PERTH_P, latitude=-31.95)["class"] == "Csa"


def test_decimated_raster_keeps_its_cell_centres():
    from engine.domains.humanities.geography.raster import Raster, decimate

    values = np.arange(100, dtype=float).reshape(10, 10)
    raster = Raster(values.copy(), x0=10.0, y0=50.0, dx=0.1, dy=0.1)
    before_x = 10.0 + 0.05                                   # centre of the first original column
    before_y = 50.0 - 0.05
    small = decimate(raster, 25)
    step = 2
    assert small.values.shape == (5, 5) and small.dx == pytest.approx(0.1 * step)
    assert small.x0 + small.dx / 2 == pytest.approx(before_x)
    assert small.row_y()[0] == pytest.approx(before_y)


# --------------------------------------------------------------------------- #
# Chemistry: a bare temperature is never silently 25 K
# --------------------------------------------------------------------------- #

def test_bare_small_temperature_is_refused_not_read_as_kelvin():
    from engine.domains.science.chemistry import physical

    with pytest.raises(physical.PhysicalError, match="without a unit"):
        physical.nernst(0.34, 2, 0.01, temperature=25)
    with pytest.raises(physical.PhysicalError, match="25 °C"):
        physical.gibbs(-100, -50, temperature=25)
    celsius = physical.nernst(0.34, 2, 0.01, temperature="25 °C")
    kelvin = physical.nernst(0.34, 2, 0.01, temperature=298.15)
    assert celsius["E_V"] == pytest.approx(kelvin["E_V"])
    assert kelvin["slope_V_per_decade"] == pytest.approx(0.02958, abs=1e-5)
    assert physical.to_si("77 K", "temperature") == 77.0                  # cryogenic values keep their unit


# --------------------------------------------------------------------------- #
# Mathematics: unused arguments refused, complex points of the plane models
# --------------------------------------------------------------------------- #

@needs_lab
def test_math_lab_refuses_arguments_the_operation_does_not_use(tmp_path):
    equation = {"equation": "y'' + y = sin(x)", "function": "y", "variable": "x"}
    wrong, right = run_many([["ode_solve", {**equation, "ics": {"y(0)": 0, "y'(0)": 1}}],
                             ["ode_solve", {**equation, "initial": {"y(0)": 0, "y'(0)": 1}}]], tmp_path)
    assert not wrong["ok"] and "does not use the argument(s) ics" in wrong["error"] and "initial" in wrong["error"]
    assert right["ok"] and right["status"] == "verified"
    assert "3*sin(x)/2" in str(right["result"]).replace(" ", "")


@needs_lab
def test_hyperbolic_triangle_takes_complex_vertices(tmp_path):
    (answer,) = run_many([["hyperbolic_triangle", {"model": "disk", "vertices": [0, "0.5", "0.5i"]}]], tmp_path)
    assert answer["ok"], answer
    angles = answer["result"]["angles_deg"]
    assert angles[0] == pytest.approx(90, abs=1e-9)
    assert angles[1] == pytest.approx(30.96, abs=0.01) and angles[2] == pytest.approx(30.96, abs=0.01)
    assert answer["result"]["area"] == pytest.approx(0.48996, abs=1e-4)


# --------------------------------------------------------------------------- #
# Fabrication: CuraEngine and OrcaSlicer command lines
# --------------------------------------------------------------------------- #

GCODE = "G28\nM104 S210\nG1 Z0.2 F600\nG1 X10 Y10 E1 F1200\nG1 X20 Y10 E2\n"


def _slice(services, tmp_path, monkeypatch, kind, profile, arguments):
    from engine.formats.mesh3d import programs
    from engine.domains.engineering.fabrication import tools as fabrication_tools
    from tests.unit.domains.engineering.fabrication.test_fabrication_agent import _context as fab_context

    stl = tmp_path / "part.stl"
    stl.write_text("solid x\nendsolid x\n", encoding="utf-8")
    monkeypatch.setattr(programs, "find_slicer", lambda configured="": (kind, f"/opt/{kind}/slicer"))
    commands = []

    async def sandboxed(context, command, readable, writable, timeout_s, label, env=None):   # env: CuraEngine's paths
        commands.append(list(command))
        if kind == "orca":
            folder = Path(command[command.index("--outputdir") + 1])
            (folder / "plate_1.gcode").write_text(GCODE, encoding="utf-8")
        else:
            Path(command[command.index("-o") + 1]).write_text(GCODE, encoding="utf-8")
        return type("Run", (), {"code": 0, "output": ""})()

    monkeypatch.setattr(fabrication_tools.common, "_sandboxed", sandboxed)
    context, _events = fab_context(services)
    result = asyncio.run(fabrication_tools.FabSliceTool().run({"path": str(stl), "profile": str(profile),
                                                               **arguments}, context))
    return result, commands[0]


def test_curaengine_overrides_go_before_the_model_never_after_o(services, tmp_path, monkeypatch):
    profile = tmp_path / "printer.def.json"
    profile.write_text("{}", encoding="utf-8")
    result, command = _slice(services, tmp_path, monkeypatch, "cura", profile,
                             {"layer_height": 0.2, "supports": True})
    assert result.ok, result.output
    out = command.index("-o")
    assert command[out + 1].endswith(".gcode") and out + 2 == len(command)
    assert command.index("-s") < command.index("-l")
    assert "layer_height=0.2" in command and "support_enable=true" in command


def test_orcaslicer_output_and_filament_profile(services, tmp_path, monkeypatch):
    profile = tmp_path / "pla.json"
    profile.write_text(json.dumps({"type": "filament", "name": "PLA"}), encoding="utf-8")
    result, command = _slice(services, tmp_path, monkeypatch, "orca", profile, {})
    assert result.ok, result.output
    assert command[command.index("--load-filaments") + 1] == str(profile)
    # a filament profile alone leaves OrcaSlicer's machine defaults, which need the G92 E0 fix to slice at all
    assert Path(command[command.index("--load-settings") + 1]).name == ".carlegid_orca_defaults.json"
    folder = Path(command[command.index("--outputdir") + 1])
    assert folder.name == "part_orca" and str(folder / "plate_1.gcode") in result.output


# --------------------------------------------------------------------------- #
# Garmin: a damaged file never stops the import, workouts in range, read back, decimal commas
# --------------------------------------------------------------------------- #

def test_one_corrupt_tcx_never_stops_the_watch_import(tmp_path):
    from datetime import timezone

    from engine.domains.everyday.garmin import usb
    from engine.domains.everyday.garmin.store import GarminStore
    from tests.unit.formats.geodata import test_geo_sport as geo

    store = GarminStore(tmp_path / "garmin.sqlite3", timezone.utc)
    garmin = tmp_path / "WATCH" / "GARMIN"
    (garmin / "Activity").mkdir(parents=True)
    (garmin / "Activity" / "broken.tcx").write_text("<TrainingCenterDatabase><Activities><Activity",
                                                    encoding="utf-8")
    (garmin / "Activity" / "run.fit").write_bytes(geo.running_fit())
    results = {r.file: r for r in usb.import_folder(garmin, store, tmp_path / "copies")}
    assert results["run.fit"].kind == "activity" and not results["run.fit"].skipped
    assert "not a readable TCX file" in results["broken.tcx"].skipped


@pytest.mark.parametrize("step, needle", [
    ({"duration": "10min", "target": "pace 0:00-4:00"}, "not a pace"),
    ({"duration": "2000000h"}, "out of range"),
    ({"duration": "0min"}, "is zero"),
    ({"duration": "10min", "target": "power 9999999999-9999999999"}, "out of range"),
])
def test_workout_values_out_of_range_are_clear_errors(services, step, needle):
    from engine.domains.everyday.garmin.tools import GarminWorkoutTool
    from tests.unit.domains.everyday.garmin.test_garmin_agent import _context as garmin_context

    context = garmin_context(services)
    result = asyncio.run(GarminWorkoutTool().run({"action": "create", "spec": {"name": "x", "steps": [step]}},
                                                 context))
    assert not result.ok and needle in result.output


def test_workout_is_really_read_back(services):
    from engine.domains.everyday.garmin.workouts import WorkoutError
    from engine.domains.everyday.garmin import tools as garmin_tools
    from tests.unit.domains.everyday.garmin.test_garmin_agent import _context as garmin_context

    context = garmin_context(services)
    spec = {"name": "4x1km", "steps": [{"type": "warmup", "duration": "10min"},
                                       {"repeat": 4, "steps": [{"type": "interval", "duration": "1km"},
                                                               {"type": "recovery", "duration": "2min"}]}]}
    tool = garmin_tools.GarminWorkoutTool()
    result = asyncio.run(tool.run({"action": "create", "spec": spec}, context))
    assert result.ok and "read back with CarlEgid's FIT reader" in result.output
    import engine.domains.everyday.garmin.workouts as workouts
    real = workouts.workout_fit
    try:
        # a damaged CRC is caught: its last byte flipped (the file holds its creation time, so a fixed byte could
        # already be the CRC's own one time in 256)
        workouts.workout_fit = lambda spec: (data := real(spec))[:-1] + bytes([data[-1] ^ 0xFF])
        with pytest.raises(WorkoutError, match="does not read back"):
            tool._write(spec, Path(context.workspace) / "outputs")
    finally:
        workouts.workout_fit = real


@pytest.mark.parametrize("text, value", [("5,23", 5.23), ("10.02", 10.02), ("1,234", 1234.0), ("1.234,5", 1234.5),
                                         ("1,234.5", 1234.5), ("1.234.567", 1234567.0), ("00:50:10", 3010.0)])
def test_connect_export_numbers_in_any_locale(text, value):
    from engine.domains.everyday.garmin.connect import _number

    assert _number(text) == pytest.approx(value)


# --------------------------------------------------------------------------- #
# History: GEDCOM calendars and ANSEL
# --------------------------------------------------------------------------- #

def test_gedcom_hebrew_year_is_not_a_gregorian_year():
    from engine.domains.humanities.history.gedcom import date_year

    assert date_year("@#DHEBREW@ 5600") is None and date_year("@#DJULIAN@ 1582") == 1582


def test_gedcom_ansel_letters_and_diacritics():
    from engine.domains.humanities.history import gedcom

    data = (b"0 HEAD\n1 CHAR ANSEL\n0 @I1@ INDI\n1 NAME Fran\xf0cois /M\xe8uller/\n"
            b"0 @I2@ INDI\n1 NAME Wojciech /\xa1\xe2od\xe2z/\n0 TRLR\n")
    tree = gedcom.read_gedcom(data)
    assert tree.encoding == "ansel"
    names = sorted(person.name for person in tree.people.values())
    assert names == ["François /Müller/", "Wojciech /Łódź/"]


# --------------------------------------------------------------------------- #
# Society: strikes, story grouping, paywalls, feed time zones
# --------------------------------------------------------------------------- #

def test_a_local_strike_without_region_is_not_national():
    from datetime import date

    from engine.domains.humanities.society.strikes import Strike, filter_strikes

    bari = Strike(date(2026, 10, 20), date(2026, 10, 20), "Trasporto pubblico locale", "Provinciale", "", "Bari")
    national = Strike(date(2026, 10, 21), date(2026, 10, 21), "Ferroviario", "Nazionale", "Italia")
    unknown = Strike(date(2026, 10, 22), date(2026, 10, 22), "Ferroviario")
    assert not bari.national and national.national and unknown.national
    kept = filter_strikes([bari, national, unknown], region="Emilia-Romagna")
    assert bari not in kept and national in kept


def test_story_groups_do_not_chain_unrelated_items():
    from engine.domains.humanities.society.stories import NewsItem, group_stories

    a = NewsItem("A", "Outlet A", "Terremoto Calabria scossa forte Cosenza paura", "https://a.example/1")
    b = NewsItem("B", "Outlet B", "Terremoto Calabria e sciopero treni Emilia-Romagna annunciato",
                 "https://b.example/1")
    c = NewsItem("C", "Outlet C", "Sciopero treni Emilia-Romagna annunciato venerdì", "https://c.example/1")
    d = NewsItem("D", "Outlet D", "Sciopero treni Emilia-Romagna annunciato per venerdì", "https://d.example/1")
    stories = group_stories([a, b, c, d])
    assert stories and all(not ({a.title, c.title} <= {item.title for item in group}) for group in stories)
    assert any({c.title, d.title} <= {item.title for item in group} for group in stories)


def test_paywall_marked_in_has_part_is_found():
    from engine.domains.humanities.society.articles import paywall_state

    page = ('<html><script type="application/ld+json">{"@type": "NewsArticle", "headline": "x", "hasPart": '
            '{"@type": "WebPageElement", "isAccessibleForFree": false, "cssSelector": ".paywall"}}</script></html>')
    paywalled, why = paywall_state(page)
    assert paywalled and "isAccessibleForFree" in why


def test_feed_dates_with_cest_and_without_a_zone(monkeypatch):
    import time

    from engine.tools.web.rss import normalize_date

    assert normalize_date("Sat, 10 Oct 2026 12:00:00 CEST") == "2026-10-10T10:00+00:00"
    assert normalize_date("Sat, 10 Oct 2026 12:00:00 +0200") == "2026-10-10T10:00+00:00"
    monkeypatch.setenv("TZ", "Europe/Rome")
    time.tzset()
    try:
        assert normalize_date("2026-10-10T12:00:00") == "2026-10-10T10:00+00:00"     # local time, not UTC
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()


# --------------------------------------------------------------------------- #
# Presence: unattended turns stay out of the diary; cues only in the user's own words
# --------------------------------------------------------------------------- #

def test_scheduled_turns_never_enter_the_diary(services, tmp_path, monkeypatch):
    from datetime import datetime

    from engine.domains.everyday.presence.diary import diary_store
    from tests.unit.agents.chat.test_agents_turns import setup
    from tests.unit.domains.framework.test_framework_on_demand import _turn
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    _project, runner, fake, _seen = setup(services, tmp_path, monkeypatch)
    services.settings.presence.diary = True
    store = diary_store(services)
    today = datetime.now().date()
    unattended = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, unattended, "check the backups and report", autonomous=True)
    assert store.entries(None, today) == []
    chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, chat, "ho parlato con Marco del progetto")
    assert [entry.get("conversation_id") for entry in store.entries(None, today)] == [chat["id"]]


@pytest.mark.parametrize("text", ["traduci: it is cold", "I can't see why the test fails",
                                  'translate "I am so tired, it is so dark" into Italian',
                                  "correggi: ho fame e fa freddo", "> it's freezing\nwhat tense is this?"])
def test_pragmatics_never_reads_cues_in_quoted_or_task_text(text):
    from engine.domains.everyday.presence.pragmatics import IMPLIED, analyse

    assert IMPLIED not in analyse(text).kinds()


def test_pragmatics_still_reads_the_users_own_words():
    from engine.domains.everyday.presence.pragmatics import IMPLIED, SELF_CORRECTION, analyse

    assert IMPLIED in analyse("fa freddo qui").kinds() and IMPLIED in analyse("I can't see in here.").kinds()
    corrected = analyse("chiama Marco, anzi Luca")
    assert SELF_CORRECTION in corrected.kinds() and corrected.corrected_text == "chiama Luca"


# --------------------------------------------------------------------------- #
# Analyst: engine=both compares the same data
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("method, header, rows, expected_rows", [
    ("pca", "a;b;c", ["1;2;3", "2;1;4", ";5;6", "4;3;1", "5;6;2", "3;3;3"], 5),
    ("mca", "a;b", ["x;p", "y;q", ";p", "x;q", "y;p", "x;"], 6),
])
def test_engine_both_gives_factominer_the_rows_numpy_used(services, tmp_path, monkeypatch, method, header, rows,
                                                          expected_rows):
    from engine.domains.framework import dependencies
    from engine.domains.humanities.social_science import rengine
    from engine.domains.humanities.social_science.tools import SocialFactorAnalysisTool
    from tests.unit.domains.humanities.social_science.test_socialscience_agent import _context as social_context

    table = tmp_path / "survey.csv"
    table.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    monkeypatch.setattr(dependencies, "require", lambda agent, keys, settings=None: "")
    sent = {}

    async def fake_run_fixed(context, script, parameters, folder, stem, readable, label):
        sent["csv"] = Path(parameters["data"]).read_text(encoding="utf-8").splitlines()
        path = folder / f"{stem}.R"
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(script, encoding="utf-8")
        return {"factominer_version": "2.11", "eig": [{"eigenvalue": 1.0}]}, path

    monkeypatch.setattr(rengine, "run_fixed", fake_run_fixed)
    context, _events = social_context(services)
    active = header.split(";")
    result = asyncio.run(SocialFactorAnalysisTool().run({"path": str(table), "method": method, "active": active,
                                                         "engine": "both"}, context))
    assert result.ok, result.output
    data_rows = sent["csv"][1:]
    assert len(data_rows) == expected_rows
    if method == "pca":
        assert all("" not in row.split(";") for row in data_rows)        # no row left for FactoMineR to impute
    else:
        assert all("" not in row.split(";") for row in data_rows) and any("NA" in row.split(";") for row in data_rows)
