"""
The "aeronautics" domain agent (engine/domains/engineering/aeronautics/agent.py), everything mocked (no model, no network,
no program that is not installed):

  - declaration valid and built in; offering on Italian / English triggers (also "NACA 2412", case-sensitive),
    file formats (attached and written), "@aeronautics"; near misses never offer it; turned off by
    agent.domain_agents_disabled; owner only;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, an aeronautics turn offers it
    with the same enum and turn note in every request, the next unrelated turn identical again; network users never;
  - a delegated run: its tools (agent tools + the shared map / CAD tools, delegation out), the playbook with the
    golden rule and the refusal, a take-off roll computed by aero_compute reaching the model with its check;
  - units refused, flags, unknown operations;
  - dependencies: install hints for every OS, aero_run says what to install when the program is missing, and runs a
    (fake) XFOIL in a new folder parsing its polar;
  - the main-loop aero_metar: keyword-only, owner-only, decodes text offline, declares the public source BEFORE
    fetching, refused to a network user;
  - files read (logs, IGC + airspace, missions, polars) and written as new files only (never overwriting).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.engineering.aeronautics.test_aeronautics_engine import IGC, OPENAIR, dataflash_bytes, ulog_bytes, xfoil_polar_text
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


def _agent():
    from engine.domains.framework import registry

    return registry.get("aeronautics")


def _only_aeronautics(services):
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"aeronautics"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def _context(services, restricted=False, events=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        if events is not None:
            events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL)
    return ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                       restricted=restricted, interactive=False)


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def _candidates(settings=None):
    from engine.domains.framework import registry

    settings = settings or SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    return [c for c in registry.candidates(settings, restricted=False) if c.name == "aeronautics"]


def _no_similarity():
    vectors = {}

    async def embed(model, texts):
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    return SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                           ollama=SimpleNamespace(embed=embed))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.engineering.aeronautics.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    assert {f.name for f in agent.agent_tools} == {"aero_compute", "aero_file", "aero_write", "aero_plot", "aero_run",
                                                   "geo_web_map"}
    tools = {factory.name: factory() for factory in agent.agent_tools + agent.main_tools}
    assert all(tools[name].read_only for name in agent.auto_tools)
    assert not any(tools[name].read_only for name in ("aero_write", "aero_plot", "aero_run"))
    assert {"create_3d_model", "run_python", "inspect_file", "aero_metar"} <= set(agent.tools)
    assert [s.key for s in agent.online] == ["aviation_weather"] and not agent.online[0].consent
    assert any(".ulg" in f for f in agent.file_formats) and any("IGC" in f for f in agent.file_formats)


@pytest.mark.parametrize("message", [
    "calcola la corsa di decollo del mio velivolo", "qual è la quota densità a 30 gradi?",
    "progetta un quadricottero con autonomia di 25 minuti", "polare aerodinamica del profilo alare NACA 2412",
    "analizza il log di volo del PX4", "stabilità longitudinale e fugoide del mio aeromodello",
    "che patentino drone serve in categoria open?", "decodifica questo METAR di Fiumicino",
    "compute the drag polar and the induced drag of this wing", "size the horizontal tail with the static margin",
    "what is the rate of climb and the service ceiling?", "turbofan cycle with bypass ratio 6",
    "analyse my ArduPilot log", "helicopter hover power with this main rotor", "run XFOIL on this airfoil",
    "check this glider flight against the airspace",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["aeronautics"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "book me a plane ticket to Rome", "ci vediamo stasera alle otto", "the market stall sells fruit",
    "un viaggio in aereo per Parigi", "the neutral point of the electrical system", "my sugar glider is sleeping",
    "convert 2 atmospheres to pascal", "il drone del vicino fa rumore", "what is the aspect ratio of this photo?",
    "naca 2412 is my locker code", "fammi un riassunto del capitolo",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    assert asyncio.run(decide(_no_similarity(), _candidates(), message, files=[])).names == [], message


def test_file_formats_mention_switch_and_owner_only():
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    for message, files in (("look at it", ["log_12_2026-10-10.ulg"]), ("open 00000034.BIN please", []),
                           ("read the flight in 2026-08-10.igc", []), ("check it", ["survey.plan"]),
                           ("load naca4412.dat", []), ("look at wing.avl", []), ("open model.vsp3", [])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["aeronautics"] and decision.offered[0].reason == "file", message
    for message, files in (("open firmware.bin", []), ("read data.dat", [])):
        assert asyncio.run(decide(_no_similarity(), _candidates(), message, files=files)).names == [], message
    decision = asyncio.run(decide(fake_services(), _candidates(), "@aeronautics help me", files=[]))
    assert decision.offered[0].reason == "mention"
    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=["aeronautics"]))
    assert _candidates(settings) == []
    settings.agent.domain_agents_disabled = []
    assert "aeronautics" not in [c.name for c in registry.candidates(settings, restricted=True)]


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_aeronautics_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_aeronautics(services)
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
    assert "aeronautics" not in _enum(plain)

    for message in ("calcola la corsa di decollo del velivolo", "size the horizontal tail and the static margin",
                    "@aeronautics check my quadcopter"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("aeronautics" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- aeronautics: domain agent (Aeronautics): aeronautical engineering expert" in everything
        assert "- aeronautics: domain agent (Aeronautics)" in json.dumps(requests[-1]["messages"], ensure_ascii=False)

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_aeronautics(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "calcola la corsa di decollo del velivolo", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "- aeronautics: domain agent" not in json.dumps(request["messages"])
    assert '"aeronautics"' not in request["schemas"]
    report, _ = asyncio.run(run_specialist("aeronautics", "x", _context(services, restricted=True)))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("aero_compute", "auto")
    start = len(seen)
    fake.scripts = [call("aero_compute", operation="takeoff", args={"mass": "1100 kg", "area": "16 m2",
                                                                    "CL_max": 1.6, "thrust": "3000 N"}),
                    {"message": {"content": "Ground roll about 185 m."}, "done": True}]
    report, _ = asyncio.run(run_specialist("aeronautics", "take-off roll of my aircraft", _context(services)))
    assert report == "Ground roll about 185 m."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"aero_compute", "aero_file", "aero_write", "aero_plot", "aero_run", "geo_web_map", "run_python",
            "read_file"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools", "arena", "team_task"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Aeronautics" agent' in system and "## Method (Aeronautics)" in system
    assert "never from memory" in system and "FIRMLY REFUSE to weaponise drones" in system
    assert "## Tools on this computer" in system and "NOAA Aviation Weather Center" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert '\\"ground_roll_m\\": 184.' in result and '\\"agrees\\": true' in result
    assert "mass = 1100 kg" in result and "NOT for real flight decisions" in result


def test_compute_tool_refuses_units_flags_and_unknown_operations(services):
    from engine.domains.engineering.aeronautics.tools import AeroComputeTool

    context = _context(services)
    wrong = _run(AeroComputeTool(), {"operation": "isa", "args": {"altitude": "10 kg"}}, context)
    assert not wrong.ok and "expected a length" in wrong.output
    bad = _run(AeroComputeTool(), {"operation": "turn", "args": {"speed": "100 kt", "angle": 30}}, context)
    assert not bad.ok and "accepted: speed" in bad.output
    unknown = _run(AeroComputeTool(), {"operation": "teleport"}, context)
    assert not unknown.ok and "unknown operation" in unknown.output
    unstable = _run(AeroComputeTool(), {"operation": "static_margin", "args": {
        "wing_area": "16 m2", "mac": "1.5 m", "aspect_ratio": 7.5, "x_cg": "2.8 m", "x_ac_wing": "2.2 m",
        "tail_area": "1 m2", "x_ac_tail": "6.7 m", "x_mac_le": "1.85 m"}}, context)
    assert unstable.ok and "ATTENTION" in unstable.output and "UNSTABLE" in unstable.output
    assert "aircraft's official manuals" in unstable.output


# --------------------------------------------------------------------------- #
# Dependencies and programs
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
    assert "sudo apt install xfoil" in dependencies.missing_message(by_key["xfoil"], "linux")
    assert "web.mit.edu/drela" in dependencies.missing_message(by_key["xfoil"], "windows")
    assert "conda install -c conda-forge xfoil" in dependencies.missing_message(by_key["xfoil"], "macos")
    assert "pip install pyulog" in dependencies.missing_message(by_key["pyulog"], "linux")


def test_prompt_reports_what_is_not_installed(services, monkeypatch):
    from engine.domains.framework import dependencies, registry

    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")
    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset())
    try:
        prompt = registry.role_prompt(_agent(), services.settings)
    finally:
        dependencies.clear_cache()
    assert "XFOIL" in prompt and "AeroSandbox" in prompt and "NOT installed" in prompt


def test_aero_run_missing_program_says_how_to_install(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.engineering.aeronautics.tools import AeroRunTool

    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    try:
        result = _run(AeroRunTool(), {"program": "xfoil", "args": {"naca": "2412"}}, _context(services))
    finally:
        dependencies.clear_cache()
    assert not result.ok and "XFOIL is not installed" in result.output and "Do not install it yourself" in result.output
    assert "panel / thin_airfoil" in result.output


def test_aero_run_fake_xfoil_in_a_new_folder(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.engineering.aeronautics import tools as aeronautics_tools

    calls = []

    def fake_run(command, prefix, stdin, cwd, timeout_s):
        calls.append((command, stdin, cwd))
        (cwd / "polar.txt").write_text(xfoil_polar_text(), encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: "/opt/xfoil/bin/xfoil" if "xfoil" in target else "")
    monkeypatch.setattr(aeronautics_tools.run, "_run", fake_run)
    monkeypatch.setattr(aeronautics_tools.run, "_prefix", lambda *args: None)
    context = _context(services)
    try:
        first = _run(aeronautics_tools.AeroRunTool(), {"program": "xfoil", "args": {
            "airfoil": {"name": "my foil", "coords": aeronautics_tools_coords()}, "reynolds": 5e5}}, context)
        second = _run(aeronautics_tools.AeroRunTool(), {"program": "xfoil", "args": {"naca": "2412"}}, context)
    finally:
        dependencies.clear_cache()
    assert first.ok and second.ok, first.output
    assert '"lift_slope_per_deg": 0.11' in first.output and "program: /opt/xfoil/bin/xfoil" in first.output
    command, stdin, folder = calls[0]
    assert command == ["/opt/xfoil/bin/xfoil"] and "LOAD airfoil.dat" in stdin and "VISC 500000" in stdin
    assert (folder / "airfoil.dat").read_text().startswith("my foil")
    assert calls[1][2] != folder and "NACA 2412" in calls[1][1]                      # a new folder each run


def aeronautics_tools_coords():
    from engine.domains.engineering.aeronautics.airfoils import naca_coordinates

    return naca_coordinates("0012", 31).tolist()


# --------------------------------------------------------------------------- #
# Main loop: aero_metar
# --------------------------------------------------------------------------- #

def test_metar_main_tool_keyword_only_owner_only_and_offline_decoding(services):
    from engine.domains.framework import registry
    from engine.tools.framework.access_guard import check_restricted_call

    registry.install(services)
    tool = services.tools.get("aero_metar")
    assert tool is not None and tool.keyword_only and tool.owner_only
    assert services.tools.get("aero_compute") is None                 # agent-only tools stay out
    selector = services.tool_selector
    for text in ("decode the METAR of LIRF", "dammi il TAF di Linate", "speci at LIML"):
        assert "aero_metar" in selector._optional_keyword_tools(text.lower()), text
    for text in ("what is the weather?", "metaphor and metadata", "a tafel slope"):
        assert "aero_metar" not in selector._optional_keyword_tools(text.lower()), text
    assert services.permissions.policy_for("aero_metar") == "auto"
    events = []
    result = _run(tool, {"text": "LIML 101250Z 36005KT CAVOK 22/10 Q1018"}, _context(services, events=events))
    assert result.ok and '"cavok": true' in result.output and '"flight_category_faa": "VFR"' in result.output
    assert not [e for e in events if e.type == "status" and "Online" in json.dumps(e.data)]   # offline: no contact
    refusal = asyncio.run(check_restricted_call(tool, {"stations": ["LIRF"]}, _context(services, restricted=True)))
    assert refusal and "reserved to the owner" in refusal


def test_metar_fetch_declared_before_contact(services, monkeypatch):
    import engine.domains.science.astronomy as astronomy
    from engine.domains.engineering.aeronautics.tools import AeroMetarTool

    events, calls = [], []

    async def fetch(url, max_bytes=None, user_agent=""):
        calls.append((url, [e.data.get("text", "") for e in events if e.type == "status"]))
        return "LIRF 101250Z 24012KT 9999 FEW025 18/12 Q1012\nLIML 101250Z 36005KT CAVOK 22/10 Q1018\n"

    monkeypatch.setattr(astronomy, "fetch_text", fetch)
    result = _run(AeroMetarTool(), {"stations": ["lirf", "LIML"]}, _context(services, events=events))
    assert result.ok and '"station": "LIRF"' in result.output and '"station": "LIML"' in result.output
    assert "aviationweather.gov/api/data/metar?ids=LIRF,LIML&format=raw&hours=2" in calls[0][0]
    assert any("NOAA Aviation Weather Center" in text for text in calls[0][1])        # declared BEFORE
    assert not [e for e in events if e.type == "permission_request"]                    # public: no dialog
    bad = _run(AeroMetarTool(), {"stations": ["L1; rm -rf"]}, _context(services))
    assert not bad.ok and len(calls) == 1


# --------------------------------------------------------------------------- #
# Files read and written
# --------------------------------------------------------------------------- #

def test_file_tool_reads_logs_tracks_missions_and_polars(services, tmp_path):
    from engine.domains.engineering.aeronautics.tools import AeroFileTool

    context = _context(services)
    (tmp_path / "flight.ulg").write_bytes(ulog_bytes())
    (tmp_path / "00000012.BIN").write_bytes(dataflash_bytes())
    (tmp_path / "flight.igc").write_text(IGC)
    (tmp_path / "zones_openair.txt").write_text(OPENAIR)
    (tmp_path / "polar.txt").write_text(xfoil_polar_text())
    ulog = _run(AeroFileTool(), {"path": str(tmp_path / "flight.ulg")}, context)
    assert ulog.ok and "file kind: ulog" in ulog.output and "Battery failsafe activated" in ulog.output
    topic = _run(AeroFileTool(), {"path": str(tmp_path / "flight.ulg"),
                                  "args": {"topic": "battery_status", "fields": ["voltage_v"]}}, context)
    assert topic.ok and '"columns": ["timestamp", "voltage_v"]' in topic.output
    bin_log = _run(AeroFileTool(), {"path": str(tmp_path / "00000012.BIN")}, context)
    assert bin_log.ok and "max_vibration_m_s2" in bin_log.output
    igc = _run(AeroFileTool(), {"path": str(tmp_path / "flight.igc"),
                                "other_path": str(tmp_path / "zones_openair.txt")}, context)
    assert igc.ok and '"airspace": "CTR TEST"' in igc.output and "Mario Rossi" in igc.output
    polar = _run(AeroFileTool(), {"path": str(tmp_path / "polar.txt")}, context)
    assert polar.ok and "xfoil_polar" in polar.output and '"cl_max": 1.331' in polar.output
    missing = _run(AeroFileTool(), {"path": str(tmp_path / "nope.igc")}, context)
    assert not missing.ok and "file not found" in missing.output
    rows = ["Alpha;Cl;Cd"] + [f"{a};{0.1 * (a + 2):.4f};{0.01 + 0.01 * (0.1 * (a + 2)) ** 2:.6f}"
                              for a in range(-4, 9)]
    (tmp_path / "tunnel.csv").write_text("\n".join(rows) + "\n")
    tunnel = _run(AeroFileTool(), {"path": str(tmp_path / "tunnel.csv"), "args": {
        "columns": {"alpha": "alpha", "CL": "cl", "CD": "cd"}, "aspect_ratio": 6}}, context)
    assert tunnel.ok and '"lift_slope_per_deg": 0.1' in tunnel.output and "Helmbold" in tunnel.output
    tool = AeroFileTool()
    targets = tool.target_paths({"path": str(tmp_path / "flight.igc"), "other_path": str(tmp_path / "z.txt")},
                                context)
    assert len(targets) == 2                                      # both paths go through the permission rules


def test_write_and_plot_tools_create_new_files_only(services, tmp_path):
    from engine.domains.engineering.aeronautics.tools import AeroPlotTool, AeroWriteTool

    context = _context(services)
    outputs = context.workspace / "outputs"
    (tmp_path / "flight.igc").write_text(IGC)
    (tmp_path / "flight.ulg").write_bytes(ulog_bytes())
    first = _run(AeroWriteTool(), {"kind": "airfoil_dat", "args": {"naca": "2412", "filename": "wing"}}, context)
    second = _run(AeroWriteTool(), {"kind": "airfoil_dat", "args": {"naca": "2412", "filename": "wing"}}, context)
    assert first.ok and second.ok and (outputs / "wing.dat").is_file() and (outputs / "wing_2.dat").is_file()
    mission = _run(AeroWriteTool(), {"kind": "mission", "args": {"waypoints": [[45.0, 9.0], [45.001, 9.002]]}},
                   context)
    assert mission.ok and list(outputs.glob("mission*.plan"))
    kml = _run(AeroWriteTool(), {"kind": "kml", "path": str(tmp_path / "flight.igc")}, context)
    assert kml.ok and "<kml" in (outputs / "flight_track.kml").read_text()
    table = _run(AeroWriteTool(), {"kind": "csv", "path": str(tmp_path / "flight.ulg"),
                                   "args": {"topic": "battery_status"}}, context)
    assert table.ok and (outputs / "flight_battery_status.csv").read_text().startswith("timestamp,voltage_v")
    avl = _run(AeroWriteTool(), {"kind": "avl", "args": {"name": "Test", "sref": 16, "cref": 1.5, "bref": 11,
                                                         "surfaces": [{"name": "Wing", "sections": [
                                                             {"xle": 0, "yle": 0, "chord": 1.6, "naca": "2412"},
                                                             {"xle": 0.1, "yle": 5.5, "chord": 1.2}]}]}}, context)
    assert avl.ok and (outputs / "aircraft.avl").is_file()
    for kind, args, path in (("airfoil", {"naca": "4412"}, None), ("cp", {"naca": "0012", "alpha_deg": 4}, None),
                             ("vn", {"mass": "1100 kg", "area": "16 m2", "CL_max": 1.5, "cruise_speed": "120 kt"},
                              None),
                             ("constraint", {"CD0": 0.025, "aspect_ratio": 8, "stall_speed": "50 kt", "CL_max": 1.6,
                                             "cruise_speed": "120 kt"}, None),
                             ("log", {"topic": "battery_status", "fields": ["voltage_v"]}, tmp_path / "flight.ulg"),
                             ("track", {}, tmp_path / "flight.igc")):
        arguments = {"kind": kind, "args": args} | ({"path": str(path)} if path else {})
        result = _run(AeroPlotTool(), arguments, context)
        assert result.ok and result.files, (kind, result.output)
    before = sorted(p.name for p in outputs.iterdir())
    _run(AeroPlotTool(), {"kind": "airfoil", "args": {"naca": "4412"}}, context)
    after = sorted(p.name for p in outputs.iterdir())
    assert set(before) < set(after)                               # a new PNG, nothing replaced
