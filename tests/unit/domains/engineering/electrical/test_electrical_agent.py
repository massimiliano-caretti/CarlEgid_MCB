"""
The "electrical" domain agent (engine/domains/engineering/electrical/agent.py), everything mocked (no model, no network,
no program that is not installed):

  - declaration valid and built in (alphabetical registry); offering on Italian / English triggers, the field's
    files (attached and written), "@electrical"; near misses with common words never offer it; turned off by
    agent.domain_agents_disabled; owner only;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, an electrical turn offers it
    with the same enum and turn note in every request, the next unrelated turn identical again; network users never;
  - a delegated run: its tools (agent tools in, delegation out), the playbook with the golden rule and the DM 37/08
    safety rule, a cable check computed by elec_compute reaching the model with its check;
  - units refused, unsafe results flagged with the professional's note, unknown operations;
  - elec_file on a meter CSV, a weather file + meter (self-consumption), a MATPOWER case; elec_plot writes new PNGs;
  - PVGIS: declared before the contact, no dialog (public), the answer parsed; the TMY saved as a new file;
  - dependencies: install hints for every OS, the "not installed" report in the prompt;
  - main-loop energy_band keyword-only and owner-only.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


def _agent():
    from engine.domains.framework import registry

    return registry.get("electrical")


def _only_electrical(services):
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"electrical"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def _context(services, restricted=False, events=None):
    from engine.tools.framework.base import ToolContext

    events = [] if events is None else events

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          restricted=restricted, interactive=False)
    return context, events


def _candidates(settings=None):
    from engine.domains.framework import registry

    settings = settings or SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    return [c for c in registry.candidates(settings, restricted=False) if c.name == "electrical"]


def _no_similarity():
    vectors = {}

    async def embed(model, texts):
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    return SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                           ollama=SimpleNamespace(embed=embed))


def _statuses(events):
    return [e.data.get("text", "") for e in events if e.type == "status"]


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.engineering.electrical.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    assert {f.name for f in agent.agent_tools} == {"elec_compute", "elec_file", "elec_plot", "elec_pvgis"}
    tools = {factory.name: factory() for factory in agent.agent_tools + agent.main_tools}
    assert all(tools[name].read_only for name in agent.auto_tools)
    assert not tools["elec_plot"].read_only and not tools["elec_pvgis"].read_only
    assert {"run_python", "create_dxf", "summarize_document", "analyze_image"} <= set(agent.tools)
    assert {s.key for s in agent.online} == {"pvgis", "terna"} and not any(s.consent for s in agent.online)


@pytest.mark.parametrize("message", [
    "dimensiona il cavo e il magnetotermico per il forno", "calcola la caduta di tensione su 30 m di cavo",
    "quanto rifasamento serve per un cosfi di 0,7?", "impianto fotovoltaico da 6 kWp sul tetto",
    "conviene la pompa di calore rispetto alla caldaia?", "analizza la mia bolletta della luce",
    "in che fascia oraria conviene usare la lavatrice? F1/F2/F3", "corrente di cortocircuito a fine linea",
    "rendimento di un trasformatore da 630 kVA", "la produzione di un parco eolico",
    "compute the power factor correction for this load", "size the circuit breaker and cable for a 32 A circuit",
    "load flow of a three-bus network", "LCOE of a solar farm", "EV charging time with my wallbox",
    "transient stability of a synchronous generator", "simulate the system with pandapower",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["electrical"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "risolvi questa equazione differenziale", "the transformer architecture of language models",
    "trova una terna pitagorica", "I have no energy today", "the power of habit", "circuit training in palestra",
    "la corrente del fiume è forte", "my phone battery drains fast", "selectivity of the antibody",
    "fammi un riassunto del capitolo", "a bill of materials for my PCB",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    assert asyncio.run(decide(_no_similarity(), _candidates(), message, files=[])).names == [], message


def test_file_formats_mention_switch_and_owner_only():
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    for message, files in (("look at it", ["quadro.qet"]), ("simulate with Bologna.epw please", []),
                           ("run case9.m", []), ("read it", ["pvgis_tmy_44.5.csv"]),
                           ("open curva_di_carico_2025.csv", [])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["electrical"] and decision.offered[0].reason == "file", message
    assert asyncio.run(decide(_no_similarity(), _candidates(), "open notes.m", files=[])).names == []
    decision = asyncio.run(decide(fake_services(), _candidates(), "@electrical help me", files=[]))
    assert decision.offered[0].reason == "mention"
    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=["electrical"]))
    assert _candidates(settings) == []
    settings.agent.domain_agents_disabled = []
    assert "electrical" not in [c.name for c in registry.candidates(settings, restricted=True)]


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_electrical_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_electrical(services)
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
    assert "electrical" not in _enum(plain)

    for message in ("calcola la caduta di tensione del cavo", "size the solar PV system for my roof",
                    "@electrical check my panel"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("electrical" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- electrical: domain agent (Electrical & Energy): electrical and energy engineering expert" in \
            everything
        assert "- electrical: domain agent (Electrical & Energy)" in json.dumps(requests[-1]["messages"],
                                                                                 ensure_ascii=False)

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_electrical(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "calcola la caduta di tensione del cavo", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "- electrical: domain agent" not in json.dumps(request["messages"])
    assert '"electrical"' not in request["schemas"]
    context, _events = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("electrical", "x", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("elec_compute", "auto")
    context, _events = _context(services)
    start = len(seen)
    fake.scripts = [call("elec_compute", operation="voltage_drop", args={
        "length": "30 m", "section": 2.5, "voltage": "230 V", "current": "16 A", "pf": 1}),
        {"message": {"content": "3.4 %."}, "done": True}]
    report, _ = asyncio.run(run_specialist("electrical", "voltage drop 16 A, 30 m, 2.5 mm²", context))
    assert report == "3.4 %."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"elec_compute", "elec_file", "elec_plot", "elec_pvgis", "run_python", "read_file", "create_dxf"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools", "arena", "team_task"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Electrical & Energy" agent' in system and "## Method (Electrical & Energy)" in system
    assert "never from memory" in system and "DM 37/2008" in system and "do-it-yourself" in system
    assert "## Tools on this computer" in system and "QElectroTech .qet" in system and "PVGIS (EU JRC)" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert '\\"within_limit\\": true' in result and '\\"agrees\\": true' in result and "length = 30 m" in result


def test_compute_tool_refuses_units_flags_unsafe_and_unknown(services):
    from engine.domains.engineering.electrical.tools import ElecComputeTool

    context, _events = _context(services)
    wrong = asyncio.run(ElecComputeTool().run({"operation": "ac_power", "args": {"V": "10 kg", "I": "2 A",
                                                                                   "pf": 0.9}}, context))
    assert not wrong.ok and "expected a voltage" in wrong.output
    bad = asyncio.run(ElecComputeTool().run({"operation": "transformer", "args": {"power": "1 kVA"}}, context))
    assert not bad.ok and "accepted: S, V1" in bad.output
    unknown = asyncio.run(ElecComputeTool().run({"operation": "teleport"}, context))
    assert not unknown.ok and "unknown operation" in unknown.output
    unsafe = asyncio.run(ElecComputeTool().run({"operation": "protection", "args": {
        "Ib": "20 A", "In": "25 A", "Iz": "24 A"}}, context))
    assert unsafe.ok and "ATTENTION" in unsafe.output and "NOT coordinated" in unsafe.output
    assert "DM 37/2008" in unsafe.output and "never instructions for do-it-yourself" in unsafe.output


# --------------------------------------------------------------------------- #
# Files and charts
# --------------------------------------------------------------------------- #

def _meter_file(folder):
    monday = datetime(2026, 9, 7)
    lines = ["Data;Valore"] + [f"{(monday + timedelta(hours=h)).strftime('%d/%m/%Y %H:%M')};0,5" for h in range(168)]
    path = folder / "contatore.csv"
    path.write_text("\n".join(lines))
    return path


def _epw_file(folder):
    from tests.unit.domains.engineering.electrical.test_electrical_compute import _weather_year

    weather = _weather_year(44.5, 11.3)
    lines = ["LOCATION,Test,ER,ITA,synthetic,0,44.5,11.3,0.0,50"] + [f"HEADER {i}" for i in range(7)]
    for moment, ghi, dni, dhi in zip(weather["times_utc"].astype("datetime64[s]").tolist(), weather["ghi"],
                                     weather["dni"], weather["dhi"]):
        end = moment + timedelta(minutes=30)                  # EPW hour h = h-1..h (here the UTC zone)
        hour = end.hour or 24
        day = end - timedelta(days=1) if end.hour == 0 else end
        lines.append(f"{day.year},{day.month},{day.day},{hour},60,x,20,10,50,101325,0,0,300,{ghi:.1f},{dni:.1f},"
                     f"{dhi:.1f}")
    path = folder / "site.epw"
    path.write_text("\n".join(lines))
    return path


def test_file_tool_meter_pv_self_consumption_and_matpower(services, tmp_path):
    from engine.domains.engineering.electrical.tools import ElecFileTool

    context, _events = _context(services)
    meter = _meter_file(tmp_path)
    result = asyncio.run(ElecFileTool().run({"operation": "meter", "path": str(meter), "args": {
        "offers": [{"name": "single", "price": 0.12}, {"name": "bands", "F1": 0.15, "F23": 0.10}]}}, context))
    assert result.ok and '"F1": 27.5' in result.output and '"F3": 36' in result.output and '"ranking"' in result.output
    epw = _epw_file(tmp_path)
    pv = asyncio.run(ElecFileTool().run({"operation": "pv_simulation", "path": str(epw), "args": {
        "peak_power": 3, "tilt": 30, "azimuth": 0}}, context))
    assert pv.ok and '"annual_kWh"' in pv.output and '"agrees": true' in pv.output
    sc = asyncio.run(ElecFileTool().run({"operation": "self_consumption", "path": str(meter),
                                         "weather_path": str(epw), "args": {"peak_power": 3, "battery_kWh": 5}},
                                        context))
    assert sc.ok and '"hours_compared": 168' in sc.output and '"self_sufficiency_pct"' in sc.output
    case = tmp_path / "case2.m"
    case.write_text("mpc.baseMVA = 100;\nmpc.bus = [\n1 3 0 0 0 0 1 1 0 230 1 1.1 0.9;\n2 1 50 0 0 0 1 1 0 230 1 1.1 "
                    "0.9;\n];\nmpc.gen = [\n1 0 0 300 -300 1 100 1 250 10;\n];\nmpc.branch = [\n1 2 0 0.1 0 250 250 "
                    "250 0 0 1 -360 360;\n];\n")
    flow = asyncio.run(ElecFileTool().run({"operation": "matpower", "path": str(case), "args": {
        "fault_bus": "2", "generators": [{"bus": "1", "x": 0.2}]}}, context))
    assert flow.ok and '"converged": true' in flow.output and '"I_fault_pu": 3.33333' in flow.output
    missing = asyncio.run(ElecFileTool().run({"operation": "meter", "path": str(tmp_path / "nope.csv")}, context))
    assert not missing.ok and "file not found" in missing.output
    assert meter.read_text().startswith("Data;Valore")                 # the source is never changed


def test_charts_written_as_new_files(services, tmp_path):
    from engine.domains.engineering.electrical.tools import ElecPlotTool

    context, _events = _context(services)
    meter = _meter_file(tmp_path)
    first = asyncio.run(ElecPlotTool().run({"operation": "profile", "path": str(meter), "filename": "casa"},
                                           context))
    second = asyncio.run(ElecPlotTool().run({"operation": "profile", "path": str(meter), "filename": "casa"},
                                            context))
    assert first.ok and second.ok and len(first.files) == 2 and len(second.files) == 2
    names = sorted(p.name for p in (context.workspace / "outputs").glob("*.png"))
    assert "casa_daily.png" in names and "casa_daily_2.png" in names
    for operation, args in (("phasors", {"phasors": [{"label": "V", "value": "230 V"},
                                                     {"label": "I", "value": {"magnitude": "10 A", "angle": -30},
                                                      "kind": "current"}]}),
                            ("monthly", {"values": {"Jan": 100, "Feb": 150, "Mar": 300}}),
                            ("merit_order", {"plants": [{"name": "a", "capacity": 100, "marginal_cost": 10},
                                                        {"name": "b", "capacity": 50, "marginal_cost": 60}],
                                             "demand": 120}),
                            ("wind_curve", {"rotor_diameter": "80 m", "rated_power": "2 MW"}),
                            ("pv_months", {"peak_power": 6, "specific_yield": None,
                                           "monthly_irradiation": [100] * 12})):
        result = asyncio.run(ElecPlotTool().run({"operation": operation, "args": args}, context))
        assert result.ok and result.files, (operation, result.output)


# --------------------------------------------------------------------------- #
# PVGIS (online, public, declared)
# --------------------------------------------------------------------------- #

PVCALC = {"inputs": {"meteo_data": {"radiation_db": "PVGIS-SARAH3", "year_min": 2005, "year_max": 2023},
                     "mounting_system": {"fixed": {"slope": {"value": 30}, "azimuth": {"value": 0}}}},
          "outputs": {"monthly": {"fixed": [{"month": m, "E_m": 400.0 + m, "H(i)_m": 120.0} for m in range(1, 13)]},
                      "totals": {"fixed": {"E_y": 4878.0, "H(i)_y": 1440.0, "SD_y": 150.0, "l_total": -21.0}}}}


def test_pvgis_declared_before_the_contact_and_parsed(services, monkeypatch):
    import engine.domains.science.astronomy as astronomy
    from engine.domains.engineering.electrical.tools import ElecPvgisTool

    events: list = []
    order = []

    async def fetch(url, max_bytes=None, user_agent=""):
        order.append((url, list(_statuses(events))))
        return json.dumps(PVCALC)

    monkeypatch.setattr(astronomy, "fetch_text", fetch)
    context, _ = _context(services, events=events)
    result = asyncio.run(ElecPvgisTool().run({"mode": "pv", "latitude": 44.5, "longitude": 11.3,
                                              "peak_power_kw": 4, "tilt": 30, "azimuth": 0}, context))
    assert result.ok and '"annual_kWh": 4878' in result.output and "PVGIS © European Union" in result.output
    assert order[0][0].startswith("https://re.jrc.ec.europa.eu/api/v5_3/PVcalc?lat=44.50000&lon=11.30000")
    assert any("PVGIS" in text for text in order[0][1])                  # declared BEFORE the contact
    assert not [e for e in events if e.type == "permission_request"]     # public source: no dialog
    order.clear()
    bad = asyncio.run(ElecPvgisTool().run({"mode": "pv", "latitude": 44.5, "longitude": 11.3}, context))
    assert not bad.ok and order == []                                    # invalid request: nothing sent


def test_pvgis_tmy_saved_as_a_new_file(services, monkeypatch):
    import engine.domains.science.astronomy as astronomy
    from engine.domains.engineering.electrical.tools import ElecPvgisTool

    lines = ["Latitude (decimal degrees): 44.500", "Longitude (decimal degrees): 11.300",
             "time(UTC),T2m,RH,G(h),Gb(n),Gd(h),IR(h),WS10m,WD10m,SP"]
    lines += [f"20070101:{h:02d}00,5,80,{100 if 8 <= h <= 15 else 0},{200 if 8 <= h <= 15 else 0},"
              f"{40 if 8 <= h <= 15 else 0},250,2,180,100000" for h in range(24)]

    async def fetch(url, max_bytes=None, user_agent=""):
        return "\n".join(lines)

    monkeypatch.setattr(astronomy, "fetch_text", fetch)
    context, _events = _context(services)
    first = asyncio.run(ElecPvgisTool().run({"mode": "tmy", "latitude": 44.5, "longitude": 11.3}, context))
    second = asyncio.run(ElecPvgisTool().run({"mode": "tmy", "latitude": 44.5, "longitude": 11.3}, context))
    assert first.ok and second.ok and first.files[0] != second.files[0]
    assert first.files[0].suffix == ".csv" and '"hours": 24' in first.output


def test_pvgis_unreachable_is_reported(services, monkeypatch):
    import engine.domains.science.astronomy as astronomy
    from engine.domains.engineering.electrical.tools import ElecPvgisTool

    async def fetch(url, max_bytes=None, user_agent=""):
        raise astronomy.AstronomyError("timeout")

    monkeypatch.setattr(astronomy, "fetch_text", fetch)
    context, _events = _context(services)
    result = asyncio.run(ElecPvgisTool().run({"mode": "pv", "latitude": 44.5, "longitude": 11.3,
                                              "peak_power_kw": 3}, context))
    assert not result.ok and "PVGIS not reached" in result.output


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_every_dependency_has_an_install_hint_per_os():
    from engine.domains.framework import dependencies

    agent = _agent()
    for dep in agent.dependencies:
        assert dep.licence
        for os_name in dep.oses or ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            assert "is not installed: ask the user" in text and "Do not install it yourself" in text
            assert dependencies.install_command(dep, os_name) or dep.url
    by_key = {dep.key: dep for dep in agent.dependencies}
    assert "pip install pandapower" in dependencies.missing_message(by_key["pandapower"], "linux")
    assert "brew install ngspice" in dependencies.missing_message(by_key["ngspice"], "macos")
    assert "sudo apt install qelectrotech" in dependencies.missing_message(by_key["qelectrotech"], "linux")
    assert "Docker" in dependencies.missing_message(by_key["openmodelica"], "macos")


def test_prompt_reports_what_is_not_installed(services):
    from engine.domains.framework import dependencies, registry

    dependencies.clear_cache()
    original = (dependencies._program, dependencies._agent_env_program, dependencies._agent_modules)
    dependencies._program = lambda target: ""
    dependencies._agent_env_program = lambda python, target: ""
    dependencies._agent_modules = lambda python, names: frozenset()
    try:
        prompt = registry.role_prompt(_agent(), services.settings)
    finally:
        dependencies._program, dependencies._agent_env_program, dependencies._agent_modules = original
        dependencies.clear_cache()
    assert "pandapower" in prompt and "NOT installed" in prompt and "pvlib" in prompt


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #

def test_energy_band_main_tool_keyword_only_and_owner_only(services):
    from engine.domains.framework import registry
    from engine.tools.framework.access_guard import check_restricted_call

    registry.install(services)
    tool = services.tools.get("energy_band")
    assert tool is not None and tool.keyword_only and tool.owner_only
    assert services.tools.get("elec_compute") is None                     # agent-only tools stay out
    selector = services.tool_selector
    for text in ("in che fascia oraria siamo adesso?", "la fascia f1 quando finisce?", "prezzi f1/f2/f3",
                 "what are the tariff bands in italy?"):
        assert "energy_band" in selector._optional_keyword_tools(text.lower()), text
    for text in ("what is the weather?", "una fascia elastica per la palestra", "the f1 grand prix",
                 "fascia di età 30-40"):
        assert "energy_band" not in selector._optional_keyword_tools(text.lower()), text
    assert services.permissions.policy_for("energy_band") == "auto"
    context, _events = _context(services)
    result = asyncio.run(tool.run({"when": "2026-12-25T12:00"}, context))
    assert result.ok and '"band": "F3"' in result.output and "Christmas" in result.output
    restricted, _ = _context(services, restricted=True)
    refusal = asyncio.run(check_restricted_call(tool, {}, restricted))
    assert refusal and "reserved to the owner" in refusal


def test_settings_section_defaults():
    from pathlib import Path

    from engine.core.settings import ElectricalSettings, Settings, _build_settings, load_raw_config

    options = ElectricalSettings()
    assert options.pvgis_url.startswith("https://re.jrc.ec.europa.eu/api/") and options.timezone == ""
    assert "electrical" in Settings.__dataclass_fields__
    yaml_path = Path(__file__).resolve().parents[5] / "config" / "settings.yaml"
    assert "\nelectrical:" in yaml_path.read_text(encoding="utf-8")
    built = _build_settings(load_raw_config(yaml_path))
    assert built.electrical == options                     # the yaml documents exactly the defaults
