"""
The "architecture" domain agent (engine/domains/engineering/architecture/agent.py), everything mocked (no model, no
network, no program that is not installed):

  - declaration valid and built in, its tools (own + the Mechanics and Geography tools it reuses), read-only auto
    tools, public online services declared; offering on Italian / English triggers (case-sensitive acronyms such as
    SCIA / PRG / BIM / SAL), file formats (attached and written), "@architecture"; near misses never offer it;
    turned off by agent.domain_agents_disabled; owner only;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, an architecture turn offers
    it with the same enum and turn note in every request, the next unrelated turn identical again; network users
    never get it;
  - a delegated run: its tools (delegation out), the playbook with the golden rule and the professional's signature,
    an RC section computed by arch_compute reaching the model with its check and the norm;
  - units refused, failed verifications flagged with the signature note, unknown operations;
  - dependencies: install hints for every OS, per-OS programs (PREGEO / DOCFA on Windows, Code_Aster on Linux), the
    "not installed" report, the DWG converter chosen per OS (ODA first, LibreDWG for DWG -> DXF only) and named;
  - files written only as NEW files (charts, MS Project XML, converted drawings); the source drawing never changed;
  - arch_read on survey / model / cost files.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


def _agent():
    from engine.domains.framework import registry

    return registry.get("architecture")


def _only_architecture(services):
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"architecture"})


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
    return [c for c in registry.candidates(settings, restricted=False) if c.name == "architecture"]


def _no_similarity():
    vectors = {}

    async def embed(model, texts):
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    return SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                           ollama=SimpleNamespace(embed=embed))


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.engineering.architecture.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    names = {f.name for f in agent.agent_tools}
    assert {"arch_compute", "arch_plot", "arch_read", "arch_export"} <= names
    assert {"mech_compute", "mech_plot", "mech_drawing", "geo_compute", "geo_raster"} <= names   # reused
    tools = {factory.name: factory() for factory in agent.agent_tools}
    assert all(tools[name].read_only for name in agent.auto_tools)
    assert not tools["arch_plot"].read_only and not tools["arch_export"].read_only
    assert {"legislation", "create_dxf", "inspect_file", "run_python"} <= set(agent.tools)
    assert agent.online and all(not service.consent for service in agent.online)   # public reads only
    assert agent.main_tools == ()


@pytest.mark.parametrize("message", [
    "calcola lo spettro di risposta NTC 2018 per sottosuolo C", "verifica la trave in c.a. a flessione",
    "capacità portante del plinto di fondazione", "verifica del muro di sostegno con Mononobe",
    "fai la verifica di Glaser di questa parete", "che pratica serve, CILA o SCIA?",
    "quanto è l'indice fondiario secondo il PRG?", "prepara il computo metrico estimativo",
    "compensa la poligonale chiusa del rilievo", "converti le coordinate da Gauss-Boaga a WGS84",
    "calcola le tabelle millesimali del condominio", "devo fare il frazionamento con PREGEO",
    "il geometra mi ha mandato la visura catastale", "emetti il SAL n. 3",
    "design the response spectrum for this site", "check the retaining wall and the slope stability",
    "compute the bill of quantities", "open the IFC model of the house", "bearing capacity of the footing",
    "reinforced concrete beam design to Eurocode 2", "total station survey adjustment",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["architecture"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "the architecture of this microservice is a mess", "la scia della barca sul lago", "pago con il pos",
    "il mio bimbo dorme", "Sal is coming to dinner", "build a solid foundation for the startup",
    "un muro di silenzio tra noi", "la base del progetto software", "I'm setting out on a trip",
    "tracciamento del pacco amazon", "point cloud segmentation with PointNet", "le staffe per le mensole",
    "the radiance of the sunset", "la volumetria del seno", "manutenzione straordinaria dell'auto",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    assert asyncio.run(decide(_no_similarity(), _candidates(), message, files=[])).names == [], message


def test_file_formats_mention_switch_and_owner_only():
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    for message, files in (("look at it", ["house.ifc"]), ("convert pianta.dwg please", []),
                           ("read rilievo.gsi", []), ("process base.21o", []), ("open scan.e57", []),
                           ("the model villa.ifczip", []), ("energy model in case.idf", []), ("arredo.sh3d", [])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["architecture"] and decision.offered[0].reason == "file", message
    decision = asyncio.run(decide(fake_services(), _candidates(), "@architecture help me", files=[]))
    assert decision.offered[0].reason == "mention"
    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=["architecture"]))
    assert _candidates(settings) == []
    settings.agent.domain_agents_disabled = []
    assert "architecture" not in [c.name for c in registry.candidates(settings, restricted=True)]


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_architecture_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_architecture(services)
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
    assert "architecture" not in _enum(plain)

    for message in ("calcola lo spettro di risposta NTC 2018", "check the retaining wall",
                    "@architecture verifica la mia trave"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("architecture" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- architecture: domain agent (Architecture & Civil Engineering): architect" in everything
        assert "- architecture: domain agent" in json.dumps(requests[-1]["messages"], ensure_ascii=False)

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_architecture(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "calcola lo spettro di risposta NTC 2018", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "- architecture: domain agent" not in json.dumps(request["messages"])
    assert '"architecture"' not in request["schemas"]
    context, _events = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("architecture", "x", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("arch_compute", "auto")
    context, _events = _context(services)
    start = len(seen)
    fake.scripts = [call("arch_compute", operation="rc_section", args={
        "b": "30 cm", "h": "50 cm", "As": {"n": 4, "diameter": "16 mm"}, "d": "460 mm", "M_Ed": "120 kNm"}),
        {"message": {"content": "MRd 133 kNm."}, "done": True}]
    report, _ = asyncio.run(run_specialist("architecture", "trave 30x50, 4Ø16", context))
    assert report == "MRd 133 kNm."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"arch_compute", "arch_plot", "arch_read", "arch_export", "mech_compute", "geo_compute",
            "legislation", "run_python", "read_file"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools", "arena", "team_task"}
    system = first["messages"][0]["content"]
    assert "## Method (Architecture & Civil Engineering)" in system
    assert "never\nfrom memory" in system or "never from memory" in system
    assert "SIGNS" in system and "## Tools on this computer" in system and "IFC 2x3 / 4" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "M_Rd_kNm" in result and '\\"agrees\\": true' in result and "NTC 2018" in result
    assert "does not replace the qualified engineer" in result


def test_compute_tool_refuses_units_flags_failures_and_unknown_operations(services):
    from engine.domains.engineering.architecture.tools import ArchComputeTool

    context, _events = _context(services)
    wrong = _run(ArchComputeTool(), {"operation": "rc_section", "args": {"b": "30 kg", "h": "50 cm", "As": "8 cm2",
                                                                         "d": "46 cm"}}, context)
    assert not wrong.ok and "expected a length" in wrong.output
    bad = _run(ArchComputeTool(), {"operation": "snow_load", "args": {"zona": "II"}}, context)
    assert not bad.ok and "accepted: zone" in bad.output
    unknown = _run(ArchComputeTool(), {"operation": "teleport"}, context)
    assert not unknown.ok and "unknown operation" in unknown.output
    weak = _run(ArchComputeTool(), {"operation": "bearing_capacity", "args": {
        "B": "1 m", "D": "0.5 m", "phi": 26, "V": "900 kN"}}, context)
    assert weak.ok and "ATTENTION" in weak.output and "NOT verified" in weak.output
    assert "does not replace the qualified engineer" in weak.output
    assert "Inputs understood (SI): B = 1 m" in weak.output


# --------------------------------------------------------------------------- #
# Dependencies and the DWG converters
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
    assert dependencies.applies(by_key["pregeo"], "windows") and not dependencies.applies(by_key["pregeo"], "linux")
    assert dependencies.applies(by_key["docfa"], "windows") and not dependencies.applies(by_key["docfa"], "macos")
    assert dependencies.applies(by_key["code_aster"], "linux") and not dependencies.applies(by_key["code_aster"],
                                                                                            "windows")
    assert "brew install libredwg" in dependencies.missing_message(by_key["libredwg"], "macos")
    assert "opendesign.com" in dependencies.missing_message(by_key["oda_converter"], "windows")
    assert "winget install CloudCompare.CloudCompare" in dependencies.missing_message(by_key["cloudcompare"],
                                                                                      "windows")
    assert "pip install pyproj" in dependencies.missing_message(by_key["pyproj"], "linux")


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
    assert "ODA File Converter" in prompt and "NOT installed" in prompt


def test_dwg_converter_choice_per_os(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.engineering.architecture import tools as architecture_tools

    context, _events = _context(services)
    present: set[str] = set()
    monkeypatch.setattr(architecture_tools, "_installed", lambda ctx, key: "yes" if key in present else "")
    monkeypatch.setattr(dependencies, "_program", lambda target: "/opt/bin/" + target.split("|")[0])
    assert architecture_tools.dwg_converter(context, "dwg_to_dxf") == ("", "")
    present.update({"oda_converter", "libredwg"})
    assert architecture_tools.dwg_converter(context, "dwg_to_dxf")[0] == "oda_converter"
    present.discard("oda_converter")
    assert architecture_tools.dwg_converter(context, "dwg_to_dxf") == ("libredwg", "/opt/bin/dwg2dxf")
    assert architecture_tools.dwg_converter(context, "dxf_to_dwg") == ("", "")     # LibreDWG: DWG -> DXF only


def test_missing_converter_answers_with_the_install_command(services, tmp_path, monkeypatch):
    from engine.domains.engineering.architecture import tools as architecture_tools

    context, _events = _context(services)
    monkeypatch.setattr(architecture_tools, "_installed", lambda ctx, key: "")
    drawing = tmp_path / "pianta.dwg"
    drawing.write_bytes(b"AC1032fake")
    result = _run(architecture_tools.ArchExportTool(), {"action": "dwg_to_dxf", "path": str(drawing)}, context)
    assert not result.ok and "No DWG converter" in result.output
    assert "ODA File Converter is not installed: ask the user" in result.output
    assert drawing.read_bytes() == b"AC1032fake"


def test_conversion_writes_a_new_file_and_names_the_converter(services, tmp_path, monkeypatch):
    from engine.domains.engineering.architecture import tools as architecture_tools
    from engine.tools.media import model3d as model3d_tools

    context, _events = _context(services)
    calls = []

    async def fake_run(ctx, command, readable, writable, timeout_s, label):
        calls.append(command)
        (Path(writable[0]) / "drawing.dxf").write_text("0\nSECTION\n0\nEOF\n")
        return SimpleNamespace(code=0, output="")

    monkeypatch.setattr(architecture_tools, "dwg_converter", lambda ctx, action: ("libredwg", "/opt/bin/dwg2dxf"))
    monkeypatch.setattr(model3d_tools, "_run_program", fake_run)
    drawing = tmp_path / "pianta.dwg"
    drawing.write_bytes(b"AC1032fake")
    first = _run(architecture_tools.ArchExportTool(), {"action": "dwg_to_dxf", "path": str(drawing)}, context)
    second = _run(architecture_tools.ArchExportTool(), {"action": "dwg_to_dxf", "path": str(drawing)}, context)
    assert first.ok and second.ok and "LibreDWG" in first.output and "partial" in first.output
    outputs = context.workspace / "outputs"
    assert (outputs / "pianta.dxf").is_file() and (outputs / "pianta_2.dxf").is_file()
    assert drawing.read_bytes() == b"AC1032fake" and str(drawing) not in calls[0]   # a copy is converted
    assert calls[0][:3] == ["/opt/bin/dwg2dxf", "-y", "-o"]
    monkeypatch.setattr(architecture_tools, "dwg_converter",
                        lambda ctx, action: ("oda_converter", "/opt/bin/ODAFileConverter"))

    async def oda_run(ctx, command, readable, writable, timeout_s, label):
        calls.append(command)
        (Path(writable[0]) / "drawing.dwg").write_bytes(b"AC1032")
        return SimpleNamespace(code=0, output="")

    monkeypatch.setattr(model3d_tools, "_run_program", oda_run)
    dxf = tmp_path / "pianta.dxf"
    dxf.write_text("0\nEOF\n")
    back = _run(architecture_tools.ArchExportTool(), {"action": "dxf_to_dwg", "path": str(dxf),
                                                      "version": "ACAD2013"}, context)
    assert back.ok and "ODA File Converter" in back.output and calls[-1][3:5] == ["ACAD2013", "DWG"]
    wrong = _run(architecture_tools.ArchExportTool(), {"action": "dwg_to_dxf", "path": str(dxf)}, context)
    assert not wrong.ok and "needs a .dwg file" in wrong.output


# --------------------------------------------------------------------------- #
# Files written: charts and schedules, never overwriting
# --------------------------------------------------------------------------- #

def test_charts_written_as_new_files(services):
    from engine.domains.engineering.architecture.tools import ArchPlotTool

    context, _events = _context(services)
    spectrum = {"ag": 0.25, "F0": 2.4, "Tc_star": 0.3, "soil": "C", "q_factor": 3.9}
    first = _run(ArchPlotTool(), {"operation": "spectrum", "args": spectrum, "filename": "spettro"}, context)
    second = _run(ArchPlotTool(), {"operation": "spectrum", "args": spectrum, "filename": "spettro"}, context)
    assert first.ok and second.ok
    names = sorted(p.name for p in (context.workspace / "outputs").glob("*.png"))
    assert names == ["spettro.png", "spettro_2.png"]
    wall = [{"name": "plaster", "thickness": "1.5 cm", "conductivity": "0.7 W/mK", "mu": 10},
            {"name": "wool", "thickness": "10 cm", "conductivity": "0.04 W/mK", "mu": 1},
            {"name": "concrete", "thickness": "15 cm", "conductivity": "2 W/mK", "mu": 80}]
    for operation, args in (
            ("glaser", {"layers": wall, "T_in": "20 °C", "RH_in": "50 %", "T_out": "-5 °C", "RH_out": "80 %"}),
            ("gantt", {"tasks": [{"id": "A", "duration": 3}, {"id": "B", "duration": 2, "after": ["A"]}]}),
            ("traverse", {"start": [0, 0], "start_azimuth": 100, "angles": [100, 100, 100, 100],
                          "distances": [100, 100, 100, 100]}),
            ("slope", {"profile": [[0, 0], [10, 0], [30, 10], [45, 10]], "phi": 30, "c": "5 kPa"}),
            ("reverberation", {"volume": "200 m3", "surfaces": [{"area": "80 m2", "alpha": {"500": 0.05}},
                                                                 {"area": "100 m2", "alpha": {"500": 0.3}}]})):
        result = _run(ArchPlotTool(), {"operation": operation, "args": args}, context)
        assert result.ok and result.files, (operation, result.output)


def test_schedule_xml_written_as_a_new_file(services):
    from engine.domains.engineering.architecture.tools import ArchExportTool

    context, _events = _context(services)
    args = {"tasks": [{"id": "A", "name": "Scavi", "duration": 3}, {"id": "B", "name": "Fondazioni", "duration": 5,
                                                                    "after": ["A"]}], "start_date": "2026-10-12"}
    first = _run(ArchExportTool(), {"action": "schedule_xml", "args": args, "name": "Casa"}, context)
    second = _run(ArchExportTool(), {"action": "schedule_xml", "args": args, "name": "Casa"}, context)
    assert first.ok and second.ok and "A -> B" in first.output
    outputs = sorted(p.name for p in (context.workspace / "outputs").glob("*.xml"))
    assert outputs == ["schedule.xml", "schedule_2.xml"]
    assert "<PredecessorUID>1</PredecessorUID>" in (context.workspace / "outputs" / "schedule.xml").read_text()


# --------------------------------------------------------------------------- #
# arch_read
# --------------------------------------------------------------------------- #

def test_read_tool_on_survey_and_cost_files(services, tmp_path):
    from engine.domains.engineering.architecture.tools import ArchReadTool

    context, _events = _context(services)
    gsi = tmp_path / "job.gsi"
    gsi.write_text("110001+00000101 21.322+05000000 22.322+10000000 31..00+00012345\n")
    result = _run(ArchReadTool(), {"action": "gsi", "path": str(gsi)}, context)
    assert result.ok and '"slope_distance": 12.345' in result.output
    prices = tmp_path / "prezzi.csv"
    prices.write_text("Codice;Descrizione;UM;Prezzo\nA.1;Intonaco civile;m2;21,40\n")
    found = _run(ArchReadTool(), {"action": "price_list", "path": str(prices), "search": "intonaco"}, context)
    assert found.ok and '"price": 21.4' in found.output
    missing = _run(ArchReadTool(), {"action": "las", "path": str(tmp_path / "none.las")}, context)
    assert not missing.ok and "does not exist" in missing.output
    tool = ArchReadTool()
    assert tool.read_only and tool.path_scope == "file_read"
    assert tool.target_paths({"action": "gsi", "path": str(gsi)}, context) == [gsi.resolve()]


def test_seismic_site_without_the_grid_says_how_to_install_it(services, monkeypatch, tmp_path):
    from engine.domains.engineering.architecture import tools as architecture_tools

    context, _events = _context(services)
    monkeypatch.setattr(architecture_tools, "GRID_PATH", str(tmp_path / "missing_grid.csv"))
    result = _run(architecture_tools.ArchReadTool(), {"action": "seismic_site", "lat": 41.9, "lon": 12.5,
                                                      "return_period": 475}, context)
    assert not result.ok and ("not installed" in result.output or "grid file" in result.output)
