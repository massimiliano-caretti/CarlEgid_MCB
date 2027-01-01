"""
The "vehicles" domain agent (engine/domains/engineering/vehicles/agent.py, tools in engine/domains/engineering/vehicles/tools.py),
everything mocked (no model, no adapter, no serial port, no network, nothing installed):

  - declaration valid and built in; offering on Italian / English triggers, the log file names, "@vehicles";
    near-miss sentences (a car park, a document revision, a laptop battery...) never offer it; off by
    agent.domain_agents_disabled; owner only;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, vehicle turns offer it with the
    same enum and turn note in every request, the next unrelated turn identical again; network users never get it;
  - a delegated run: its tools (own tools + the Mechanics mech_compute; no delegation), the playbook's golden rule, a
    trouble code explained by the tool reaching the model;
  - the OBD scan through a scripted adapter; clearing the codes ALWAYS asks (even with full access), sends nothing to
    the car when denied, saves the codes before clearing when allowed, and is refused without user_asked, in
    unattended turns and with vehicles.clear_codes off;
  - dependencies: an install hint per OS, rfcomm on Linux only, the tool saying "pyserial is not installed";
  - the garage, log and calculation tools write only new files; the main-loop trouble-code tool is keyword-only and
    owner-only.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.domains.engineering.vehicles.test_vehicles_engine import ScriptedAdapter, _torque
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture(autouse=True)
def fresh_dependency_cache():
    from engine.domains.framework import dependencies

    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


@pytest.fixture
def adapter(monkeypatch):
    from engine.domains.engineering.vehicles import tools as vehicle_tools

    made = []

    def opener(port, baud, timeout):
        made.append(ScriptedAdapter())
        return made[-1]

    monkeypatch.setattr(vehicle_tools, "OPEN_TRANSPORT", opener)
    return made


def _agent():
    from engine.domains.framework import registry

    return registry.get("vehicles")


def _only_vehicles(services):
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"vehicles"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def _context(services, restricted=False, interactive=False, user_id=None):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          restricted=restricted, interactive=interactive, user_id=user_id)
    return context, events


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def _candidates(settings=None):
    from engine.domains.framework import registry

    settings = settings or SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    return [c for c in registry.candidates(settings, restricted=False) if c.name == "vehicles"]


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.engineering.vehicles.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only and agent.boundary
    names = {factory.name for factory in agent.agent_tools}
    assert names == {"vehicle_obd", "vehicle_log", "vehicle_garage", "vehicle_calc", "mech_compute"}
    assert "vehicle_dtc" in agent.tools and "schedule_task" in agent.tools
    assert all(factory().read_only for factory in agent.agent_tools if factory.name in agent.auto_tools)
    for unsafe in ("vehicle_obd", "vehicle_garage", "vehicle_log"):
        assert unsafe not in agent.auto_tools
    assert len(agent.tools) + len(agent.agent_tools) <= registry.MAX_AGENT_TOOLS
    text = agent.playbook
    assert "GOLDEN RULE" in text and "ERASES THE EVIDENCE" in text and "NEVER guess" in text
    assert "have it checked by a mechanic" in text


@pytest.mark.parametrize("message", [
    "la spia motore è accesa, cosa faccio?", "ho il codice P0171 sulla Punto", "lettore OBD bluetooth economico",
    "quando scade la revisione della moto?", "quanto pago di bollo auto?", "calcola i consumi della macchina",
    "misura delle gomme equivalenti alle 195/65 R15", "quando cambio la cinghia di distribuzione?",
    "my check engine light came on this morning", "read the trouble codes with my ELM327",
    "what do my fuel trims say?", "find the tyre size equivalents", "is this repair quote too expensive?",
    "how often should I change the brake fluid? brake fluid every 2 years?", "car won't start in the cold",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["vehicles"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "the car park is full", "la revisione del documento è finita", "ho comprato un francobollo e un bollo",
    "the battery of my laptop is dead", "la mia BMW Z3 fa rumore", "the mill wheel is old",
    "il codice fiscale di mia madre", "the error code of my python script", "my bike tyre is flat",
    "the engine of growth", "ho prenotato un viaggio in treno",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    vectors = {}

    async def embed(model, texts):                       # orthogonal vectors: no similarity offer
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=embed))
    assert asyncio.run(decide(services, _candidates(), message, files=[])).names == [], message


def test_file_names_mention_and_switches():
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    for message, files in (("what is this?", ["trackLog-2026-Oct-01_10-16-52.csv"]), ("read obd_live_2.csv", []),
                            ("check carscanner_export.csv", [])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["vehicles"] and decision.offered[0].reason == "file", message
    for plain in (["data.csv"], ["track.gpx"], ["receipt.pdf"]):
        assert asyncio.run(decide(fake_services(), _candidates(), "read it", files=plain)).names == []
    decision = asyncio.run(decide(fake_services(), _candidates(), "@vehicles help me", files=[]))
    assert decision.offered[0].reason == "mention"
    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=["vehicles"]))
    assert "vehicles" not in [c.name for c in registry.candidates(settings, restricted=False)]
    settings.agent.domain_agents_disabled = []
    assert "vehicles" not in [c.name for c in registry.candidates(settings, restricted=True)]      # owner only


def test_settings_defaults():
    from pathlib import Path

    from engine.core.settings import Settings, VehiclesSettings

    vehicles = VehiclesSettings()
    assert vehicles.clear_codes and vehicles.manufacturer_code_files == [] and vehicles.live_max_seconds == 300
    assert "vehicles" in Settings.__dataclass_fields__
    text = (Path(__file__).resolve().parents[5] / "config" / "settings.yaml").read_text(encoding="utf-8")
    assert "\nvehicles:" in text and "clear_codes: true" in text and "manufacturer_code_files: []" in text


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_vehicle_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_vehicles(services)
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
    assert "vehicles" not in _enum(plain)

    for message in ("la spia motore è accesa e ho il codice P0420", "read my car's trouble codes with the ELM327",
                    "@vehicles when is the revisione due?"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("vehicles" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        first = json.dumps(requests[0]["messages"], ensure_ascii=False)
        later = json.dumps(requests[-1]["messages"], ensure_ascii=False)
        assert "- vehicles: domain agent (Vehicles): cars and motorcycles" in first
        assert "- vehicles: domain agent (Vehicles)" in later

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_vehicles(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "la spia motore è accesa", user_id="lan-user", restricted=True,
          computer_access=False)
    request = first_request(seen, 0)
    assert "- vehicles: domain agent" not in json.dumps(request["messages"])
    assert '"vehicles"' not in request["schemas"]
    context, _events = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("vehicles", "x", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# Delegated runs
# --------------------------------------------------------------------------- #

def _delegate(services, context, events, task, decision="allow_once"):
    from engine.agents.specialists.specialist_runner import run_specialist

    async def scenario():
        job = asyncio.create_task(run_specialist("vehicles", task, context))
        while not job.done():
            await asyncio.sleep(0.01)
            for event in events:
                if event.type == "permission_request" and not event.data.get("_answered"):
                    event.data["_answered"] = True
                    services.permissions.resolve(event.data["request_id"], decision)
        return await job
    return asyncio.run(scenario())


def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry

    registry.install(services)
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    context, events = _context(services)
    start = len(seen)
    fake.scripts = [call("vehicle_dtc", codes=["P0420", "C0035"]), {"message": {"content": "Catalyst."}, "done": True}]
    report, _ = _delegate(services, context, events, "what is P0420?")
    assert report == "Catalyst."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"vehicle_dtc", "vehicle_obd", "vehicle_log", "vehicle_garage", "vehicle_calc", "mech_compute",
            "schedule_task"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools", "arena", "team_task"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Vehicles" agent' in system and "GOLDEN RULE" in system
    assert "## Tools on this computer" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "Catalyst System Efficiency Below Threshold (Bank 1)" in result and "SAFETY" in result


def test_mechanics_maths_reused(services):
    from engine.domains.engineering.mechanics.tools import MechComputeTool

    context, _ = _context(services)
    braking = _run(MechComputeTool(), {"operation": "braking", "args": {"speed": "100 km/h", "friction": 0.7}},
                   context)
    assert braking.ok and "total_m" in braking.output


def test_obd_scan_through_a_scripted_adapter(services, adapter):
    from engine.domains.engineering.vehicles.tools import VehicleObdTool

    context, _ = _context(services, interactive=True)
    result = _run(VehicleObdTool(), {"action": "scan", "port": "/dev/ttyUSB0"}, context)
    assert result.ok, result.output
    assert "P0420" in result.output and "Catalyst System Efficiency" in result.output
    assert "WF0XXXGAJD1234567" in result.output and "evaporative system" in result.output
    assert "04" not in adapter[0].sent and adapter[0].closed


def test_obd_live_writes_a_new_log_and_charts(services, adapter, monkeypatch):
    from engine.domains.engineering.vehicles.tools import VehicleObdTool
    from engine.domains.engineering.vehicles import elm327

    monkeypatch.setattr(elm327.Elm327, "sample", lambda self, names, seconds, interval, available=None: [
        {"t": i * 0.5, "rpm": 800.0 + i, "coolant_temp": 85} for i in range(6)])
    context, _ = _context(services, interactive=True)
    outputs = context.workspace / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    (outputs / "obd_live.csv").write_text("the user's file", encoding="utf-8")
    result = _run(VehicleObdTool(), {"action": "live", "port": "192.168.0.10:35000", "seconds": 3,
                                     "pids": ["rpm", "coolant_temp"]}, context)
    assert result.ok, result.output
    assert (outputs / "obd_live.csv").read_text(encoding="utf-8") == "the user's file"
    names = {f.name for f in result.files}
    assert "obd_live_2.csv" in names and "obd_live_2_speed_rpm.png" in names


def test_clear_always_asks_even_with_full_access_and_sends_nothing_when_denied(services, tmp_path, monkeypatch,
                                                                                 adapter):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    context, events = _context(services, interactive=True)
    services.permissions.set_full_access(context.conversation_id, True)
    services.permissions.set_policy("vehicle_obd", "auto")
    fake.scripts = [call("vehicle_obd", action="clear", port="/dev/ttyUSB0", user_asked=True),
                    {"message": {"content": "Not cleared."}, "done": True}]
    _delegate(services, context, events, "clear my engine codes", decision="deny")
    asked = [e for e in events if e.type == "permission_request"]
    assert len(asked) == 1 and asked[0].data["tool"] == "vehicle_obd"
    assert "CLEAR the trouble codes" in asked[0].data["summary"] and adapter == []

    context, events = _context(services, interactive=True)
    services.permissions.set_full_access(context.conversation_id, True)
    fake.scripts = [call("vehicle_obd", action="clear", port="/dev/ttyUSB0", user_asked=True),
                    {"message": {"content": "Cleared."}, "done": True}]
    _delegate(services, context, events, "clear my engine codes", decision="allow_once")
    assert len([e for e in events if e.type == "permission_request"]) == 1
    sent = adapter[0].sent
    assert sent[-1] == "04" and sent.index("03") < sent.index("04")             # codes read before the clear
    report = context.workspace / "outputs" / "obd_codes_before_clear.json"
    saved = json.loads(report.read_text(encoding="utf-8"))
    assert [row["code"] for row in saved["stored_codes"]] == ["P0420", "P0171"] and saved["freeze_frame"]["code"]


def test_clear_refusals(services, adapter):
    from engine.domains.engineering.vehicles.tools import VehicleObdTool

    tool = VehicleObdTool()
    arguments = {"action": "clear", "port": "/dev/ttyUSB0", "user_asked": True}
    unattended, _ = _context(services, interactive=False)
    assert tool.requires_confirmation(arguments, unattended) and tool.always_confirm(arguments, unattended)
    assert not tool.always_confirm({"action": "scan"}, unattended) and not tool.read_only
    refused = _run(tool, arguments, unattended)
    assert not refused.ok and "user present" in refused.output
    present, _ = _context(services, interactive=True)
    not_asked = _run(tool, {**arguments, "user_asked": False}, present)
    assert not not_asked.ok and "explicitly asks" in not_asked.output
    services.settings.vehicles.clear_codes = False
    off = _run(tool, arguments, present)
    assert not off.ok and "turned off" in off.output
    assert adapter == []                                                    # the car was never contacted


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_every_dependency_has_an_install_hint_per_os():
    from engine.domains.framework import dependencies

    for dep in _agent().dependencies:
        assert dep.licence
        for os_name in dep.oses or ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            assert "is not installed: ask the user" in text and "Do not install it yourself" in text
            assert dependencies.install_command(dep, os_name) or dep.url
    by_key = {dep.key: dep for dep in _agent().dependencies}
    assert "pip install pyserial" in dependencies.missing_message(by_key["pyserial"], "windows")
    assert dependencies.applies(by_key["rfcomm"], "linux") and not dependencies.applies(by_key["rfcomm"], "windows")
    assert not dependencies.applies(by_key["rfcomm"], "macos")


def test_tool_says_pyserial_is_missing(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.engineering.vehicles.tools import VehicleObdTool

    monkeypatch.setattr(dependencies, "_engine_module", lambda name: False)
    context, _ = _context(services, interactive=True)
    result = _run(VehicleObdTool(), {"action": "scan", "port": "COM5"}, context)
    assert not result.ok and "pyserial is not installed: ask the user" in result.output
    ble = _run(VehicleObdTool(), {"action": "scan", "port": "ble:AA:BB:CC:DD:EE:FF"}, context)
    assert not ble.ok and "bleak is not installed" in ble.output


# --------------------------------------------------------------------------- #
# Garage, logs, calculations
# --------------------------------------------------------------------------- #

def test_garage_tool_flow(services):
    from engine.domains.engineering.vehicles.tools import VehicleGarageTool

    tool = VehicleGarageTool()
    context, _ = _context(services, interactive=True)
    added = _run(tool, {"action": "add_vehicle", "info": {"name": "Panda", "fuel": "petrol",
                                                          "first_registration": "2022-03-15", "km": 40000}}, context)
    assert added.ok and "GENERIC maintenance plan" in added.output
    for km, litres in ((40000, 30), (40500, 31), (41000, 29)):
        assert _run(tool, {"action": "add_fuel", "vehicle": "Panda", "km": km, "amount": litres}, context).ok
    consumption = _run(tool, {"action": "consumption", "vehicle": "Panda", "chart": True}, context)
    assert consumption.ok and '"average": 6.0' in consumption.output and consumption.files
    assert _run(tool, {"action": "set", "vehicle": "Panda", "info": {"deadlines": {"bollo_expiry": "2026-09-30"}}},
                context).ok
    deadlines = _run(tool, {"action": "deadlines", "vehicle": "Panda", "ics": True}, context)
    assert deadlines.ok and deadlines.files[0].suffix == ".ics" and "bollo" in deadlines.output
    due = _run(tool, {"action": "due", "vehicle": "Panda"}, context)
    assert due.ok and "timing belt" in due.output and "GENERIC" in due.output
    assert not _run(tool, {"action": "set", "vehicle": "Panda", "info": {"owner": "x"}}, context).ok


def test_log_tool_reads_a_torque_log(services, tmp_path):
    from engine.domains.engineering.vehicles.tools import VehicleLogTool

    tool = VehicleLogTool()
    assert tool.reads_external_files and tool.path_scope
    log = tmp_path / "trackLog-2026-Oct-01.csv"
    log.write_text(_torque(), encoding="utf-8")
    context, _ = _context(services, interactive=True)
    result = _run(tool, {"path": str(log), "chart": True}, context)
    assert result.ok and "total fuel trim bank 1" in result.output and result.files
    assert log.read_text(encoding="utf-8") == _torque()


def test_calc_tool(services):
    from engine.domains.engineering.vehicles.tools import VehicleCalcTool

    context, _ = _context(services)
    tyre = _run(VehicleCalcTool(), {"operation": "tyre", "args": {"size": "205/55 R16 91V"}}, context)
    assert tyre.ok and '"load_kg": 615' in tyre.output
    trip = _run(VehicleCalcTool(), {"operation": "trip_cost", "args": {"distance_km": 100,
                                                                       "consumption_per_100": 5, "price": 2}}, context)
    assert trip.ok and '"total": 10.0' in trip.output
    bad = _run(VehicleCalcTool(), {"operation": "trip_cost", "args": {"distance": 1}}, context)
    assert not bad.ok


def test_main_loop_tool_keyword_only_and_owner_only(services):
    from engine.domains.framework import registry
    from engine.tools.framework.access_guard import check_restricted_call

    registry.install(services)
    tool = services.tools.get("vehicle_dtc")
    assert tool is not None and tool.keyword_only and tool.owner_only and tool.read_only
    assert services.tools.get("vehicle_obd") is None                     # agent-only tools stay out
    selector = services.tool_selector
    for text in ("cosa significa p0420?", "ho il codice errore obd P0300", "what are these trouble codes?",
                 "dtc u0100 on my car"):
        assert "vehicle_dtc" in selector._optional_keyword_tools(text), text
    for text in ("che tempo fa?", "the code of conduct", "error 404 on the site"):
        assert "vehicle_dtc" not in selector._optional_keyword_tools(text), text
    assert services.permissions.policy_for("vehicle_dtc") == "auto"
    context, _events = _context(services, restricted=True)
    refusal = asyncio.run(check_restricted_call(tool, {"codes": ["P0420"]}, context))
    assert refusal and "reserved to the owner" in refusal
