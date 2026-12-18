"""
The "Geography" domain agent (engine/domains/humanities/geography/agent.py) in the domain-agent framework:

  - the declaration is valid and built in; offered on its Italian / English triggers, its file formats (attached and
    written) and "@geography", never on near misses (plain weather questions, "a watershed moment", MongoDB Atlas,
    Jurassic Park, fault tolerance...);
  - ChatRunner, multi-turn: unrelated turns byte-identical to agent.domain_agents off; a matching turn offers it with
    the same enum and turn note in every request; the next unrelated turn is back to identical; it adds no tool to
    the main loop (plain weather turns unchanged);
  - a delegated run: its own tools (no delegation; the Sun belongs to Astronomy), the playbook, a distance
    COMPUTED by geo_compute;
  - dependencies: the install message of each declared dependency for Linux / Windows / macOS, tools returning
    "not installed" (timezonefinder, the GeoNames file);
  - online sources (Open-Meteo, USGS, Nominatim, World Bank, OpenStreetMap tiles): declared with a status line
    before the contact, never a consent dialog (public, anonymous), nothing fetched for invalid requests;
  - access: a network user never gets the agent; only read-only tools run without a dialog; files are written only
    as NEW files in the chat's outputs folder, sources untouched.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture(autouse=True)
def fresh_dependencies():
    from engine.domains.framework import dependencies
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def agent():
    from engine.domains.framework import registry
    return registry.get("geography")


def context_for(services, conversation_id="geo-chat", restricted=False, interactive=False, events=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        if events is not None:
            events.append(event)

    return ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=emit,
                       restricted=restricted, interactive=interactive)


def statuses(events):
    return [e.data.get("text", "") for e in events if e.type == "status"]


def run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    assert "engine.domains.humanities.geography.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    declared = agent()
    assert declared is not None and registry.validate(declared) == []
    assert declared.owner_only and declared.playbook and not declared.main_tools
    tools = {factory().name: factory() for factory in declared.agent_tools}
    assert {"geo_compute", "geo_raster", "geo_weather", "geo_earthquakes", "geo_place", "geo_indicators",
            "geo_web_map"} == set(tools)
    for name in declared.auto_tools:                                    # only read-only tools run without a dialog
        assert tools[name].read_only, name
    for name in ("geo_raster", "geo_web_map"):
        assert not tools[name].read_only and name not in declared.auto_tools
    assert {"open_meteo", "open_meteo_geocoding", "usgs_earthquakes", "nominatim", "world_bank", "osm_tiles"} == \
        {s.key for s in declared.online}
    assert not any(s.consent for s in declared.online)                 # public, anonymous sources
    assert {"create_geo_file", "convert_geo_file", "inspect_file", "locate_me"} <= set(declared.tools)


def _decide(text, files=None):
    from engine.domains.framework import on_demand
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "geography"]
    on_demand._vectors.clear()
    decision = asyncio.run(on_demand.decide(fake_services(), candidates, text, files=files or []))
    return {o.name: o.reason for o in decision.offered}.get("geography")


@pytest.mark.parametrize("text", [
    "converti queste coordinate in UTM", "delimita il bacino idrografico da questo modello digitale del terreno",
    "qual è la classificazione di Köppen di Bologna?", "fammi un climogramma di Firenze",
    "elenca i terremoti di magnitudo superiore a 4 in Emilia-Romagna", "spiegami la tettonica delle placche",
    "in che era geologica si sono estinti i dinosauri? nel Cretaceo?", "calcola il punto di rugiada",
    "prepara una cartina muta delle regioni italiane", "una mappa coropletica della densità di popolazione",
    "lezione di geografia fisica sui ghiacciai", "carta sinottica e isobare di oggi",
    "convert these coordinates to MGRS", "compute the NDVI from these Sentinel-2 bands",
    "what is the Köppen climate classification of Rome?", "draw an elevation profile from the DEM",
    "list the earthquakes near Naples this year", "explain plate tectonics", "make a choropleth of GDP per head",
    "compute Moran's I for these values", "watershed delineation for this outlet", "open it in QGIS",
    "a lesson of human geography about migration", "what is the heat index at 35 degrees and 60% humidity?",
])
def test_offered_on_triggers(text):
    assert _decide(text) == "trigger", text


@pytest.mark.parametrize("text", [
    "che tempo fa domani a Bologna?", "what's the weather tomorrow?", "this was a watershed moment for the company",
    "create a MongoDB Atlas cluster", "watch Jurassic Park tonight", "add fault tolerance to the service",
    "convert this csv file to json", "map this list with a lambda in python", "fammi un riassunto della riunione",
    "la mappa concettuale del capitolo", "where are we?", "plan a trip to the sea",
])
def test_not_offered_on_near_misses(text):
    assert _decide(text) is None, text


def test_offered_on_file_formats_and_mention():
    assert _decide("what is in this file?", files=["comuni.gpkg"]) == "file"
    assert _decide("draw the slope of N44E010.hgt") == "file"
    assert _decide("convert italy-latest.osm.pbf to roads") == "file"
    assert _decide("read the lidar tile scan.laz") == "file"
    assert _decide("open the project bacino.qgz") == "file"
    assert _decide("read station.mseed") == "file"
    assert _decide("@geography help me") == "mention"


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _only_geography(services):
    """The other built-in domain agents stay out of the ChatRunner tests (bag-of-words embeddings are noise)."""
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"geography"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def test_unrelated_turns_byte_identical_relevant_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_geography(services)
    services.tool_selector.select = _with_delegation(services)
    unrelated = "tell me about the history of rome please"
    services.settings.agent.domain_agents = False
    off_chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, off_chat, unrelated)
    off = first_request(seen, 0)

    services.settings.agent.domain_agents = True
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    plain = first_request(seen, start)
    ids = (off_chat["id"], chat["id"])
    assert plain["schemas"] == off["schemas"] and _whole(plain, *ids) == _whole(off, *ids)
    assert "geography" not in _enum(plain)

    for message, reason in (("converti in UTM le coordinate del rifugio", "trigger"),
                            ("open comuni.gpkg and count the municipalities", "file"),
                            ("@geography how far is Pisa from Bologna?", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert all("geography" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        notes = {json.dumps(r["messages"][0], ensure_ascii=False) for r in requests}
        assert len(notes) == 1                                       # the same stable prompt in every request
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- geography: domain agent (Geography): Earth geography" in everything
        run_ = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run_["id"]) if e.get("type") == "on_demand_agents")
        assert {o["name"]: o["reason"] for o in decision["offered"]}["geography"] == reason

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_the_agent(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_geography(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "converti queste coordinate in UTM", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "geography" not in json.dumps(request["messages"]) and '"geography"' not in request["schemas"]
    from engine.domains.framework import registry

    assert registry.domain_run("geography", context_for(services, restricted=True)) is None


def test_no_main_loop_tool_weather_turns_unchanged(services):
    selector = services.tool_selector
    for text in ("what is the weather in rome?", "che tempo fa domani a Bologna?", "converti in UTM",
                 "earthquakes near me"):
        assert not [n for n in selector._optional_keyword_tools(text) if n.startswith("geo_")], text
    for name in ("geo_compute", "geo_weather", "geo_raster", "geo_web_map"):
        assert services.tools.get(name) is None                     # agent-only tools: the main loop never sees them
    assert services.permissions.policy_for("geo_compute") == "auto"
    assert services.permissions.policy_for("geo_web_map") != "auto"


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_computes_with_its_own_tools(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.tools.framework.base import ToolContext

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    registry.install(services)
    conversation = services.conversations.create_conversation(model=MODEL)

    async def emit(event):
        return None

    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          project_root=project)
    start = len(seen)
    fake.scripts = [call("geo_compute", operation="distance",
                         args={"points": [[44.4949, 11.3426], [43.7228, 10.4017]]}),
                    {"message": {"content": "About 114.2 km."}, "done": True}]
    report, _ = asyncio.run(run_specialist("geography", "how far is Pisa from Bologna as the crow flies?", context))
    assert report == "About 114.2 km."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    assert {"geo_compute", "geo_raster", "geo_weather", "geo_earthquakes", "geo_place", "geo_indicators",
            "geo_web_map", "create_geo_file", "convert_geo_file"} <= set(first["tools"])
    assert "astro_compute" not in first["tools"]                      # the Sun belongs to the Astronomy agent
    assert not {"delegate_task", "delegate_parallel", "find_tools"} & set(first["tools"])
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Geography" agent' in system and "Golden rule: you never compute" in system
    assert "## Online services" in system and "Open-Meteo" in system and "## Tools on this computer" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "geo distance — computed by CarlEgid" in result and "Vincenty (WGS84)" in result
    assert '\\"total_km\\": 114.' in result


def test_compute_tool_operations(services, tmp_path):
    from engine.domains.humanities.geography.tools import GeoComputeTool

    context = context_for(services)
    tool = GeoComputeTool()
    utm = run(tool, {"operation": "utm", "args": {"lat": "44°29'41.6\"N", "lon": "11°20'33.4\"E"}}, context)
    assert utm.ok and '"zone": 32' in utm.output and "Krüger" in utm.output
    back = run(tool, {"operation": "utm", "args": {"zone": 32, "easting": 686000, "northing": 4929000,
                                                   "hemisphere": "N"}}, context)
    assert back.ok and '"lat": 44.49' in back.output
    assert '"class": "Csa"' in run(tool, {"operation": "koppen", "args": {
        "temperature_c": [7.5, 8.2, 10.2, 12.6, 16.9, 20.8, 23.7, 24.0, 20.5, 16.4, 11.7, 8.6],
        "precipitation_mm": [67, 73, 58, 81, 53, 34, 19, 37, 73, 113, 111, 81], "latitude": 41.9}}, context).output
    assert '"name": "Cretaceous"' in run(tool, {"operation": "geologic_time", "args": {"age_ma": 70}}, context).output
    assert '"dew_point_c": 9.26' in run(tool, {"operation": "meteo", "args": {
        "quantity": "dew_point", "temperature_c": 20, "relative_humidity": 50}}, context).output
    area = run(tool, {"operation": "area", "args": {"polygon": [[43, 10], [43, 12], [44, 12], [44, 10]]}}, context)
    assert area.ok and '"area_km2": 17' in area.output
    geojson = tmp_path / "zones.geojson"
    geojson.write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [10 + i * 0.1, 43 + j * 0.1]},
         "properties": {"v": i + j}} for i in range(5) for j in range(5)]}))
    moran = run(tool, {"operation": "morans_i", "path": str(geojson), "args": {"attribute": "v", "k": 4}}, context)
    assert moran.ok and '"morans_i": 0.' in moran.output and geojson.read_text().startswith("{")
    bad = run(tool, {"operation": "horoscope"}, context)
    assert not bad.ok and "unknown operation" in bad.output
    missing = run(tool, {"operation": "distance", "args": {"points": [[1, 2]]}}, context)
    assert not missing.ok and "not computed" in missing.output


def test_raster_tool_writes_new_pictures_and_keeps_the_source(services, tmp_path):
    from engine.domains.humanities.geography.tools import GeoRasterTool

    values = np.tile(np.arange(40) * 5.0, (30, 1)) + np.arange(30)[:, None] * 2.0
    dem = tmp_path / "valley.asc"
    dem.write_text("ncols 40\nnrows 30\nxllcorner 10.0\nyllcorner 44.0\ncellsize 0.001\nNODATA_value -9999\n" +
                   "\n".join(" ".join(f"{v:g}" for v in row) for row in values) + "\n")
    before = dem.read_bytes()
    context = context_for(services)
    tool = GeoRasterTool()
    first = run(tool, {"operation": "hillshade", "path": str(dem)}, context)
    second = run(tool, {"operation": "hillshade", "path": str(dem)}, context)
    assert first.ok and second.ok, (first.output, second.output)
    assert first.files[0] != second.files[0] and all(f.parent == context.workspace / "outputs" for f in first.files)
    assert first.files[0].read_bytes()[:4] == b"\x89PNG"
    profile = run(tool, {"operation": "profile", "path": str(dem), "args": {"points": [[44.015, 10.0005],
                                                                                         [44.015, 10.0395]]}}, context)
    assert profile.ok and '"gain_m": 19' in profile.output and profile.files[0].name.endswith("_profile.png")
    info = run(tool, {"operation": "info", "path": str(dem)}, context)
    assert info.ok and '"rows": 30' in info.output and "degrees assumed" in info.output
    shed = run(tool, {"operation": "watershed", "path": str(dem), "args": {"lat": 44.0295, "lon": 10.0005}}, context)
    assert shed.ok and "catchment_area_km2" in shed.output
    assert dem.read_bytes() == before                                     # the user's DEM untouched
    assert not run(tool, {"operation": "slope", "path": str(tmp_path / "none.asc")}, context).ok
    assert not run(tool, {"operation": "ndvi", "red_path": str(dem)}, context).ok


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_every_dependency_has_an_install_message_per_os():
    from engine.domains.framework.dependencies import applies, missing_message

    for dep in agent().dependencies:
        for os_name in ("linux", "windows", "macos"):
            if not applies(dep, os_name):
                continue
            text = missing_message(dep, os_name)
            assert f"{dep.label} is not installed" in text and "Do not install it yourself" in text
            assert ("`" in text) or ("Download:" in text), (dep.key, os_name)
            assert dep.licence in text
    geonames = next(d for d in agent().dependencies if d.key == "geonames")
    assert "download.geonames.org" in missing_message(geonames, "linux")
    assert "Expand-Archive" in missing_message(geonames, "windows")
    qgis = next(d for d in agent().dependencies if d.key == "qgis_process")
    assert "winget install OSGeo.QGIS" in missing_message(qgis, "windows")
    assert "brew install --cask qgis" in missing_message(qgis, "macos")


def test_missing_timezonefinder_and_geonames_reported(services, monkeypatch, tmp_path):
    from engine.domains.framework import dependencies
    from engine.domains.humanities.geography.tools import GeoComputeTool, GeoPlaceTool

    monkeypatch.setattr(dependencies, "_engine_module", lambda name: name == "numpy")
    result = run(GeoComputeTool(), {"operation": "timezone", "args": {"lat": 43.8, "lon": 10.5}}, context_for(services))
    assert not result.ok and "timezonefinder is not installed: ask the user to install it" in result.output
    monkeypatch.setattr(services.settings.geography, "geonames_file", str(tmp_path / "missing.txt"))
    offline = run(GeoPlaceTool(), {"query": "Bologna", "source": "offline"}, context_for(services))
    assert not offline.ok and "GeoNames cities15000" in offline.output and "is not installed" in offline.output


# --------------------------------------------------------------------------- #
# Online sources
# --------------------------------------------------------------------------- #

def _fake_fetch(monkeypatch, answer, events):
    import engine.domains.humanities.geography as geography

    calls = []

    async def fetch(url, max_bytes=None):
        calls.append((url, list(statuses(events))))
        return answer(url) if callable(answer) else answer

    monkeypatch.setattr(geography, "fetch_json", fetch)
    return calls


def test_weather_forecast_declared_before_the_fetch(services, monkeypatch):
    from engine.domains.humanities.geography.tools import GeoWeatherTool

    events = []
    calls = _fake_fetch(monkeypatch, {"latitude": 43.84, "longitude": 10.5, "timezone": "Europe/Rome",
                                      "current": {"temperature_2m": 18.0, "weather_code": 2},
                                      "daily": {"time": ["2026-10-11"], "temperature_2m_max": [22.4],
                                                "weather_code": [61]}}, events)
    result = run(GeoWeatherTool(), {"latitude": 43.84, "longitude": 10.5, "days": 2},
                 context_for(services, events=events))
    assert result.ok and '"weather": "slight rain"' in result.output and "Open-Meteo" in result.output
    assert "api.open-meteo.com/v1/forecast?latitude=43.8400&longitude=10.5000" in calls[0][0]
    assert any("Open-Meteo" in text for text in calls[0][1])           # declared BEFORE the contact
    assert not [e for e in events if e.type == "permission_request"]    # public source: no dialog
    assert "from the coordinates given" in result.output


def test_weather_normals_compute_koppen(services, monkeypatch):
    from datetime import date, timedelta

    from engine.domains.humanities.geography.tools import GeoWeatherTool

    rome_t = [7.5, 8.2, 10.2, 12.6, 16.9, 20.8, 23.7, 24.0, 20.5, 16.4, 11.7, 8.6]
    rome_p = [67, 73, 58, 81, 53, 34, 19, 37, 73, 113, 111, 81]
    days, temps, rain = [], [], []
    day = date(2023, 1, 1)
    while day <= date(2024, 12, 31):
        length = ((day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)).day
        days.append(day.isoformat())
        temps.append(rome_t[day.month - 1])
        rain.append(rome_p[day.month - 1] / length)
        day += timedelta(days=1)
    calls = _fake_fetch(monkeypatch, {"daily": {"time": days, "temperature_2m_mean": temps,
                                                "precipitation_sum": rain}}, [])
    result = run(GeoWeatherTool(), {"mode": "normals", "latitude": 41.9, "longitude": 12.5, "start_year": 2023,
                                    "end_year": 2024}, context_for(services))
    assert result.ok and '"class": "Csa"' in result.output and "ERA5" in result.output
    assert "archive-api.open-meteo.com" in calls[0][0] and "start_date=2023-01-01" in calls[0][0]
    calls.clear()
    too_long = run(GeoWeatherTool(), {"mode": "normals", "latitude": 41.9, "longitude": 12.5, "start_year": 1950,
                                      "end_year": 2024}, context_for(services))
    assert not too_long.ok and calls == []


def test_weather_without_a_place_fetches_nothing(services, monkeypatch):
    from engine.domains.humanities.geography.tools import GeoWeatherTool

    calls = _fake_fetch(monkeypatch, {}, [])
    monkeypatch.setattr(services.location, "_report", None, raising=False)
    result = run(GeoWeatherTool(), {}, context_for(services))
    assert not result.ok and "no place known" in result.output and calls == []


def test_earthquakes_places_and_indicators(services, monkeypatch, tmp_path):
    from engine.domains.humanities.geography.tools import GeoEarthquakesTool, GeoIndicatorsTool, GeoPlaceTool

    events = []

    def answer(url):
        if "earthquake.usgs.gov" in url:
            return {"features": [{"id": "it1", "geometry": {"coordinates": [10.3, 44.2, 8.0]},
                                  "properties": {"mag": 4.2, "magType": "ml", "place": "Garfagnana",
                                                 "time": 1760000000000}}]}
        if "nominatim" in url:
            return [{"display_name": "Bologna, Emilia-Romagna", "lat": "44.494", "lon": "11.343"}]
        return [{"page": 1}, [{"country": {"value": "Italy"}, "countryiso3code": "ITA", "date": "2022",
                               "value": 196.6, "indicator": {"value": "Population density"}}]]

    calls = _fake_fetch(monkeypatch, answer, events)
    context = context_for(services, events=events)
    quakes = run(GeoEarthquakesTool(), {"latitude": 44, "longitude": 10.4, "radius_km": 80, "min_magnitude": 4},
                 context)
    assert quakes.ok and '"largest_magnitude": 4.2' in quakes.output and "USGS" in quakes.output
    assert '"complete": true' in quakes.output and '"limit": 100' in quakes.output
    capped = run(GeoEarthquakesTool(), {"latitude": 44, "longitude": 10.4, "limit": 1}, context)
    assert capped.ok and '"complete": false' in capped.output and "the catalogue may hold more" in capped.output
    assert any("USGS" in text for text in calls[0][1])
    bad = run(GeoEarthquakesTool(), {"order": "random"}, context)
    assert not bad.ok and len(calls) == 2                                 # nothing fetched for an invalid query

    monkeypatch.setattr(services.settings.geography, "geonames_file", str(tmp_path / "none.txt"))
    place = run(GeoPlaceTool(), {"query": "Bologna"}, context)
    assert place.ok and '"latitude": 44.494' in place.output and "ODbL" in place.output
    assert any("Nominatim" in text for text in calls[-1][1])
    dump = tmp_path / "IT.txt"
    dump.write_text("\t".join(["3181928", "Bologna", "Bologna", "", "44.49381", "11.33875", "P", "PPLA", "IT", "", "05",
                               "BO", "", "", "366133", "", "54", "Europe/Rome", "2024-01-01"]) + "\n")
    monkeypatch.setattr(services.settings.geography, "geonames_file", str(dump))
    fetched = len(calls)
    offline = run(GeoPlaceTool(), {"query": "bologna"}, context)
    assert offline.ok and "GeoNames (IT.txt, offline" in offline.output and len(calls) == fetched

    indicators = run(GeoIndicatorsTool(), {"countries": "ITA", "indicator": "EN.POP.DNST", "start_year": 2022},
                     context)
    assert indicators.ok and '"value": 196.6' in indicators.output and "CC BY 4.0" in indicators.output
    assert not [e for e in events if e.type == "permission_request"]


def test_web_map_declares_tiles_and_writes_new_files(services, tmp_path):
    from PIL import Image

    from engine.domains.humanities.geography.tools import GeoWebMapTool

    track = tmp_path / "walk.gpx"
    track.write_text('<?xml version="1.0"?><gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1">'
                     '<trk><name>walk</name><trkseg><trkpt lat="43.84" lon="10.50"/><trkpt lat="43.85" lon="10.51"/>'
                     '</trkseg></trk></gpx>')
    events = []
    context = context_for(services, events=events)
    first = run(GeoWebMapTool(), {"path": str(track), "title": "Walk"}, context)
    second = run(GeoWebMapTool(), {"path": str(track), "title": "Walk"}, context)
    assert first.ok and second.ok, first.output
    assert first.files[0] != second.files[0] and first.files[0].suffix == ".html"
    assert all(f.parent == context.workspace / "outputs" for f in first.files)
    assert any("OpenStreetMap" in text for text in statuses(events))
    assert "tile.openstreetmap.org" in first.files[0].read_text()
    blank = run(GeoWebMapTool(), {"data": {"waypoints": [{"name": "A", "lat": 43.8, "lon": 10.5}]},
                                  "background": "none"}, context)
    assert blank.ok and "tileLayer" not in blank.files[0].read_text()

    exif = Image.Exif()
    exif[0x8825] = {1: "N", 2: (43.0, 50.0, 0.0), 3: "E", 4: (10.0, 30.0, 0.0)}
    photos = tmp_path / "photos"
    photos.mkdir()
    Image.new("RGB", (8, 8)).save(photos / "tower.jpg", exif=exif)
    Image.new("RGB", (8, 8)).save(photos / "indoor.jpg")
    mapped = run(GeoWebMapTool(), {"photos": [str(photos)]}, context)
    assert mapped.ok and "1 photos have no GPS position: indoor.jpg" in mapped.output
    assert {f.suffix for f in mapped.files} == {".html", ".geojson"}
    assert sorted(p.name for p in photos.iterdir()) == ["indoor.jpg", "tower.jpg"]   # the photos untouched
    nothing = run(GeoWebMapTool(), {}, context)
    assert not nothing.ok and "give path, data or photos" in nothing.output


def test_shared_place_with_astronomy(services, monkeypatch):
    """The home place of Settings > astronomy is the default place of the Geography tools too."""
    from engine.domains.humanities.geography.tools import GeoWeatherTool

    monkeypatch.setattr(services.settings.astronomy, "latitude", 44.49)
    monkeypatch.setattr(services.settings.astronomy, "longitude", 11.34)
    monkeypatch.setattr(services.settings.astronomy, "place_name", "Bologna")
    calls = _fake_fetch(monkeypatch, {"daily": {"time": []}}, [])
    result = run(GeoWeatherTool(), {"mode": "forecast"}, context_for(services))
    assert result.ok and "latitude=44.4900&longitude=11.3400" in calls[0][0]
    assert "Bologna" in result.output and "the home place of Settings" in result.output


def test_files_of_the_tools_are_paths_read_only(services, tmp_path):
    from engine.tools.framework.base import PATH_SCOPE_READ
    from engine.domains.humanities.geography.tools import GeoComputeTool, GeoRasterTool, GeoWebMapTool

    for tool in (GeoComputeTool(), GeoRasterTool(), GeoWebMapTool()):
        assert tool.path_scope == PATH_SCOPE_READ
    targets = GeoRasterTool().target_paths({"red_path": str(tmp_path / "b04.tif"), "nir_path": str(tmp_path / "b08.tif")},
                                           context_for(services))
    assert {Path(t).name for t in targets} == {"b04.tif", "b08.tif"}


def test_a_path_inside_args_goes_through_the_same_permission_check(services, tmp_path):
    """geo_compute used to read args.path without the path permission check: a deny rule now covers it, and a network
    user's turn refuses it (the framework's nested path check, engine/tools/framework/call_paths.py, no special case)."""
    from engine.domains.humanities.geography.tools import GeoComputeTool
    from engine.security.permissions.path_rules import ACTION_DENY, PathRule, decide

    secret = tmp_path / "private" / "areas.geojson"
    secret.parent.mkdir()
    secret.write_text('{"type": "FeatureCollection", "features": []}', encoding="utf-8")
    tool, context = GeoComputeTool(), context_for(services)
    call = {"operation": "area", "args": {"path": str(secret)}}
    assert [Path(t) for t in tool.target_paths(call, context)] == [secret.resolve()]
    rule = PathRule(id="r1", action=ACTION_DENY, path=str(secret.parent), scope=tool.path_scope)
    decision = decide([rule], tool.path_scope, tool.target_paths(call, context), None)
    assert decision is not None and decision.action == ACTION_DENY
    assert tool.target_paths({"operation": "area", "path": str(secret)}, context) == tool.target_paths(call, context)
    from engine.tools.framework.access_guard import check_restricted_call

    refused = asyncio.run(check_restricted_call(tool, call, context_for(services, restricted=True)))
    assert refused and "path not allowed" in refused and str(secret) in refused
