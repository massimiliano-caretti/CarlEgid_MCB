"""
The "astronautics" domain agent (engine/domains/engineering/astronautics/agent.py), everything mocked (no model, no
network, no program that is not installed):

  - declaration valid and built in (sorted BUILTIN_MODULES); offering on Italian / English triggers, the field's
    file formats (attached and written), "@astronautics"; near misses never offer it (product launches, the GMAT
    exam, Basilisk the creature, SSO logins...); turned off by agent.domain_agents_disabled; owner only;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, an astronautics turn offers
    it with the same enum and turn note in every request, the next unrelated turn identical again; network users
    never get it;
  - a delegated run: its tools (own tools + astro_satellite_passes + mech_compute, delegation out), the playbook with
    the golden rule, a Hohmann transfer computed by space_compute reaching the model with its check;
  - the compute tool: wrong units refused, warnings flagged, unknown operations;
  - dependencies: install hints for every OS, the "not installed" report, space_gmat refusing without GMAT and
    running a mocked GmatConsole sandboxed with the report written in the outputs folder;
  - online: CelesTrak / Launch Library declared with a status line BEFORE the (mocked) fetch, no dialog (public);
  - files: charts, TLE / OEM / KML / SysML written as NEW files (never overwriting), files read back.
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

ISS_TLE = """ISS (ZARYA)
1 25544U 98067A   08264.51782528 -.00002182  00000-0 -11606-4 0  2927
2 25544  51.6416 247.4627 0006703 130.5360 325.0288 15.72125391563537
"""


def _agent():
    from engine.domains.framework import registry

    return registry.get("astronautics")


def _only_astronautics(services):
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"astronautics"})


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


def _statuses(events):
    return [e.data.get("text", "") for e in events if e.type == "status"]


def _candidates(settings=None):
    from engine.domains.framework import registry

    settings = settings or SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    return [c for c in registry.candidates(settings, restricted=False) if c.name == "astronautics"]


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
    assert "engine.domains.engineering.astronautics.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only and agent.playbook
    tools = {factory.name: factory() for factory in agent.agent_tools}
    assert set(tools) == {"space_compute", "space_plot", "space_read", "space_write", "space_online", "space_gmat",
                          "astro_satellite_passes", "mech_compute"}
    assert all(tools[name].read_only for name in agent.auto_tools)          # only read-only tools without a dialog
    assert not tools["space_plot"].read_only and not tools["space_write"].read_only
    assert not tools["space_gmat"].read_only and "space_gmat" not in agent.auto_tools
    assert {"run_python", "create_3d_model", "create_spreadsheet", "create_document"} <= set(agent.tools)
    assert {s.key for s in agent.online} == {"celestrak", "launch_library"}
    assert not any(s.consent for s in agent.online)                         # public, anonymous sources


@pytest.mark.parametrize("message", [
    "quanto delta-v serve per passare da 400 km all'orbita geostazionaria?",
    "calcola un trasferimento di Hohmann verso Marte", "progetta un CubeSat 3U con il budget di massa",
    "dimensiona le ruote di reazione per il controllo d'assetto", "il mio razzo amatoriale è stabile?",
    "risolvi il problema di Lambert", "che impulso specifico ha questo motore a razzo?",
    "progettare una stazione spaziale con gravità artificiale", "finestra di lancio per Marte nel 2026",
    "Hohmann transfer from LEO to GEO", "draw the porkchop plot for Earth to Mars",
    "link budget for an S-band downlink", "design a satellite bus for Earth observation",
    "compute the Isp and the staging of this launch vehicle", "atmospheric re-entry heating of a capsule",
    "sun-synchronous orbit at 700 km", "upcoming rocket launches this week", "model rocket apogee with a C6",
    "write a GMAT script for this orbit", "Walker constellation 24/3/1",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["astronautics"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "the launch window for our new product is next spring", "upcoming launches of our app on the store",
    "I am preparing the GMAT exam for business school", "the basilisk in Harry Potter",
    "configure SSO login for the company", "my monthly budget is too tight", "il lanciatore della squadra di baseball",
    "la finestra di lancio del nuovo prodotto", "a rocket salad with parmesan", "the Eclipse IDE crashed",
    "the orbit of the conversation drifted", "fai un riassunto del capitolo",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    assert asyncio.run(decide(_no_similarity(), _candidates(), message, files=[])).names == [], message


def test_file_formats_mention_switch_and_owner_only():
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    for message, files in (("look at it", ["iss.tle"]), ("check flight.ork please", []),
                           ("read the ephemeris in mission.oem", []), ("this motor", ["C6.eng"]),
                           ("open the model", ["sat.capella"]), ("convert track.czml", [])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["astronautics"] and decision.offered[0].reason == "file", message
    decision = asyncio.run(decide(fake_services(), _candidates(), "@astronautics help me", files=[]))
    assert decision.offered[0].reason == "mention"
    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=["astronautics"]))
    assert _candidates(settings) == []
    settings.agent.domain_agents_disabled = []
    assert "astronautics" not in [c.name for c in registry.candidates(settings, restricted=True)]


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_astronautics_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_astronautics(services)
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
    assert "astronautics" not in _enum(plain)

    for message in ("calcola il delta-v del trasferimento di Hohmann", "size the solar array of my CubeSat",
                    "@astronautics plan a lunar mission"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="notes.md"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("astronautics" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- astronautics: domain agent (Astronautics): astronautics and space systems engineer" in everything
        assert "- astronautics: domain agent (Astronautics)" in json.dumps(requests[-1]["messages"],
                                                                          ensure_ascii=False)

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_astronautics(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "calcola il trasferimento di Hohmann", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "- astronautics: domain agent" not in json.dumps(request["messages"])
    assert '"astronautics"' not in request["schemas"]
    report, _ = asyncio.run(run_specialist("astronautics", "x", _context(services, restricted=True)))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("space_compute", "auto")
    context = _context(services)
    start = len(seen)
    fake.scripts = [call("space_compute", operation="hohmann", args={"altitude_1": "300 km", "altitude_2": 35786}),
                    {"message": {"content": "3.89 km/s."}, "done": True}]
    report, _ = asyncio.run(run_specialist("astronautics", "LEO 300 km to GEO", context))
    assert report == "3.89 km/s."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"space_compute", "space_plot", "space_read", "space_write", "space_online", "space_gmat",
            "astro_satellite_passes", "mech_compute", "run_python", "create_spreadsheet"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools", "arena", "team_task"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Astronautics" agent' in system and "## Method (Astronautics)" in system
    assert "never from memory" in system and "FIRM REFUSAL" in system and "ENAC" in system
    assert "## Tools on this computer" in system and "CCSDS OEM" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert '\\"dv_total_km_s\\": 3.89' in result and '\\"agrees\\": true' in result
    assert "altitude_2 = 3.5786e+07 m (bare number: km assumed)" in result


def test_compute_tool_refuses_units_flags_warnings_and_unknown_operations(services):
    from engine.domains.engineering.astronautics.tools import SpaceComputeTool

    context = _context(services)
    wrong = asyncio.run(SpaceComputeTool().run({"operation": "orbit", "args": {"altitude": "400 kg"}}, context))
    assert not wrong.ok and "expected a length" in wrong.output
    bad = asyncio.run(SpaceComputeTool().run({"operation": "hohmann", "args": {"height": 400}}, context))
    assert not bad.ok and "accepted:" in bad.output
    unknown = asyncio.run(SpaceComputeTool().run({"operation": "warp_drive"}, context))
    assert not unknown.ok and "unknown operation" in unknown.output
    low = asyncio.run(SpaceComputeTool().run({"operation": "orbit", "args": {"perigee_altitude": 100,
                                                                              "apogee_altitude": 300}}, context))
    assert low.ok and "ATTENTION" in low.output and "150 km" in low.output
    budget = asyncio.run(SpaceComputeTool().run({"operation": "budget", "args": {
        "items": [{"name": "payload", "value": "5 kg"}], "limit": "4 kg"}}, context))
    assert budget.ok and "EXCEEDS" in budget.output and "design-study results" in budget.output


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
    assert "sourceforge.net/projects/gmat" in dependencies.missing_message(by_key["gmat"], "windows")
    assert "brew install --cask openrocket" in dependencies.missing_message(by_key["openrocket"], "macos")
    assert "gfortran" in dependencies.missing_message(by_key["rocketcea"], "linux")
    assert "pip install orekit-jpype" in dependencies.missing_message(by_key["orekit"], "macos")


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
    assert "NASA GMAT" in prompt and "NOT installed" in prompt and "RocketCEA" in prompt


def test_gmat_tool_refuses_without_gmat_and_runs_it_sandboxed(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.sandbox import core as sandbox
    from engine.domains.engineering.astronautics.tools import SpaceGmatTool
    from engine.tools.framework.base import ToolResult  # noqa: F401

    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")
    script = tmp_path / "mission.script"
    script.write_text("Create Spacecraft Sat;\nCreate ReportFile Report;\nReport.Filename = 'report.txt';\n"
                      "BeginMissionSequence;\nPropagate Prop(Sat) {Sat.ElapsedDays = 1};\n")
    context = _context(services)
    try:
        refused = asyncio.run(SpaceGmatTool().run({"path": str(script)}, context))
        assert not refused.ok and "NASA GMAT (GmatConsole) is not installed" in refused.output
        program = tmp_path / "gmat" / "bin" / "GmatConsole"
        program.parent.mkdir(parents=True)
        program.write_text("#!/bin/sh\n")
        dependencies.clear_cache()
        monkeypatch.setattr(dependencies, "_program", lambda target: str(program))
        seen = {}

        async def fake_run(plan, command, cwd, timeout_s, **kwargs):
            seen.update(command=command, network=plan.network)
            copy = Path(command[-1])
            text = copy.read_text()
            seen["text"] = text
            report = text.split("Report.Filename = '")[1].split("'")[0]
            Path(report).write_text("UTC X Y Z\n")
            return SimpleNamespace(code=0, output="Mission run completed.", exit_reason="", note=lambda: "")

        monkeypatch.setattr(sandbox.runner, "run_sandboxed", fake_run)
        result = asyncio.run(SpaceGmatTool().run({"path": str(script)}, context))
    finally:
        dependencies.clear_cache()
    assert result.ok and "Mission run completed." in result.output
    assert seen["command"][0] == str(program) and seen["command"][1] == "--run" and not seen["network"]
    outputs = context.workspace / "outputs"
    assert str(outputs / "report.txt") in seen["text"] and (outputs / "report.txt").is_file()
    assert script.read_text().count("'report.txt'") == 1                     # the user's script is untouched


# --------------------------------------------------------------------------- #
# Online sources (public, declared before the contact)
# --------------------------------------------------------------------------- #

def test_online_tle_and_launches_declared_before_the_fetch(services, monkeypatch):
    import engine.domains.science.astronomy as astronomy
    from engine.domains.engineering.astronautics import tools as astronautics_tools
    from engine.domains.engineering.astronautics.tools import SpaceOnlineTool

    events, order = [], []

    async def fetch_tle_text(url, *args, **kwargs):
        order.append(("tle", url, list(_statuses(events))))
        return ISS_TLE

    async def fetch(url, max_bytes):
        order.append(("doc", url, list(_statuses(events))))
        if "launch" in url:
            return json.dumps({"results": [{"name": "Falcon 9 | Starlink", "net": "2026-10-12T10:00:00Z",
                                            "status": {"abbrev": "Go"}, "lsp_name": "SpaceX",
                                            "location": "Cape Canaveral", "mission": "Starlink"}]})
        return ISS_TLE

    monkeypatch.setattr(astronomy, "fetch_text", fetch_tle_text)
    monkeypatch.setattr(astronautics_tools.online, "fetch", fetch)
    context = _context(services, events=events)
    one = asyncio.run(SpaceOnlineTool().run({"action": "tle", "satellite": "iss"}, context))
    assert one.ok and '"norad": 25544' in one.output and "CATNR=25544" in order[0][1]
    assert any("CelesTrak" in text for text in order[0][2])                 # declared BEFORE the contact
    group = asyncio.run(SpaceOnlineTool().run({"action": "tle", "group": "stations"}, context))
    assert group.ok and "GROUP=stations" in order[1][1]
    launches = asyncio.run(SpaceOnlineTool().run({"action": "launches", "limit": 3}, context))
    assert launches.ok and "Falcon 9" in launches.output and "limit=3" in order[2][1]
    assert any("Launch Library" in text for text in order[2][2])
    assert not [e for e in events if e.type == "permission_request"]       # public sources: no dialog
    bad = asyncio.run(SpaceOnlineTool().run({"action": "tle", "group": "../../etc"}, context))
    assert not bad.ok and len(order) == 3


# --------------------------------------------------------------------------- #
# Files: charts and formats, never overwriting
# --------------------------------------------------------------------------- #

def test_charts_written_as_new_files(services):
    from engine.domains.engineering.astronautics.tools import SpacePlotTool

    context = _context(services)
    args = {"altitude": 400, "i": 51.6, "duration": "5600 s", "step": "60 s"}
    first = asyncio.run(SpacePlotTool().run({"operation": "orbit", "args": args, "filename": "iss"}, context))
    second = asyncio.run(SpacePlotTool().run({"operation": "orbit", "args": args, "filename": "iss"}, context))
    assert first.ok and second.ok and len(first.files) == 2 and len(second.files) == 2
    names = sorted(p.name for p in (context.workspace / "outputs").glob("*.png"))
    assert "iss_xy.png" in names and "iss_xy_2.png" in names
    for operation, op_args in (("ground_track", {"tle": ISS_TLE, "duration": "10800 s", "step": "60 s"}),
                               ("porkchop", {"departure_start": "2026-09-01", "departure_end": "2027-01-01",
                                             "tof_min": "150 d", "tof_max": "350 d", "steps": 15}),
                               ("decay", {"altitude": 350, "mass": 4, "area": "0.03 m2"}),
                               ("reentry", {"entry_speed": "7.8 km/s", "entry_angle": 3,
                                            "ballistic_coefficient": 300}),
                               ("ascent", {"stages": [{"propellant_mass": "395 t", "dry_mass": "25.6 t", "isp": 311,
                                                       "isp_sl": 282, "thrust": "7607 kN"}], "payload": "100 t"})):
        result = asyncio.run(SpacePlotTool().run({"operation": operation, "args": op_args}, context))
        assert result.ok and result.files and all(Path(f).is_file() for f in result.files), operation


def test_formats_written_and_read_back(services):
    from engine.domains.engineering.astronautics.tools import SpaceReadTool, SpaceWriteTool

    context = _context(services)
    outputs = context.workspace / "outputs"
    tle = asyncio.run(SpaceWriteTool().run({"format": "tle", "filename": "plan", "args": {
        "name": "PLAN-1", "norad": 99999, "epoch": "2026-10-10T00:00:00Z", "i_deg": 97.6, "raan_deg": 10, "e": 0.001,
        "argp_deg": 90, "mean_anomaly_deg": 0, "mean_motion_rev_day": 15.0}}, context))
    again = asyncio.run(SpaceWriteTool().run({"format": "tle", "filename": "plan", "args": {
        "name": "PLAN-1", "norad": 99999, "epoch": "2026-10-10T00:00:00Z", "i_deg": 97.6, "raan_deg": 10, "e": 0.001,
        "argp_deg": 90, "mean_anomaly_deg": 0, "mean_motion_rev_day": 15.0}}, context))
    assert tle.ok and again.ok and (outputs / "plan.tle").is_file() and (outputs / "plan_2.tle").is_file()
    assert '"checksums_ok": true' in tle.output
    read = asyncio.run(SpaceReadTool().run({"path": str(outputs / "plan.tle")}, context))
    assert read.ok and '"norad": 99999' in read.output
    oem = asyncio.run(SpaceWriteTool().run({"format": "oem", "args": {
        "altitude": 500, "i": 97.4, "epoch": "2026-10-10T00:00:00Z", "duration": "600 s", "step": "60 s",
        "object_name": "DEMO"}}, context))
    assert oem.ok and '"states": 11' in oem.output
    back = asyncio.run(SpaceReadTool().run({"path": str(outputs / "space_oem.oem")}, context))
    assert back.ok and "CCSDS OEM" in back.output and "DEMO" in back.output
    kml = asyncio.run(SpaceWriteTool().run({"format": "kml", "args": {"tle": ISS_TLE, "duration": "5400 s",
                                                                       "name": "ISS"}}, context))
    assert kml.ok and kml.files and Path(kml.files[0]).suffix == ".kml"
    sysml = asyncio.run(SpaceWriteTool().run({"format": "sysml", "args": {"requirements": [
        {"id": "PWR-001", "name": "eol power", "text": "The array shall give 110 W at end of life."}]}}, context))
    assert sysml.ok and "eolPower" in Path(sysml.files[0]).read_text()
    gmat = asyncio.run(SpaceWriteTool().run({"format": "gmat", "args": {"name": "Demo", "a_km": 6878}}, context))
    assert gmat.ok and "Spacecraft" in gmat.output
    missing = asyncio.run(SpaceReadTool().run({"path": str(outputs / "nothing.tle")}, context))
    assert not missing.ok
