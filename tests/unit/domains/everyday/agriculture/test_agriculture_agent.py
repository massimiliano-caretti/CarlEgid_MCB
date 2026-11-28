"""
The "Agriculture & Garden" domain agent (engine/domains/everyday/agriculture/agent.py) in the domain-agent framework:

  - the declaration is valid and built in; offered on its Italian / English triggers, its file names and
    "@agriculture", never on near misses (network pruning, a garden party, olive oil at the supermarket...);
  - ChatRunner, multi-turn: unrelated turns byte-identical to agent.domain_agents off; a matching turn offers it with
    the same enum and turn note in every request; the next unrelated turn is back to identical;
  - a delegated run: its own tools plus the reused ones (geo_raster, astro_compute, ha_control / ha_history,
    camera_snapshot), no free delegation (only its helper, chemistry), the playbook, a dose COMPUTED by agri_compute;
  - weather: Open-Meteo declared with a status line before the fetch, ET0 computed and compared, the irrigation
    proposals of the water balance, spraying windows; nothing fetched for invalid requests;
  - consent services (Pl@ntNet, Copernicus): no contact before the user's OK, a denial sends nothing, an unattended
    turn is refused; the photo never leaves without the key and the consent;
  - valves: ha_control on an irrigation valve ALWAYS asks (full access too), a denial does nothing, an unattended run
    is refused unless the owner wrote the exact rule;
  - identification offline (fake ONNX session) with the quarantine warning; dependencies per OS; files always new;
    a network user never gets the agent.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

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
    return registry.get("agriculture")


def context_for(services, conversation_id="agri-chat", restricted=False, interactive=True, events=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        if events is not None:
            events.append(event)

    return ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=emit,
                       restricted=restricted, interactive=interactive, computer_access=not restricted)


def dialogs(events):
    return [e for e in events if e.type == "permission_request"]


def statuses(events):
    return [e.data.get("text", "") for e in events if e.type == "status"]


def run(tool, arguments, context, events=None, services=None, decision=None):
    """Runs the tool, answering every dialog with `decision` (None = a dialog fails the test)."""
    async def scenario():
        task = asyncio.create_task(tool.run(arguments, context))
        while not task.done():
            await asyncio.sleep(0.005)
            for event in dialogs(events or []):
                if not event.data.get("_answered"):
                    event.data["_answered"] = True
                    assert decision is not None, f"unexpected dialog: {event.data.get('summary')}"
                    services.permissions.resolve(event.data["request_id"], decision)
        return await task
    return asyncio.run(scenario())


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    assert "engine.domains.everyday.agriculture.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    declared = agent()
    assert declared is not None and registry.validate(declared) == []
    assert declared.owner_only and declared.playbook and declared.boundary
    assert declared.can_call == ("chemistry",)
    tools = {factory().name: factory() for factory in declared.agent_tools}
    assert {"agri_compute", "agri_weather", "agri_station", "agri_identify", "agri_plantnet", "agri_parcels",
            "agri_sentinel", "agri_records", "agri_garden", "geo_raster", "astro_compute", "ha_control",
            "ha_history", "camera_snapshot"} == set(tools)
    for name in declared.auto_tools:                                    # only read-only tools run without a dialog
        assert tools[name].read_only, name
    for name in ("agri_plantnet", "agri_sentinel", "agri_records", "agri_garden", "ha_control"):
        assert name not in declared.auto_tools
    assert tools["ha_control"].always_confirm({}, None)                 # hardware: every call asks (D64)
    consent = {s.key for s in declared.online if s.consent}
    assert {"plantnet", "copernicus"} <= consent and "open_meteo" not in consent
    assert {"weather", "ha_state", "camera_list", "convert_geo_file"} <= set(declared.tools)


def _decide(text, files=None):
    from engine.domains.framework import on_demand
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "agriculture"]
    on_demand._vectors.clear()
    decision = asyncio.run(on_demand.decide(fake_services(), candidates, text, files=files or []))
    return {o.name: o.reason for o in decision.offered}.get("agriculture")


@pytest.mark.parametrize("text", [
    "quanta acqua devo dare all'oliveto?", "nel mio orto le zucchine hanno l'oidio",
    "quando faccio la potatura dell'olivo?", "dose di poltiglia bordolese per il vigneto",
    "aggiorna il quaderno di campagna", "fammi il piano di concimazione", "ho la varroa nell'arnia",
    "che pianta è questa?", "quanto metabisolfito per 100 litri di mosto?", "calendario di semina dei piselli",
    "voglio coltivare i pomodori sul balcone", "is copper fungicide allowed in organic farming?",
    "irrigation schedule for my orchard", "how many growing degree days since budburst?",
    "plan my raised beds with companion planting", "when is the last frost here?", "olive fly risk this week",
    "potential alcohol of my must", "pre-harvest interval of this fungicide",
])
def test_offered_on_triggers(text):
    assert _decide(text) == "trigger", text


@pytest.mark.parametrize("text", [
    "prune the neural network to make it smaller", "the garden party is on Saturday",
    "ho comprato l'olio d'oliva al supermercato", "harvest the e-mail addresses from this page",
    "la pianta di Roma con i monumenti", "seed the database with test data", "abito in Serra San Bruno",
    "find the root cause of the bug", "grape juice for the kids", "che tempo fa domani?", "the orto clinic",
    "a fertile imagination",
])
def test_not_offered_on_near_misses(text):
    assert _decide(text) is None, text


def test_offered_on_file_names_and_mention():
    assert _decide("what is in this file?", files=["ecowitt_2026-09.csv"]) == "file"
    assert _decide("read quaderno_di_campagna_2026.xlsx") == "file"
    assert _decide("open analisi_terreno_2026.pdf") == "file"
    assert _decide("@agriculture help me") == "mention"


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _only_agriculture(services):
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"agriculture"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def test_unrelated_turns_byte_identical_relevant_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_agriculture(services)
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
    assert "agriculture" not in _enum(plain)

    for message, reason in (("quanta acqua devo dare all'oliveto?", "trigger"),
                            ("open ecowitt_2026-09.csv and compute the ET0", "file"),
                            ("@agriculture when do I prune the vines?", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert all("agriculture" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        notes = {json.dumps(r["messages"][0], ensure_ascii=False) for r in requests}
        assert len(notes) == 1
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- agriculture: domain agent (Agriculture & Garden): agronomist" in everything
        run_ = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run_["id"]) if e.get("type") == "on_demand_agents")
        assert {o["name"]: o["reason"] for o in decision["offered"]}["agriculture"] == reason

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_the_agent(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_agriculture(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "quanta acqua devo dare all'oliveto?", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "agriculture" not in json.dumps(request["messages"]) and '"agriculture"' not in request["schemas"]
    from engine.domains.framework import registry

    assert registry.domain_run("agriculture", context_for(services, restricted=True)) is None


def test_agent_tools_never_in_the_main_loop(services):
    for name in ("agri_compute", "agri_weather", "agri_records", "agri_garden"):
        assert services.tools.get(name) is None
    for text in ("che tempo fa domani a Bologna?", "quanta acqua devo dare all'oliveto?"):
        assert not [n for n in services.tool_selector._optional_keyword_tools(text) if n.startswith("agri_")]
    assert services.permissions.policy_for("agri_compute") == "auto"
    assert services.permissions.policy_for("agri_records") != "auto"
    assert services.permissions.policy_for("agri_plantnet") != "auto"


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
    fake.scripts = [call("agri_compute", operation="dose",
                         args={"area_ha": 0.5, "dose_per_ha": 2.5, "dose_unit": "kg", "water_l_per_ha": 1000,
                               "tank_l": 200}),
                    {"message": {"content": "1.25 kg in all, 0.5 kg per tank."}, "done": True}]
    report, _ = asyncio.run(run_specialist("agriculture", "Bordeaux mixture for half a hectare", context))
    assert report == "1.25 kg in all, 0.5 kg per tank."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    assert {"agri_compute", "agri_weather", "agri_records", "geo_raster", "astro_compute", "ha_control",
            "camera_snapshot", "weather"} <= set(first["tools"])
    assert not {"delegate_parallel", "find_tools"} & set(first["tools"])
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Agriculture & Garden" agent' in system and "Golden rule: you never compute" in system
    assert "## Online services" in system and "Pl@ntNet" in system and "Your scope:" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "agri dose — computed by CarlEgid" in result and '\\"total_product\\": 1.25' in result
    assert "follow the product label" in result


def test_compute_tool_failures_are_explained(services):
    from engine.domains.everyday.agriculture.tools import AgriComputeTool

    context = context_for(services)
    bad = run(AgriComputeTool(), {"operation": "horoscope"}, context)
    assert not bad.ok and "unknown operation" in bad.output
    no_label = run(AgriComputeTool(), {"operation": "dose", "args": {"area_ha": 1}}, context)
    assert not no_label.ok and "label dose" in no_label.output
    crop = run(AgriComputeTool(), {"operation": "crop", "args": {"crop": "mandrake"}}, context)
    assert not crop.ok and "not in the FAO-56 tables" in crop.output


# --------------------------------------------------------------------------- #
# Weather (Open-Meteo, declared)
# --------------------------------------------------------------------------- #

def _forecast_answer():
    from datetime import date, timedelta

    times, temps, dews, winds, rads, rains, probs = [], [], [], [], [], [], []
    first = date.today() - timedelta(days=3)
    for day in range(7):
        for hour in range(24):
            times.append(f"{first + timedelta(days=day)}T{hour:02d}:00")
            temps.append(16 + 10 * max(0, 1 - abs(hour - 14) / 10))
            dews.append(12.0)
            winds.append(2.5)
            rads.append(max(0.0, 800 * (1 - abs(hour - 13) / 7)))
            rains.append(0.0)
            probs.append(0)
    days = [str(first + timedelta(days=d)) for d in range(7)]
    return {"latitude": 43.84, "longitude": 10.5, "elevation": 20.0,
            "hourly": {"time": times, "temperature_2m": temps, "dew_point_2m": dews, "relative_humidity_2m":
                       [60] * len(times), "wind_speed_10m": winds, "wind_gusts_10m": [4.0] * len(times),
                       "shortwave_radiation": rads, "precipitation": rains, "precipitation_probability": probs},
            "daily": {"time": days, "et0_fao_evapotranspiration": [4.5] * 7}}


def _fake_fetch(monkeypatch, answer, events):
    import engine.domains.humanities.geography as geography

    calls = []

    async def fetch(url, max_bytes=None):
        calls.append((url, list(statuses(events))))
        return answer(url) if callable(answer) else answer

    monkeypatch.setattr(geography, "fetch_json", fetch)
    return calls


def test_weather_et0_and_irrigation(services, monkeypatch):
    from engine.domains.everyday.agriculture.tools import AgriWeatherTool

    events = []
    calls = _fake_fetch(monkeypatch, _forecast_answer(), events)
    context = context_for(services, events=events)
    et0 = run(AgriWeatherTool(), {"mode": "et0", "latitude": 43.84, "longitude": 10.5}, context, events)
    assert et0.ok, et0.output
    assert "api.open-meteo.com/v1/forecast" in calls[0][0] and "shortwave_radiation" in calls[0][0]
    assert any("Open-Meteo" in text for text in calls[0][1])          # declared BEFORE the contact
    assert not dialogs(events) and '"et0_mm": ' in et0.output and "cross-check" in et0.output
    water = run(AgriWeatherTool(), {"mode": "water", "latitude": 43.84, "longitude": 10.5, "crop": "olivo",
                                    "texture": "sandy loam", "area_m2": 1000, "plants": 40}, context, events)
    assert water.ok, water.output
    assert "next_irrigations" in water.output and "Kc mid (0.7)" in water.output
    spray = run(AgriWeatherTool(), {"mode": "spray", "latitude": 43.84, "longitude": 10.5}, context, events)
    assert spray.ok and "windows" in spray.output and "label" in spray.output
    fetched = len(calls)
    bad = run(AgriWeatherTool(), {"mode": "gdd", "latitude": 43.84, "longitude": 10.5, "start": "2999-01-01"},
              context, events)
    assert not bad.ok and len(calls) == fetched                        # nothing fetched for an invalid request
    assert not run(AgriWeatherTool(), {"mode": "astrology"}, context, events).ok


def test_weather_gdd_from_the_archive(services, monkeypatch):
    from datetime import date, timedelta

    from engine.domains.everyday.agriculture.tools import AgriWeatherTool

    def answer(url):
        start = date.today() - timedelta(days=200)
        days = [str(start + timedelta(days=i)) for i in range(201)]
        return {"daily": {"time": days, "temperature_2m_max": [25.0] * len(days),
                          "temperature_2m_min": [15.0] * len(days)}}

    calls = _fake_fetch(monkeypatch, answer, [])
    start = (date.today() - timedelta(days=150)).isoformat()
    result = run(AgriWeatherTool(), {"mode": "gdd", "latitude": 43.84, "longitude": 10.5, "start": start,
                                     "preset": "grapevine"}, context_for(services))
    assert result.ok, result.output
    assert "archive-api.open-meteo.com" in calls[0][0] and "api.open-meteo.com/v1/forecast" in calls[1][0]
    assert '"to_date": 1510' in result.output                          # 151 days x (20 - 10) up to today


# --------------------------------------------------------------------------- #
# Consent services
# --------------------------------------------------------------------------- #

def test_plantnet_needs_key_and_consent(services, monkeypatch, tmp_path):
    from PIL import Image

    import engine.domains.everyday.agriculture.identify as identify
    from engine.domains.everyday.agriculture.tools import AgriPlantNetTool

    photo = tmp_path / "leaf.jpg"
    Image.new("RGB", (16, 16)).save(photo)
    sent = []

    async def fake_plantnet(path, key, organ, project, lang, top_k, timeout=60.0, url_template=""):
        assert url_template == services.settings.agriculture.plantnet_url      # the setting is what is called
        sent.append(path)
        return [{"label": "Popillia japonica", "confidence": 0.7}]

    monkeypatch.setattr(identify, "plantnet", fake_plantnet)
    monkeypatch.delenv("PLANTNET_API_KEY", raising=False)
    events = []
    context = context_for(services, events=events)
    no_key = run(AgriPlantNetTool(), {"path": str(photo)}, context, events, services)
    assert not no_key.ok and "my.plantnet.org" in no_key.output and sent == [] and not dialogs(events)
    monkeypatch.setenv("PLANTNET_API_KEY", "test-key")
    denied = run(AgriPlantNetTool(), {"path": str(photo)}, context, events, services, "deny")
    assert not denied.ok and sent == [] and dialogs(events)[0].data["tool"] == "online:plantnet"
    unattended_events = []
    unattended = context_for(services, conversation_id="agri-auto", interactive=False, events=unattended_events)
    refused = run(AgriPlantNetTool(), {"path": str(photo)}, unattended, unattended_events, services)
    assert not refused.ok and sent == []
    allowed_events = []
    allowed = run(AgriPlantNetTool(), {"path": str(photo)}, context_for(services, "agri-2", events=allowed_events),
                  allowed_events, services, "allow_once")
    assert allowed.ok and sent == [photo] and "QUARANTINE: Popillia japonica" in allowed.output
    assert AgriPlantNetTool().remote_destination({}, context).startswith("Pl@ntNet")


def test_copernicus_search_after_consent_only(services, monkeypatch):
    from engine.domains.everyday.agriculture.tools import AgriSentinelTool

    events = []
    calls = _fake_fetch(monkeypatch, {"value": [{"Name": "S2A_MSIL2A_1", "ContentDate": {"Start": "2026-06-02T10:00Z"},
                                                 "Attributes": [{"Name": "cloudCover", "Value": 4.0}]}]}, events)
    context = context_for(services, events=events)
    denied = run(AgriSentinelTool(), {"latitude": 43.8, "longitude": 10.5}, context, events, services, "deny")
    assert not denied.ok and calls == []
    events2 = []
    ok = run(AgriSentinelTool(), {"latitude": 43.8, "longitude": 10.5, "start": "2026-06-01", "end": "2026-06-30"},
             context_for(services, "agri-4", events=events2), events2, services, "allow_once")
    assert ok.ok and "S2A_MSIL2A_1" in ok.output and "catalogue.dataspace.copernicus.eu" in calls[-1][0]
    assert not run(AgriSentinelTool(), {}, context, events, services).ok


# --------------------------------------------------------------------------- #
# Valves through Home Assistant
# --------------------------------------------------------------------------- #

@pytest.fixture()
def ha_valve(services, monkeypatch):
    from engine.domains.everyday.homeassistant import config
    from tests.support.fakes.ha_fake_server import TOKEN, running_fake_ha

    with running_fake_ha() as fake:
        fake.states["valve.orto_irrigazione"] = {
            "entity_id": "valve.orto_irrigazione", "state": "closed", "last_changed": "2026-10-02T23:00:00+00:00",
            "last_updated": "2026-10-02T23:00:00+00:00", "attributes": {"friendly_name": "Irrigazione orto"}}
        fake.services["valve"] = ["open_valve", "close_valve"]
        monkeypatch.delenv("CARLEGID_HA_TOKEN", raising=False)
        config.save(services.settings, url=fake.url)
        config.token_store(services.settings).save(TOKEN)
        yield fake


def test_valve_always_asks_and_is_refused_unattended(services, ha_valve):
    from engine.domains.framework import registry

    run_ = registry.domain_run("agriculture", context_for(services))
    control = next(t for t in run_.extra_tools if t.name == "ha_control")
    services.permissions.set_full_access("agri-chat", True)                 # full access never answers it
    arguments = {"service": "valve.open_valve", "targets": ["valve.orto_irrigazione"]}
    events = []
    denied = run(control, arguments, context_for(services, events=events), events, services, "deny")
    assert not denied.ok and dialogs(events) and not ha_valve.calls
    events = []
    unattended = run(control, arguments, context_for(services, "agri-auto", interactive=False, events=events), events,
                     services)
    assert not unattended.ok and "nobody can confirm" in unattended.output and not ha_valve.calls
    events = []
    allowed = run(control, arguments, context_for(services, events=events), events, services, "allow_once")
    assert allowed.ok and ha_valve.calls and ha_valve.calls[-1]["domain"] == "valve"


# --------------------------------------------------------------------------- #
# Identification, dependencies, files
# --------------------------------------------------------------------------- #

def test_identify_offline_with_quarantine_warning(services, monkeypatch, tmp_path):
    import numpy as np
    from PIL import Image

    import engine.domains.everyday.agriculture.tools as tools
    from engine.domains.framework import dependencies

    model, labels = tmp_path / "plant.onnx", tmp_path / "labels.txt"
    model.write_bytes(b"onnx")
    labels.write_text("Popillia japonica\nCetonia aurata\n")
    monkeypatch.setattr(services.settings.agriculture, "plant_model", str(model))
    monkeypatch.setattr(services.settings.agriculture, "plant_labels", str(labels))
    photo = tmp_path / "beetle.jpg"
    Image.new("RGB", (40, 40), (20, 160, 60)).save(photo)

    class Session:
        def __init__(self, path):
            pass

        def get_inputs(self):
            return [SimpleNamespace(name="x")]

        def run(self, outputs, feeds):
            return [np.array([[3.0, 1.0]], dtype=np.float32)]

    monkeypatch.setattr(tools.identify, "SESSION_FACTORY", Session)
    monkeypatch.setattr(dependencies, "_engine_module", lambda name: True)
    result = run(tools.AgriIdentifyTool(), {"path": str(photo)}, context_for(services))
    assert result.ok, result.output
    assert '"label": "Popillia japonica"' in result.output and '"confidence": 0.88' in result.output
    assert "QUARANTINE: Popillia japonica" in result.output and "Servizio Fitosanitario" in result.output
    model.unlink()
    dependencies.clear_cache()
    missing = run(tools.AgriIdentifyTool(), {"path": str(photo)}, context_for(services))
    assert not missing.ok and "is not installed" in missing.output and "analyze_image" in missing.output


def test_every_dependency_has_an_install_message_per_os():
    from engine.domains.framework.dependencies import applies, missing_message

    for dep in agent().dependencies:
        for os_name in ("linux", "windows", "macos"):
            if not applies(dep, os_name):
                continue
            text = missing_message(dep, os_name)
            assert f"{dep.label} is not installed" in text and "Do not install it yourself" in text
            assert ("`" in text) or ("Download:" in text), (dep.key, os_name)
    gdal = next(d for d in agent().dependencies if d.key == "gdal")
    assert "apt install gdal-bin" in missing_message(gdal, "linux")
    assert "brew install gdal" in missing_message(gdal, "macos")
    assert "OSGeo.QGIS" in missing_message(gdal, "windows")


def test_files_are_new_and_registers_are_carlegids(services, tmp_path, monkeypatch):
    from engine.domains.everyday.agriculture.tools import AgriGardenTool, AgriRecordsTool

    monkeypatch.setattr(services.settings.agriculture, "data_dir", str(tmp_path / "agri"))
    context = context_for(services)
    beds = [{"name": "A", "width_m": 1.2, "length_m": 3,
             "rows": [{"crop": "tomato", "row_spacing_m": 0.6, "plant_spacing_m": 0.5}]}]
    first = run(AgriGardenTool(), {"action": "layout", "beds": beds, "title": "orto"}, context)
    second = run(AgriGardenTool(), {"action": "layout", "beds": beds, "title": "orto"}, context)
    assert first.ok and second.ok and set(first.files).isdisjoint(second.files)
    assert all(f.parent == context.workspace / "outputs" for f in first.files + second.files)
    assert {f.suffix for f in first.files} == {".svg", ".dxf"} and '"tomato": 12' in first.output
    calendar = run(AgriGardenTool(), {"action": "calendar", "events": [{"date": "2026-03-01", "title": "Semina"}]},
                   context)
    assert calendar.ok and calendar.files[0].suffix == ".ics"
    added = run(AgriRecordsTool(), {"action": "add", "kind": "register", "entry": {
        "date": "2026-05-10", "type": "treatment", "crop": "vite", "product": "Poltiglia", "dose": 2.5,
        "target": "peronospora", "phi_days": 20}}, context)
    assert added.ok and (tmp_path / "agri" / "register.csv").exists() and "2026-05-30" in added.output
    exported = run(AgriRecordsTool(), {"action": "export", "kind": "register"}, context)
    assert exported.ok and exported.files[0].suffix == ".xlsx"
    assert exported.files[0].parent == context.workspace / "outputs"
    assert AgriRecordsTool().permission_summary({"action": "add"}).startswith("Add a row")
