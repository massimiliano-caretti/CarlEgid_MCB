"""
The "physics" domain agent (engine/domains/science/physics/agent.py), everything mocked (no model, no network, no
program that is not installed):

  - declaration valid and built in; offering on Italian / English triggers (case-sensitive "FITS"), file formats
    (attached and written), "@physics"; near misses ("persona fisica", a game physics engine, Half-Life, AWS
    Redshift, a chi-square survey test...) never offer it; turned off by agent.domain_agents_disabled; owner only;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, a physics turn offers it with
    the same enum and turn note in every request, the next unrelated turn identical again; network users never;
  - a delegated run: its tools (agent tools in, delegation out), the playbook with the golden rule, a value computed
    by phys_compute reaching the model;
  - dependencies: install hints for every OS, the per-OS FDTD choice (MEEP / fdtd), OpenCV / igor2 / pint missing ->
    "not installed: ask the user" and the helper never run; the helper protocol in a Python without OpenCV;
  - main-loop phys_constant keyword-only and owner-only; FITS stays readable by inspect_file and is the agent's FITS
    module; charts and CSV files written as new files only, the sources untouched; the online sources declared.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


def _agent():
    from engine.domains.framework import registry

    return registry.get("physics")


def _only_physics(services):
    """The other built-in domain agents stay out of the ChatRunner tests (their similarity is noise here)."""
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"physics"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def _context(services, restricted=False, interactive=False):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          restricted=restricted, interactive=interactive)
    return context, events


def _candidates(settings=None):
    from engine.domains.framework import registry

    settings = settings or SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    return [c for c in registry.candidates(settings, restricted=False) if c.name == "physics"]


def _no_similarity():
    vectors = {}

    async def embed(model, texts):                       # orthogonal vectors: no similarity offer
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    return SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                           ollama=SimpleNamespace(embed=embed))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.science.physics.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    names = {factory.name for factory in agent.agent_tools}
    assert names == {"phys_compute", "phys_analyze", "phys_extract", "phys_plot", "phys_check"}
    tools = {factory.name: factory() for factory in agent.agent_tools + agent.main_tools}
    assert all(tools[name].read_only for name in agent.auto_tools)
    assert not tools["phys_plot"].read_only and not tools["phys_extract"].read_only
    assert "phys_plot" not in agent.auto_tools and "phys_extract" not in agent.auto_tools
    assert {s.key for s in agent.online} == {"simbad", "vizier", "gaia", "mast", "ads", "pdg"}
    assert not any(s.consent for s in agent.online)                # public, anonymous reads: declared only
    assert "science_db" in agent.tools and "run_python" in agent.tools


@pytest.mark.parametrize("message", [
    "risolvi questo esercizio di fisica sul circuito RLC", "calcola il tempo di dimezzamento del cobalto 60",
    "spiegami l'equazione di Schrödinger in una buca di potenziale", "fai il fit con barre di errore dei miei dati",
    "quanto vale la costante di Hubble e cos'è la materia oscura?", "frange di interferenza della doppia fenditura",
    "what is the Lorentz factor at 0.9 c?", "compute the half-life of iodine-131 from these counts",
    "reduced chi-square of my pendulum data", "open this FITS image and measure the star",
    "luminosity distance at redshift z = 2", "simulate a Bell state with qubits", "dimensional analysis of F = ma",
    "the physics of a black hole", "convert units with pint units for my lab",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["physics"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "la persona fisica deve pagare l'IMU?", "fammi un programma di attività fisica", "my game physics engine is slow",
    "I love Half-Life 2", "load the table into AWS Redshift", "chi-square test of independence on my survey",
    "the error bars of my survey chart", "she fits right in", "the cross section of this beam drawing",
    "fammi un riassunto del capitolo", "il campo da calcio è bagnato",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    assert asyncio.run(decide(_no_similarity(), _candidates(), message, files=[])).names == [], message


def test_file_formats_mention_switch_and_owner_only():
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    for message, files in (("summarise it", ["m31.fits"]), ("open run.root please", []),
                           ("look at scan.nxs", []), ("read wave0.ibw", []), ("the network is in amp.s2p", []),
                           ("look at it", ["pendulum.trk"]), ("look at it", ["frame.fits.gz"])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["physics"] and decision.offered[0].reason == "file", message
    for garmin in ("summarise run.fit", ):                       # Garmin .fit files are not FITS
        assert asyncio.run(decide(_no_similarity(), _candidates(), garmin, files=[])).names == []
    decision = asyncio.run(decide(fake_services(), _candidates(), "@physics help me", files=[]))
    assert decision.offered[0].reason == "mention"
    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=["physics"]))
    assert _candidates(settings) == []
    settings.agent.domain_agents_disabled = []
    assert "physics" not in [c.name for c in registry.candidates(settings, restricted=True)]


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_physics_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_physics(services)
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
    assert "physics" not in _enum(plain)

    for message in ("risolvi questo esercizio di fisica", "fit my data with error bars and the reduced chi-square",
                    "@physics check my pendulum"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("physics" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- physics: domain agent (Physics): physics expert" in everything
        later = json.dumps(requests[-1]["messages"], ensure_ascii=False)
        assert "- physics: domain agent (Physics)" in later

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_physics(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "risolvi questo esercizio di fisica", user_id="lan-user", restricted=True,
          computer_access=False)
    request = first_request(seen, 0)
    assert "- physics: domain agent" not in json.dumps(request["messages"]) and '"physics"' not in request["schemas"]
    context, _events = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("physics", "x", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("phys_compute", "auto")
    context, _events = _context(services)
    start = len(seen)
    fake.scripts = [call("phys_compute", operation="lorentz", args={"beta": 0.6}),
                    {"message": {"content": "gamma = 1.25"}, "done": True}]
    report, _ = asyncio.run(run_specialist("physics", "Lorentz factor at 0.6 c", context))
    assert report == "gamma = 1.25"
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"phys_compute", "phys_analyze", "phys_extract", "phys_plot", "phys_check", "run_python",
            "science_db", "read_file"} <= tools
    assert not tools & {"delegate_parallel", "find_tools", "arena", "team_task"}
    # nested delegation (I190): a delegate_task listing only its declared helper, when that helper is usable
    assert all(s["function"]["parameters"]["properties"]["agent"]["enum"] == ["julia"]
               for s in json.loads(first["schemas"]) if s["function"]["name"] == "delegate_task")
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Physics" agent' in system and "## Method (Physics)" in system
    assert "never from memory" in system and "SIMBAD (CDS)" in system and "## Tools on this computer" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert '\\"gamma\\": 1.25' in result and "CODATA 2022" in result


def test_compute_tool_reports_bad_arguments_and_unknown_operations(services):
    from engine.domains.science.physics.tools import PhysComputeTool

    context, _events = _context(services)
    bad = asyncio.run(PhysComputeTool().run({"operation": "lorentz", "args": {"speed": 3}}, context))
    assert not bad.ok and "accepted: beta" in bad.output
    unknown = asyncio.run(PhysComputeTool().run({"operation": "warp_drive"}, context))
    assert not unknown.ok and "unknown operation" in unknown.output
    impossible = asyncio.run(PhysComputeTool().run({"operation": "convert", "args": {
        "value": 1, "from_unit": "m", "to_unit": "s"}}, context))
    assert not impossible.ok and "different dimensions" in impossible.output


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
    assert dependencies.applies(by_key["meep"], "linux") and not dependencies.applies(by_key["meep"], "windows")
    assert dependencies.applies(by_key["fdtd"], "windows") and not dependencies.applies(by_key["fdtd"], "macos")
    assert "winget install Kitware.ParaView" in dependencies.missing_message(by_key["paraview"], "windows")
    assert "brew install gnuplot" in dependencies.missing_message(by_key["gnuplot"], "macos")
    assert "pip install opencv-python-headless" in dependencies.missing_message(by_key["opencv"], "linux")


def _nothing_installed(monkeypatch):
    from engine.domains.framework import dependencies

    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")
    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset())


def test_helper_tools_say_what_is_missing(services, tmp_path, monkeypatch):
    import engine.domains.science.physics as physics
    from engine.domains.framework import dependencies
    from engine.domains.science.physics.tools import PhysAnalyzeTool, PhysCheckTool, PhysExtractTool

    _nothing_installed(monkeypatch)
    ran = []

    async def never(*args, **kwargs):
        ran.append(args)
        raise AssertionError("the helper may not run when its library is missing")

    monkeypatch.setattr(physics, "run_helper", never)
    video = tmp_path / "pendulum.mp4"
    video.write_bytes(b"\x00")
    wave = tmp_path / "trace.ibw"
    wave.write_bytes(b"\x00")
    context, _events = _context(services)
    try:
        track = asyncio.run(PhysExtractTool().run({"operation": "video_track", "path": str(video)}, context))
        igor = asyncio.run(PhysAnalyzeTool().run({"operation": "data_file", "path": str(wave)}, context))
        pint = asyncio.run(PhysCheckTool().run({"kind": "units", "args": {"value": 1, "from_unit": "km",
                                                                          "to_unit": "m"}}, context))
    finally:
        dependencies.clear_cache()
    assert not track.ok and "OpenCV is not installed: ask the user" in track.output
    assert "opencv-python-headless" in track.output
    assert not igor.ok and "igor2 is not installed" in igor.output
    assert not pint.ok and "Pint is not installed" in pint.output
    assert not ran


def test_helper_protocol_without_opencv(tmp_path):
    helper = Path(__file__).resolve().parents[5] / "engine" / "sandbox" / "helpers" / "physics_engine.py"
    probe = subprocess.run([sys.executable, "-c", "import importlib.util as u; print(bool(u.find_spec('cv2')))"],
                           capture_output=True, text=True, check=True)
    if probe.stdout.strip() == "True":
        pytest.skip("OpenCV is installed in the test interpreter")
    request = {"operation": "video_track", "args": {"path": str(tmp_path / "x.mp4"), "colour": [255, 0, 0]},
               "outputs": str(tmp_path)}
    run = subprocess.run([sys.executable, "-I", str(helper), json.dumps(request)], capture_output=True, text=True,
                         timeout=60, check=False)
    line = next(line for line in run.stdout.splitlines() if line.startswith("CARLEGID_PHYS_RESULT "))
    answer = json.loads(line.split(" ", 1)[1])
    assert answer["ok"] is False and answer["missing"] == "cv2"
    assert not list(tmp_path.glob("*.csv"))


def test_helper_answers_are_reported_and_checked(services, tmp_path, monkeypatch):
    import engine.domains.science.physics as physics
    from engine.domains.framework import dependencies
    from engine.domains.science.physics.tools import PhysCheckTool, PhysExtractTool

    monkeypatch.setattr(dependencies, "require", lambda agent, keys, settings=None: "")
    seen = []

    async def fake_helper(context, operation, args, readable=None):
        seen.append((operation, args))
        if operation == "units_check":
            return {"ok": True, "result": {"result": 1000.0, "program": "pint 0.26"}}
        if operation == "cosmology_check":
            return {"ok": True, "result": {"matter_lambda_only": {"comoving_distance_Mpc": 3398.7181,
                                                                  "luminosity_distance_Mpc": 6797.4362,
                                                                  "lookback_time_Gyr": 7.94194,
                                                                  "age_at_z_Gyr": 5.86756},
                                           "program": "astropy 8"}}
        target = context.workspace / "outputs" / "pendulum_track.csv"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("t_s,x_m,y_m\n0,0,0\n", encoding="utf-8")
        return {"ok": True, "result": {"fps": 30.0, "found": 90, "program": "OpenCV 5"}, "files": [str(target)],
                "notes": ["y points up"]}

    monkeypatch.setattr(physics, "run_helper", fake_helper)
    context, _events = _context(services)
    units = asyncio.run(PhysCheckTool().run({"kind": "units", "args": {"value": 1, "from_unit": "km",
                                                                       "to_unit": "m"}}, context))
    assert units.ok and '"agrees": true' in units.output and "pint 0.26" in units.output
    cosmos = asyncio.run(PhysCheckTool().run({"kind": "cosmology", "args": {"z": 1}}, context))
    assert cosmos.ok and '"agrees": true' in cosmos.output
    video = tmp_path / "pendulum.mp4"
    video.write_bytes(b"original")
    track = asyncio.run(PhysExtractTool().run({"operation": "video_track", "path": str(video),
                                               "args": {"colour": [255, 0, 0], "metres_per_pixel": 0.001}}, context))
    assert track.ok and "OpenCV 5" in track.output and len(track.files) == 1
    assert video.read_bytes() == b"original"
    assert seen[-1][0] == "video_track" and seen[-1][1]["path"] == str(video)


# --------------------------------------------------------------------------- #
# Main loop, FITS, files written
# --------------------------------------------------------------------------- #

def test_constant_main_tool_keyword_only_and_owner_only(services):
    from engine.domains.framework import registry
    from engine.tools.framework.access_guard import check_restricted_call

    registry.install(services)
    tool = services.tools.get("phys_constant")
    assert tool is not None and tool.keyword_only and tool.owner_only
    assert services.tools.get("phys_compute") is None                       # agent-only tools stay out
    selector = services.tool_selector
    assert "phys_constant" in selector._optional_keyword_tools("quanto vale la costante di planck?")
    assert "phys_constant" in selector._optional_keyword_tools("what is the gravitational constant?")
    assert "phys_constant" in selector._optional_keyword_tools("codata value of the electron mass")
    for text in ("what is the weather?", "a constant function", "the speed of my car", "planck the wood"):
        assert "phys_constant" not in selector._optional_keyword_tools(text), text
    assert services.permissions.policy_for("phys_constant") == "auto"
    context, _events = _context(services)
    result = asyncio.run(tool.run({"names": ["Planck constant", "warp factor"]}, context))
    assert result.ok and "6.62607015e-34" in result.output and "unknown constant" in result.output
    restricted, _ = _context(services, restricted=True)
    refusal = asyncio.run(check_restricted_call(tool, {"names": ["h"]}, restricted))
    assert refusal and "reserved to the owner" in refusal


def _fits(path: Path) -> Path:
    cards = ["SIMPLE  =                    T", "BITPIX  =                  -32", "NAXIS   =                    2",
             "NAXIS1  =                   16", "NAXIS2  =                   16", "OBJECT  = 'TEST    '", "END"]
    header = "".join(card.ljust(80) for card in cards).ljust(2880).encode("ascii")
    data = (np.arange(256, dtype=">f4")).tobytes()
    path.write_bytes(header + data + b"\x00" * (2880 - len(data) % 2880))
    return path


def test_fits_shared_with_inspect_file_and_the_agent(services, tmp_path):
    from engine.domains.framework import playbooks as domain_playbooks
    from engine.formats.scientific_files import fits
    from engine.domains.science.physics.tools import PhysAnalyzeTool, PhysPlotTool

    path = _fits(tmp_path / "field.fits")
    original = path.read_bytes()
    assert "FITS: 1 HDUs" in fits.short_description(path)                  # the main loop's reader, unchanged
    assert domain_playbooks.ASTRO in domain_playbooks.detect_domains("open this FITS image", [])
    context, _events = _context(services)
    analysed = asyncio.run(PhysAnalyzeTool().run({"operation": "fits", "path": str(path)}, context))
    assert analysed.ok and "1 HDUs" in analysed.output
    assert not list(context.workspace.glob("outputs/*.png"))                # read-only: nothing drawn
    drawn = asyncio.run(PhysPlotTool().run({"operation": "fits_image", "args": {"path": str(path)}}, context))
    assert drawn.ok and drawn.files and path.read_bytes() == original


def test_fit_chart_from_a_file_writes_new_files_only(services, tmp_path):
    from engine.domains.science.physics.tools import PhysAnalyzeTool, PhysPlotTool

    path = tmp_path / "pendulum.csv"
    original = "L,T,sT\n0.2,0.90,0.02\n0.4,1.27,0.02\n0.6,1.55,0.02\n0.8,1.80,0.02\n1.0,2.01,0.02\n"
    path.write_text(original, encoding="utf-8")
    context, _events = _context(services)
    fit = asyncio.run(PhysAnalyzeTool().run({"operation": "fit_file", "path": str(path), "args": {
        "x": "L", "y": "T", "sigma_y": "sT", "model": "power"}}, context))
    assert fit.ok and '"chi2"' in fit.output and '"check"' in fit.output
    args = {"path": str(path), "x": "L", "y": "T", "sigma_y": "sT", "model": "power", "filename": "pendulum"}
    first = asyncio.run(PhysPlotTool().run({"operation": "fit", "args": args}, context))
    second = asyncio.run(PhysPlotTool().run({"operation": "fit", "args": args}, context))
    assert first.ok and second.ok
    names = sorted(p.name for p in (context.workspace / "outputs").glob("*.png"))
    assert names == ["pendulum.png", "pendulum_2.png"] and path.read_text(encoding="utf-8") == original
    assert PhysPlotTool().target_paths({"operation": "fit", "args": {"path": str(path)}}, context) == [path]
    theory = asyncio.run(PhysPlotTool().run({"operation": "theory_vs_data", "args": {
        "x": [0.2, 0.4, 0.6], "y": [0.90, 1.27, 1.55], "sigma_y": 0.02, "expression": "2*pi*sqrt(x/g)",
        "values": {"g": 9.80665}}}, context))
    assert theory.ok and "max_deviation_sigmas" in theory.output
