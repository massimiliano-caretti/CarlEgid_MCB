"""
The "naval" domain agent (engine/domains/engineering/naval/agent.py), everything mocked (no model, no network, no program
that is not installed):

  - declaration valid and built in (sorted BUILTIN_MODULES), owner only, offline; offering on Italian / English
    triggers, file formats (attached and written), "@naval"; near misses never offer it; turned off by
    agent.domain_agents_disabled;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, a naval turn offers it with
    the same enum and turn note in every request, the next unrelated turn identical again; network users never;
  - a delegated run: its tools (naval tools + the Mechanics calculator reused, delegation out), the playbook with the
    golden rule and the safety sentence, a hydrostatics result computed by naval_compute reaching the model;
  - naval_compute on an offsets CSV given as path, units refused, unknown operations, failing IMO criteria flagged;
  - dependencies: install hints for every OS, DELFTship only on Windows, the "not installed" report; the NMEA 2000
    log refused with the canboat install hint when canboat is missing;
  - main-loop naval_hull_speed keyword-only and owner-only;
  - charts, lines plan DXF + offsets CSV, developed and nested plates (DXF + SVG) written as new files only;
    sea trial from an NMEA log.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.domains.engineering.naval.test_naval_engine import nmea_log
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


def _agent():
    from engine.domains.framework import registry

    return registry.get("naval")


def _only_naval(services):
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"naval"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def _context(services, restricted=False):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          restricted=restricted, interactive=False)
    return context, events


def _candidates(settings=None):
    from engine.domains.framework import registry

    settings = settings or SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    return [c for c in registry.candidates(settings, restricted=False) if c.name == "naval"]


def _no_similarity():
    vectors = {}

    async def embed(model, texts):
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    return SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                           ollama=SimpleNamespace(embed=embed))


WIGLEY = {"type": "wigley", "length": "20 m", "beam": "4 m", "draft": "1.25 m", "depth": "2.5 m"}


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.engineering.naval.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    assert {f.name for f in agent.agent_tools} == {"naval_compute", "naval_plot", "naval_files", "naval_trial",
                                                   "mech_compute"}
    tools = {factory.name: factory() for factory in agent.agent_tools + agent.main_tools}
    assert all(tools[name].read_only for name in agent.auto_tools)
    assert not tools["naval_plot"].read_only and not tools["naval_files"].read_only
    assert {"create_dxf", "inspect_file", "run_python", "create_document"} <= set(agent.tools)
    assert agent.online == ()                                   # offline at run time


@pytest.mark.parametrize("message", [
    "calcola l'altezza metacentrica della mia barca", "traccia la curva GZ con i criteri IMO",
    "voglio progettare una barca a vela di 9 metri", "piano di costruzione e tabella degli offset dello scafo",
    "che pescaggio avrà con 300 kg in più?", "dimensionamento dello scafo in vetroresina con ISO 12215",
    "osmosi della carena: cosa fare?", "costruire un kayak in compensato stitch and glue",
    "resistenza dello scafo planante a 25 nodi", "calumo e catenaria dell'ancora con 30 m di catena",
    "estimate the engine power with Holtrop for this ship", "Savitsky planing hull resistance at 30 knots",
    "check the intact stability and the GZ curve", "lines plan of a 6 m dinghy", "sail plan and centre of effort",
    "scantlings of the bottom plating", "a 40 ft catamaran design", "analyse my sea trial NMEA 0183 log",
    "LWL 8.2 m, what's the hull speed?", "Recreational Craft Directive category B requirements",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["naval"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "orari dell'aliscafo per Capri", "una gita in catamarano domenica", "la pompa sommergibile del pozzo",
    "a rack of spare ribs for dinner", "the ship of Theseus paradox", "vado in barca con gli amici",
    "my essay draft is too long", "the displacement of a spring in physics", "the stability of the economy",
    "fammi un riassunto del capitolo", "boat shoes on sale",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    assert asyncio.run(decide(_no_similarity(), _candidates(), message, files=[])).names == [], message


def test_file_formats_mention_switch_and_owner_only():
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    for message, files in (("look at it", ["barca.fbm"]), ("read hull_offsets.csv please", []),
                           ("analyse it", ["trial_2026.nmea"]), ("check these", ["my_hydrostatics.csv"])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["naval"] and decision.offered[0].reason == "file", message
    assert asyncio.run(decide(fake_services(), _candidates(), "open sales.csv", files=[])).names == []
    decision = asyncio.run(decide(fake_services(), _candidates(), "@naval help me", files=[]))
    assert decision.offered[0].reason == "mention"
    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=["naval"]))
    assert _candidates(settings) == []
    settings.agent.domain_agents_disabled = []
    assert "naval" not in [c.name for c in registry.candidates(settings, restricted=True)]


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_naval_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_naval(services)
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
    assert "naval" not in _enum(plain)

    for message in ("calcola l'altezza metacentrica della barca", "check the GZ curve of my yacht",
                    "@naval look at my hull"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("naval" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- naval: domain agent (Naval Architecture): naval architect and boat builder" in everything
        assert "- naval: domain agent (Naval Architecture)" in json.dumps(requests[-1]["messages"],
                                                                         ensure_ascii=False)

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_naval(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "calcola l'altezza metacentrica della barca", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "- naval: domain agent" not in json.dumps(request["messages"]) and '"naval"' not in request["schemas"]
    context, _events = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("naval", "x", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("naval_compute", "auto")
    context, _events = _context(services)
    start = len(seen)
    fake.scripts = [call("naval_compute", operation="hydrostatics", args={
        "hull": {"type": "box", "length": "20 m", "beam": "6 m", "depth": "3 m"}, "draft": "1.5 m"}),
        {"message": {"content": "Displacement 184.5 t."}, "done": True}]
    report, _ = asyncio.run(run_specialist("naval", "box barge 20 x 6 m at 1.5 m draft", context))
    assert report == "Displacement 184.5 t."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"naval_compute", "naval_plot", "naval_files", "naval_trial", "mech_compute", "create_dxf",
            "run_python", "read_file"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools", "arena", "team_task"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Naval Architecture" agent' in system and "## Method (Naval Architecture)" in system
    assert "never" in system and "from memory" in system and "notified body" in system
    assert "## Tools on this computer" in system and "OFFSETS CSV" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert '\\"displacement_t\\": 184.5' in result and '\\"BMt_m\\": 2' in result
    assert "draft = 1.5 m" in result and "notified body" in result


def test_compute_reads_offsets_file_refuses_units_flags_failures(services):
    from engine.domains.engineering.naval import hull as hulls
    from engine.domains.engineering.naval.tools import NavalComputeTool

    context, _events = _context(services)
    folder = context.code_root
    folder.mkdir(parents=True, exist_ok=True)
    box = hulls.build({"type": "box", "length": 20, "beam": 6, "depth": 3})
    (folder / "box_offsets.csv").write_text(hulls.write_offsets_csv(box), encoding="utf-8")
    tool = NavalComputeTool()
    assert tool.read_only and tool.path_scope == "file_read"
    read = asyncio.run(tool.run({"operation": "hydrostatics", "path": "box_offsets.csv", "args": {"draft": 1.5}},
                                context))
    assert read.ok and '"volume_m3": 180' in read.output and "bare number" in read.output
    assert tool.target_paths({"path": "box_offsets.csv"}, context)[0].name == "box_offsets.csv"
    wrong = asyncio.run(tool.run({"operation": "hydrostatics", "args": {"hull": WIGLEY, "draft": "2 kg"}}, context))
    assert not wrong.ok and "expected a length" in wrong.output
    unknown = asyncio.run(tool.run({"operation": "teleport"}, context))
    assert not unknown.ok and "unknown operation" in unknown.output
    tender = asyncio.run(tool.run({"operation": "gz", "args": {
        "hull": {"type": "box", "length": 20, "beam": 6, "depth": 3}, "displacement": "184.5 t", "lcg": "10 m",
        "kg": "2.7 m", "max_angle": 60, "step": 5}}, context))
    assert tender.ok and "ATTENTION" in tender.output and "criteria NOT met" in tender.output
    path_misuse = asyncio.run(tool.run({"operation": "holtrop", "path": "box_offsets.csv"}, context))
    assert not path_misuse.ok and "only by the hull operations" in path_misuse.output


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
    assert dependencies.applies(by_key["delftship"], "windows")
    assert not dependencies.applies(by_key["delftship"], "linux") and not dependencies.applies(by_key["delftship"],
                                                                                              "macos")
    assert dependencies.applies(by_key["freecad"], "linux") and dependencies.applies(by_key["openfoam"], "macos")
    assert "winget install GNU.Octave" in dependencies.missing_message(by_key["octave"], "windows")
    assert "brew install octave" in dependencies.missing_message(by_key["octave"], "macos")
    assert "sudo apt install octave" in dependencies.missing_message(by_key["octave"], "linux")
    assert "conda install -c conda-forge capytaine" in dependencies.missing_message(by_key["capytaine"], "linux")
    assert "WSL" in dependencies.missing_message(by_key["openfoam"], "windows")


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
    assert "Capytaine" in prompt and "NOT installed" in prompt


def test_nmea2000_log_needs_canboat(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.engineering.naval.tools import NavalTrialTool

    context, _events = _context(services)
    context.code_root.mkdir(parents=True, exist_ok=True)
    (context.code_root / "bus.n2k").write_bytes(b"\x00\x01\x02")
    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    try:
        result = asyncio.run(NavalTrialTool().run({"path": "bus.n2k"}, context))
    finally:
        dependencies.clear_cache()
    assert not result.ok and "canboat" in result.output and "is not installed" in result.output


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #

def test_hull_speed_main_tool_keyword_only_and_owner_only(services):
    from engine.domains.framework import registry
    from engine.tools.framework.access_guard import check_restricted_call

    registry.install(services)
    tool = services.tools.get("naval_hull_speed")
    assert tool is not None and tool.keyword_only and tool.owner_only
    assert services.tools.get("naval_compute") is None                     # agent-only tools stay out
    selector = services.tool_selector
    for text in ("what's the hull speed of a 28 ft boat?", "velocità di carena con 8 m al galleggiamento",
                 "numero di Froude a 7 nodi"):
        assert "naval_hull_speed" in selector._optional_keyword_tools(text.lower()), text
    for text in ("what is the weather?", "speed up my laptop", "la carena della moto", "hull of a spaceship"):
        assert "naval_hull_speed" not in selector._optional_keyword_tools(text.lower()), text
    assert services.permissions.policy_for("naval_hull_speed") == "auto"
    context, _events = _context(services)
    result = asyncio.run(tool.run({"lwl": "30 ft", "speed": "6 kn"}, context))
    assert result.ok and '"hull_speed_kn": 7.33' in result.output
    restricted, _ = _context(services, restricted=True)
    refusal = asyncio.run(check_restricted_call(tool, {"lwl": "30 ft"}, restricted))
    assert refusal and "reserved to the owner" in refusal


# --------------------------------------------------------------------------- #
# Files written: charts, lines plan, plates; sea trial
# --------------------------------------------------------------------------- #

def test_charts_written_as_new_files(services):
    from engine.domains.engineering.naval.tools import NavalPlotTool

    context, _events = _context(services)
    gz = {"hull": {"type": "box", "length": 20, "beam": 6, "depth": 3}, "displacement": "184.5 t", "lcg": 10,
          "kg": 2.0, "max_angle": 60, "step": 10, "downflooding_angle": 45}
    first = asyncio.run(NavalPlotTool().run({"operation": "gz", "args": gz, "filename": "stab"}, context))
    second = asyncio.run(NavalPlotTool().run({"operation": "gz", "args": gz, "filename": "stab"}, context))
    assert first.ok and second.ok
    names = sorted(p.name for p in (context.workspace / "outputs").glob("*.png"))
    assert names == ["stab.png", "stab_2.png"]
    for operation, args in (("curves", {"hull": WIGLEY, "count": 5}), ("bonjean", {"hull": WIGLEY}),
                            ("lines", {"hull": WIGLEY}), ("spectrum", {"hs": "2 m", "tp": "8 s"}),
                            ("resistance", {"method": "savitsky", "displacement": "3 t", "beam": "2.2 m",
                                            "lcg": "2.6 m", "deadrise": 16, "speed": ["25 kn", "30 kn", "35 kn"]})):
        result = asyncio.run(NavalPlotTool().run({"operation": operation, "args": args}, context))
        assert result.ok and result.files, (operation, result.output)


def test_lines_plan_dxf_and_offsets_csv(services):
    from engine.domains.engineering.naval.tools import NavalFilesTool

    context, _events = _context(services)
    result = asyncio.run(NavalFilesTool().run({"operation": "lines", "args": {"hull": WIGLEY},
                                               "filename": "wigley"}, context))
    assert result.ok, result.output
    outputs = context.workspace / "outputs"
    assert (outputs / "wigley.dxf").is_file() and (outputs / "wigley_offsets.csv").is_file()
    text = (outputs / "wigley.dxf").read_text(encoding="ascii")
    assert "SECTIONS" in text and "WATERLINES" in text and "BUTTOCKS" in text
    again = asyncio.run(NavalFilesTool().run({"operation": "lines", "args": {"hull": WIGLEY},
                                              "filename": "wigley"}, context))
    assert again.ok and len(list(outputs.glob("wigley*.dxf"))) == 2 and len(list(outputs.glob("*.csv"))) == 2


def test_plates_developed_nested_dxf_and_svg(services):
    import math

    from engine.domains.engineering.naval.tools import NavalFilesTool

    context, _events = _context(services)
    angles = [i * math.pi / 40 for i in range(21)]
    panel = {"name": "side", "edge_a": [[math.cos(t), math.sin(t), 0] for t in angles],
             "edge_b": [[0.5 * math.cos(t), 0.5 * math.sin(t), 1] for t in angles]}
    result = asyncio.run(NavalFilesTool().run({"operation": "plates", "filename": "kayak", "args": {
        "panels": [panel], "parts": [{"name": "bulkhead", "outline": [[0, 0], [0.4, 0], [0.4, 0.3], [0, 0.3]],
                                       "count": 2}],
        "sheet_width": "2440 mm", "sheet_height": "1220 mm"}}, context))
    assert result.ok, result.output
    outputs = context.workspace / "outputs"
    assert (outputs / "kayak_sheet1.dxf").is_file() and (outputs / "kayak_sheet1_cut.svg").is_file()
    assert '"agrees": true' in result.output and "bulkhead_2" in result.output
    too_big = asyncio.run(NavalFilesTool().run({"operation": "plates", "args": {
        "parts": [{"name": "x", "outline": [[0, 0], [5, 0], [5, 5], [0, 5]]}], "sheet_width": 2.44,
        "sheet_height": 1.22}}, context))
    assert not too_big.ok and "does not fit" in too_big.output


def test_sea_trial_tool(services):
    from engine.domains.engineering.naval.tools import NavalTrialTool

    context, _events = _context(services)
    context.code_root.mkdir(parents=True, exist_ok=True)
    (context.code_root / "trial.nmea").write_text(nmea_log(), encoding="ascii")
    tool = NavalTrialTool()
    assert tool.read_only
    result = asyncio.run(tool.run({"path": "trial.nmea"}, context))
    assert result.ok and '"speed_through_water_kn": 6' in result.output and '"bad_checksum": 1' in result.output
    missing = asyncio.run(tool.run({"path": "nothing.nmea"}, context))
    assert not missing.ok and "does not exist" in missing.output
