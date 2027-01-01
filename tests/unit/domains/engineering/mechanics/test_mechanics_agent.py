"""
The "mechanics" domain agent (engine/domains/engineering/mechanics/agent.py), everything mocked (no model, no network, no
program that is not installed):

  - declaration valid and built in; offering on Italian / English triggers (also "H7/g6" and "IPE 200",
    case-sensitive), file formats (attached and written), "@mechanics"; near misses never offer it; turned off by
    agent.domain_agents_disabled; owner only;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, a mechanics turn offers it
    with the same enum and turn note in every request, the next unrelated turn identical again; network users never;
  - a delegated run: its tools (agent tools + the DXF / 3D tools CarlEgid had, delegation out), the playbook with the
    golden rule, a beam computed by mech_compute reaching the model with its check;
  - units refused, absurd / failing results flagged, unknown operations;
  - dependencies: install hints for every OS, the per-OS FEM solver (CalculiX / PrePoMax), the "not installed"
    report in the agent's prompt when nothing is installed;
  - main-loop mech_fit keyword-only and owner-only; create_dxf / create_3d_model keep their main-loop keywords;
  - charts and drawings written as new files only (DXF + preview + PDF), never overwriting.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


def _agent():
    from engine.domains.framework import registry

    return registry.get("mechanics")


def _only_mechanics(services):
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"mechanics"})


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
    return [c for c in registry.candidates(settings, restricted=False) if c.name == "mechanics"]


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
    assert "engine.domains.engineering.mechanics.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    assert {f.name for f in agent.agent_tools} == {"mech_compute", "mech_plot", "mech_drawing"}
    tools = {factory.name: factory() for factory in agent.agent_tools + agent.main_tools}
    assert all(tools[name].read_only for name in agent.auto_tools)
    assert not tools["mech_plot"].read_only and not tools["mech_drawing"].read_only
    assert {"create_dxf", "create_3d_model", "inspect_file", "run_python"} <= set(agent.tools)
    assert agent.online == ()                                   # offline at run time


@pytest.mark.parametrize("message", [
    "calcola il momento flettente di una trave appoggiata", "disegna il diagramma del momento e le reazioni vincolari",
    "verifica a fatica dell'albero con il diagramma di Haigh", "dimensiona le ruote dentate del riduttore",
    "che gioco ha un accoppiamento 25 H7/g6?", "verifica di una IPE 200 a flessione",
    "durata dei cuscinetti a 1500 giri", "cerchio di Mohr per questo stato tensionale",
    "compute the bending moment diagram of this cantilever beam", "check the bolt preload and tightening torque",
    "find the natural frequency and critical speed of the shaft", "size the hydraulic cylinder for 40 kN",
    "Otto cycle efficiency with compression ratio 9", "tolerance stack-up of this assembly",
    "design a four-bar linkage for this motion", "make a parametric part with CadQuery",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["mechanics"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "I feel a lot of fatigue today", "shift into a higher gear in our marketing", "the pump at the gas station",
    "what is the critical path of this project?", "my moment of truth", "bend the rules a little",
    "la tolleranza zero sulla criminalità", "il punto di funzionamento del transistor",
    "una trave di legno per il soffitto è bella?", "fammi un riassunto del capitolo",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    assert asyncio.run(decide(_no_similarity(), _candidates(), message, files=[])).names == [], message


def test_file_formats_mention_switch_and_owner_only():
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    for message, files in (("look at it", ["bracket.step"]), ("open housing.FCStd please", []),
                           ("read the results in job.frd", []), ("mesh it", ["part.msh"]),
                           ("check drawing.dxf", []), ("convert flange.iges", [])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["mechanics"] and decision.offered[0].reason == "file", message
    decision = asyncio.run(decide(fake_services(), _candidates(), "@mechanics help me", files=[]))
    assert decision.offered[0].reason == "mention"
    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=["mechanics"]))
    assert _candidates(settings) == []
    settings.agent.domain_agents_disabled = []
    assert "mechanics" not in [c.name for c in registry.candidates(settings, restricted=True)]


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_mechanics_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_mechanics(services)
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
    assert "mechanics" not in _enum(plain)

    for message in ("calcola il momento flettente della trave appoggiata", "size the spur gear pair",
                    "@mechanics check my shaft"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("mechanics" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- mechanics: domain agent (Mechanics): mechanical engineering expert" in everything
        assert "- mechanics: domain agent (Mechanics)" in json.dumps(requests[-1]["messages"], ensure_ascii=False)

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_mechanics(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "calcola il momento flettente della trave", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "- mechanics: domain agent" not in json.dumps(request["messages"]) and '"mechanics"' not in request["schemas"]
    context, _events = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("mechanics", "x", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("mech_compute", "auto")
    context, _events = _context(services)
    start = len(seen)
    fake.scripts = [call("mech_compute", operation="beam", args={
        "length": "4 m", "supports": [{"at": 0, "type": "pin"}, {"at": "4 m", "type": "roller"}],
        "loads": [{"type": "udl", "w": "10 kN/m"}], "I": "1e-5 m4"}),
        {"message": {"content": "M max 20 kN·m."}, "done": True}]
    report, _ = asyncio.run(run_specialist("mechanics", "beam 4 m, 10 kN/m", context))
    assert report == "M max 20 kN·m."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"mech_compute", "mech_plot", "mech_drawing", "create_dxf", "create_3d_model", "run_python",
            "read_file"} <= tools
    assert not tools & {"delegate_parallel", "find_tools", "arena", "team_task"}
    # nested delegation (I190): a delegate_task listing only its declared helper, when that helper is usable
    assert all(s["function"]["parameters"]["properties"]["agent"]["enum"] == ["julia"]
               for s in json.loads(first["schemas"]) if s["function"]["name"] == "delegate_task")
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Mechanics" agent' in system and "## Method (Mechanics)" in system
    assert "never from memory" in system and "signature of a qualified engineer" in system
    assert "## Tools on this computer" in system and "STEP .step / .stp" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert '\\"M_max_kNm\\": 20' in result and '\\"agrees\\": true' in result
    assert "length = 4 m" in result


def test_compute_tool_refuses_units_flags_failures_and_unknown_operations(services):
    from engine.domains.engineering.mechanics.tools import MechComputeTool

    context, _events = _context(services)
    wrong = asyncio.run(MechComputeTool().run({"operation": "axial", "args": {"F": "10 kg", "A": "100 mm2"}},
                                              context))
    assert not wrong.ok and "expected a force" in wrong.output
    bad = asyncio.run(MechComputeTool().run({"operation": "bolt", "args": {"diameter": "M12"}}, context))
    assert not bad.ok and "accepted: size" in bad.output
    unknown = asyncio.run(MechComputeTool().run({"operation": "teleport"}, context))
    assert not unknown.ok and "unknown operation" in unknown.output
    weak = asyncio.run(MechComputeTool().run({"operation": "beam", "args": {
        "length": "6 m", "supports": [{"at": 0}, {"at": "6 m"}], "loads": [{"type": "udl", "w": "40 kN/m"}],
        "section": {"shape": "IPE", "size": 120}, "yield_strength": "235 MPa"}}, context))
    assert weak.ok and "ATTENTION" in weak.output and "YIELDS" in weak.output
    assert "does not replace the design and signature" in weak.output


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
    assert dependencies.applies(by_key["calculix"], "linux") and not dependencies.applies(by_key["calculix"],
                                                                                          "windows")
    assert dependencies.applies(by_key["prepomax"], "windows") and not dependencies.applies(by_key["prepomax"],
                                                                                            "macos")
    assert "winget install FreeCAD.FreeCAD" in dependencies.missing_message(by_key["freecad"], "windows")
    assert "brew install --cask freecad" in dependencies.missing_message(by_key["freecad"], "macos")
    assert "pip install cadquery" in dependencies.missing_message(by_key["cadquery"], "linux")


def test_prompt_reports_what_is_not_installed(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies, registry

    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")
    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset())
    try:
        prompt = registry.role_prompt(_agent(), services.settings)
    finally:
        dependencies.clear_cache()
    assert "CadQuery" in prompt and "NOT installed" in prompt


# --------------------------------------------------------------------------- #
# Main loop and the tools CarlEgid had
# --------------------------------------------------------------------------- #

def test_fit_main_tool_keyword_only_and_owner_only(services):
    from engine.domains.framework import registry
    from engine.tools.framework.access_guard import check_restricted_call

    registry.install(services)
    tool = services.tools.get("mech_fit")
    assert tool is not None and tool.keyword_only and tool.owner_only
    assert services.tools.get("mech_compute") is None                      # agent-only tools stay out
    selector = services.tool_selector
    for text in ("che gioco ha un 25 H7/g6?", "limits of a 40 H7/p6 interference fit", "tolleranze ISO 286"):
        assert "mech_fit" in selector._optional_keyword_tools(text.lower()), text
    for text in ("what is the weather?", "a 3/4 cup of flour", "il gioco del calcio", "page 12/14"):
        assert "mech_fit" not in selector._optional_keyword_tools(text.lower()), text
    assert services.permissions.policy_for("mech_fit") == "auto"
    context, _events = _context(services)
    result = asyncio.run(tool.run({"fit": "H7/g6", "size": 25}, context))
    assert result.ok and "clearance fit" in result.output and '"max_clearance_um": 41' in result.output
    restricted, _ = _context(services, restricted=True)
    refusal = asyncio.run(check_restricted_call(tool, {"fit": "H7/g6", "size": 25}, restricted))
    assert refusal and "reserved to the owner" in refusal


def test_existing_dxf_and_3d_tools_stay_in_the_main_loop(services):
    from engine.agents.tool_choice.tool_selector import KEYWORD_ONLY_TOOLS

    assert "create_3d_model" in KEYWORD_ONLY_TOOLS
    selector = services.tool_selector
    assert "create_dxf" in selector._essential_tools("make a dxf for the laser cutter", False)
    assert "create_3d_model" in selector._essential_tools("crea un modello 3d da stampare", False)


# --------------------------------------------------------------------------- #
# Files written: charts and drawing sheets, never overwriting
# --------------------------------------------------------------------------- #

def test_charts_written_as_new_files(services):
    from engine.domains.engineering.mechanics.tools import MechPlotTool

    context, _events = _context(services)
    beam = {"length": "4 m", "supports": [{"at": 0}, {"at": 4}], "loads": [{"type": "udl", "w": "10 kN/m"}],
            "I": "1e-5 m4"}
    first = asyncio.run(MechPlotTool().run({"operation": "beam", "args": beam, "filename": "trave"}, context))
    second = asyncio.run(MechPlotTool().run({"operation": "beam", "args": beam, "filename": "trave"}, context))
    assert first.ok and second.ok and len(first.files) == 3 and len(second.files) == 3
    names = sorted(p.name for p in (context.workspace / "outputs").glob("*.png"))
    assert len(names) == 6 and "trave_moment.png" in names and "trave_moment_2.png" in names
    for operation, args in (("haigh", {"sigma_a": "100 MPa", "sigma_m": "80 MPa", "uts": "700 MPa",
                                       "yield_strength": "500 MPa"}),
                            ("four_bar", {"crank": "40 mm", "coupler": "120 mm", "rocker": "80 mm",
                                          "ground": "100 mm"}),
                            ("mohr", {"sx": "80 MPa", "sy": "-40 MPa", "txy": "30 MPa"}),
                            ("pump", {"pump_curve": [[0, 40], [10, 38], [20, 33], [30, 25]], "static_head": "10 m",
                                      "system_k": 600000})):
        result = asyncio.run(MechPlotTool().run({"operation": operation, "args": args}, context))
        assert result.ok and result.files, operation


def test_drawing_sheet_dxf_preview_and_pdf(services):
    from engine.domains.engineering.mechanics.tools import MechDrawingTool

    context, _events = _context(services)
    arguments = {"size": "A4", "filename": "piastra", "title": {"title": "Plate", "material": "S235JR"},
                 "views": [{"name": "front", "origin": [60, 100], "scale": "1:2", "entities": [
                     {"type": "rectangle", "corner": [0, 0], "size": [120, 60]},
                     {"type": "circle", "center": [60, 30], "radius": 10}]}],
                 "dimensions": [{"view": "front", "from": [0, 0], "to": [120, 0], "offset": -8},
                                {"view": "front", "type": "diameter", "center": [60, 30], "radius": 10,
                                 "text": "Ø20 H7"}]}
    result = asyncio.run(MechDrawingTool().run(arguments, context))
    assert result.ok, result.output
    outputs = context.workspace / "outputs"
    assert (outputs / "piastra.dxf").is_file() and list(outputs.glob("*.pdf"))
    assert '"value_mm": 120' in result.output and "Ø20 H7" in result.output
    again = asyncio.run(MechDrawingTool().run(arguments, context))
    assert again.ok and (outputs / "piastra.dxf").is_file() and len(list(outputs.glob("*.dxf"))) == 2
    broken = asyncio.run(MechDrawingTool().run({"views": [{"entities": [{"type": "spline"}]}]}, context))
    assert not broken.ok and "spline" in broken.output
