"""
The "Astronomy" domain agent (engine/domains/science/astronomy/agent.py) in the domain-agent framework:

  - the declaration is valid and built in; offered on its Italian / English triggers, its file formats (attached and
    written) and "@astronomy", never on near misses ("prezzi astronomici", the Eclipse IDE, the weather...);
  - ChatRunner, multi-turn: unrelated turns byte-identical to agent.domain_agents off; a matching turn offers it with
    the same enum and turn note in every request; the next unrelated turn is back to identical;
  - a delegated run: its own tools (no delegation), the playbook, a result COMPUTED by astro_compute through the real
    sandboxed helper in an agent environment;
  - dependencies: the install message of each declared dependency for Linux / Windows / macOS, a tool returning
    "not installed" (sgp4, matplotlib, the plate solvers), the per-OS solver choice;
  - online sources (CelesTrak, NOAA): declared with a status line before the fetch, nothing fetched when the user
    gives the data, never a consent dialog (public, anonymous);
  - access: a network user never gets the agent nor its main-loop tool; the main-loop tool astro_sky_today is
    keyword-only (never a semantic extra); only read-only tools run without a dialog;
  - the place: the call's coordinates, the home place of Settings, the IP place already known, none.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.sandbox.helpers.pylib.test_astronomy_engine import ISS_TLE, find_python
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call

ASTRO_PY = find_python("astropy", "numpy")
CHART_PY = find_python("astropy", "numpy", "matplotlib")
needs_astropy = pytest.mark.skipif(ASTRO_PY is None, reason="no Python with astropy")
needs_matplotlib = pytest.mark.skipif(CHART_PY is None, reason="no Python with astropy and matplotlib")


@pytest.fixture(autouse=True)
def fresh_dependencies():
    from engine.domains.framework import dependencies
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def agent():
    from engine.domains.framework import registry
    return registry.get("astronomy")


def context_for(services, conversation_id="astro-chat", restricted=False, interactive=False, events=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        if events is not None:
            events.append(event)

    return ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=emit,
                       restricted=restricted, interactive=interactive)


def statuses(events):
    return [e.data.get("text", "") for e in events if e.type == "status"]


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    assert "engine.domains.science.astronomy.agent" in registry.BUILTIN_MODULES
    declared = agent()
    assert declared is not None and registry.validate(declared) == []
    assert declared.owner_only and declared.playbook
    tools = {factory().name: factory() for factory in declared.agent_tools + declared.main_tools}
    for name in declared.auto_tools:                                  # only read-only tools run without a dialog
        assert tools[name].read_only, name
    assert not tools["astro_export"].read_only and "astro_export" not in declared.auto_tools
    assert "astro_plate_solve" not in declared.auto_tools
    assert {"celestrak", "noaa_tides", "jpl_sbdb"} == {s.key for s in declared.online}
    assert not any(s.consent for s in declared.online)               # public, anonymous sources


def _decide(text, files=None):
    from engine.domains.framework import on_demand
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "astronomy"]
    on_demand._vectors.clear()
    decision = asyncio.run(on_demand.decide(fake_services(), candidates, text, files=files or []))
    return {o.name: o.reason for o in decision.offered}.get("astronomy")


@pytest.mark.parametrize("text", [
    "quando sarà la prossima eclissi totale visibile dall'Italia?", "a che ora è l'equinozio di primavera 2027?",
    "progettami una meridiana per il mio balcone", "calcola l'equazione del tempo per oggi",
    "quali costellazioni vedo stasera dal giardino?", "mi spieghi il pendolo di Foucault?",
    "lezione di geografia astronomica sul moto di rivoluzione", "previsione delle maree a Livorno",
    "when is the next total solar eclipse in Spain?", "what is the sidereal time now in Bologna?",
    "design a sundial for latitude 44", "make me a star chart for tonight", "list the ISS passes this week",
    "convert this right ascension to galactic coordinates", "when is Easter in 2031?",
    "explain the Milankovitch cycles", "plate solving of my night photo",
])
def test_offered_on_triggers(text):
    assert _decide(text) == "trigger", text


@pytest.mark.parametrize("text", [
    "i prezzi delle case sono astronomici", "install the Eclipse IDE plugin for Java",
    "che tempo fa domani a Bologna?", "a che ora parte il treno per Pisa?", "she is a star employee",
    "the moon is beautiful", "convert this csv file to json", "luna di miele a Parigi",
    "fammi un riassunto della riunione",
])
def test_not_offered_on_near_misses(text):
    assert _decide(text) is None, text


def test_offered_on_file_formats_and_mention():
    assert _decide("propagate these elements", files=["iss.tle"]) == "file"
    assert _decide("open de421.bsp and tell me what it covers") == "file"
    assert _decide("run the script tonight.ssc") == "file"
    assert _decide("read hip_main.dat") == "file"
    assert _decide("@astronomy help me") == "mention"


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _only_astronomy(services):
    """The other built-in domain agents stay out of the ChatRunner tests (bag-of-words embeddings are noise)."""
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"astronomy"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def test_unrelated_turns_byte_identical_relevant_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_astronomy(services)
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
    assert "astronomy" not in _enum(plain)

    for message, reason in (("quando cade il prossimo solstizio d'inverno?", "trigger"),
                            ("open orbit.tle and list the passes", "file"),
                            ("@astronomy what is up tonight?", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert all("astronomy" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        notes = {json.dumps(r["messages"][0], ensure_ascii=False) for r in requests}
        assert len(notes) == 1                                       # the same stable prompt in every request
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- astronomy: domain agent (Astronomy): astronomical geography" in everything
        run = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents")
        assert {o["name"]: o["reason"] for o in decision["offered"]}["astronomy"] == reason

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_the_agent(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_astronomy(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "quando sarà la prossima eclissi di sole?", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "astronomy" not in json.dumps(request["messages"]) and '"astronomy"' not in request["schemas"]


# --------------------------------------------------------------------------- #
# A delegated run (the real helper, sandboxed)
# --------------------------------------------------------------------------- #

@needs_astropy
def test_delegated_run_computes_with_its_own_tools(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.domains.framework import registry

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    registry.install(services)
    monkeypatch.setattr(services.settings.agent, "python_executable", Path(ASTRO_PY))
    conversation = services.conversations.create_conversation(model=MODEL)
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          project_root=project)
    start = len(seen)
    fake.scripts = [call("astro_compute", operation="easter", args={"year": 2027}),
                    {"message": {"content": "Easter 2027 is on 28 March."}, "done": True}]
    report, _ = asyncio.run(run_specialist("astronomy", "when is Easter 2027?", context))
    assert report == "Easter 2027 is on 28 March."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    assert {"astro_compute", "astro_export", "astro_satellite_passes", "astro_tides",
            "astro_plate_solve"} <= set(first["tools"])
    assert not {"delegate_task", "delegate_parallel", "find_tools"} & set(first["tools"])
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Astronomy" agent' in system and "Golden rule: every position" in system
    assert "## Online services" in system and "CelesTrak" in system and "## Tools on this computer" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert '\\"gregorian_easter\\": \\"2027-03-28\\"' in result and "computed by CarlEgid with astropy" in result


@needs_matplotlib
def test_export_tool_writes_new_files_in_outputs(services, monkeypatch):
    from engine.domains.science.astronomy.tools import AstroComputeTool, AstroExportTool

    monkeypatch.setattr(services.settings.agent, "python_executable", Path(CHART_PY))
    context = context_for(services)
    place = {"latitude": 44.49, "longitude": 11.34, "timezone": "Europe/Rome", "place_name": "Bologna"}
    first = asyncio.run(AstroExportTool().run({"operation": "sundial_drawing", "args": {"kind": "horizontal"}, **place},
                                              context))
    second = asyncio.run(AstroExportTool().run({"operation": "sundial_drawing", "args": {"kind": "horizontal"}, **place},
                                               context))
    assert first.ok and second.ok, (first.output, second.output)
    assert first.files[0] != second.files[0] and all(f.parent == context.workspace / "outputs" for f in first.files)
    assert first.files[0].read_text().startswith("<svg")
    assert "Place: Bologna (lat 44.4900, lon 11.3400, Europe/Rome) from the coordinates given" in first.output
    tonight = asyncio.run(AstroComputeTool().run({"operation": "tonight", "args": {"date": "2026-10-10"}, **place},
                                                 context))
    assert tonight.ok and '"darkness"' in tonight.output and "Method / precision notes" in tonight.output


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
    de421 = next(d for d in agent().dependencies if d.key == "de421")
    assert "ssd.jpl.nasa.gov" in missing_message(de421, "linux") and "Invoke-WebRequest" in missing_message(de421, "windows")


def _only_modules(monkeypatch, present):
    from engine.domains.framework import dependencies
    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset(n for n in names if n in present))


def test_missing_library_is_reported_with_the_command(services, monkeypatch):
    from engine.domains.science.astronomy.tools import AstroComputeTool, AstroExportTool, AstroSatellitePassesTool

    _only_modules(monkeypatch, {"numpy"})
    result = asyncio.run(AstroComputeTool().run({"operation": "easter", "args": {"year": 2030}}, context_for(services)))
    assert not result.ok and "astropy is not installed: ask the user to install it" in result.output
    _only_modules(monkeypatch, {"numpy", "astropy"})
    chart = asyncio.run(AstroExportTool().run({"operation": "sky_chart", "latitude": 44, "longitude": 10},
                                              context_for(services)))
    assert not chart.ok and "Matplotlib is not installed" in chart.output and "pip install matplotlib" in chart.output

    async def never(*args, **kwargs):
        raise AssertionError("nothing may be fetched")

    import engine.domains.science.astronomy as astronomy
    monkeypatch.setattr(astronomy, "fetch_text", never)
    passes = asyncio.run(AstroSatellitePassesTool().run({"latitude": 44, "longitude": 10}, context_for(services)))
    assert not passes.ok and "sgp4 is not installed" in passes.output


def test_plate_solver_choice_per_os_and_missing(services, monkeypatch, tmp_path):
    from engine.domains.framework import dependencies
    from engine.domains.science.astronomy import tools as astronomy_tools
    from engine.domains.science.astronomy.tools import AstroPlateSolveTool

    photo = tmp_path / "orion.jpg"
    photo.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    result = asyncio.run(AstroPlateSolveTool().run({"path": str(photo)}, context_for(services)))
    assert not result.ok and "No plate solver is installed" in result.output
    assert ("astrometry.net" in result.output) == (dependencies.current_os() in ("linux", "macos"))
    assert "ASTAP is not installed" in result.output

    used = []

    async def fake_solve(solver, program, source, folder, hints):
        used.append(solver)
        return {"solved": True, "ra": 83.82, "dec": -5.39, "field_deg": 2.0, "detail": ""}

    async def fake_compute(context, operation, args, arguments, needs_place=False, timeout_s=None):
        from engine.tools.framework.base import ToolResult
        return ToolResult(f"{operation}: Orion Nebula (M42) in the field")

    monkeypatch.setattr(astronomy_tools, "_solve", fake_solve)
    monkeypatch.setattr(astronomy_tools, "compute", fake_compute)
    monkeypatch.setattr(dependencies, "_program", lambda target: "/usr/bin/" + target.split("|")[0])
    for os_name, expected in (("linux", "astrometry_net"), ("windows", "astap"), ("macos", "astap")):
        dependencies.clear_cache()
        monkeypatch.setattr(dependencies, "current_os", lambda name=os_name: name)
        solved = asyncio.run(AstroPlateSolveTool().run({"path": str(photo)}, context_for(services)))
        assert solved.ok and "Orion Nebula" in solved.output and used[-1] == expected
    assert photo.read_bytes() == b"\xff\xd8\xff"                       # the user's photo untouched


def test_solver_output_parsers():
    from engine.domains.science.astronomy.tools import parse_astap_ini, parse_solve_field

    printed = ("Field center: (RA,Dec) = (83.822, -5.391) deg.\nField size: 2.1 x 1.4 degrees\n"
               "Field rotation angle: up is 1.5 degrees E of N\nsome text pixel scale 3.2 arcsec/pix.\n")
    solved = parse_solve_field(printed)
    assert solved["solved"] and solved["ra"] == 83.822 and solved["field_deg"] == 2.1 and solved["pixel_scale_arcsec"] == 3.2
    assert not parse_solve_field("Did not solve")["solved"]
    ini = "PLTSOLVD=T\nCRVAL1=83.822\nCRVAL2=-5.391\nCDELT1=-0.00089\nCROTA2=1.5\nNAXIS1=6000\n"
    astap = parse_astap_ini(ini)
    assert astap["solved"] and astap["dec"] == -5.391 and astap["field_deg"] == pytest.approx(5.34, abs=0.01)
    assert not parse_astap_ini("PLTSOLVD=F\nERROR=no stars\n")["solved"]


# --------------------------------------------------------------------------- #
# Online sources
# --------------------------------------------------------------------------- #

def test_satellite_elements_fetched_after_the_declaration(services, monkeypatch):
    import engine.domains.science.astronomy as astronomy
    from engine.domains.science.astronomy import tools as astronomy_tools
    from engine.domains.science.astronomy.tools import AstroSatellitePassesTool

    _only_modules(monkeypatch, {"numpy", "astropy", "sgp4"})
    events, order = [], []

    async def fetch(url):
        order.append(("fetch", url, list(statuses(events))))
        return ISS_TLE

    captured = {}

    async def fake_compute(context, operation, args, arguments, needs_place=False, timeout_s=None):
        from engine.tools.framework.base import ToolResult
        captured.update(operation=operation, args=args)
        return ToolResult("passes computed")

    monkeypatch.setattr(astronomy, "fetch_text", fetch)
    monkeypatch.setattr(astronomy_tools, "compute", fake_compute)
    context = context_for(services, events=events)
    result = asyncio.run(AstroSatellitePassesTool().run({"satellite": "ISS", "latitude": 44, "longitude": 10}, context))
    assert result.ok and result.output.startswith("Orbital elements: CelesTrak (NORAD 25544, fetched now)")
    assert order[0][1] == "https://celestrak.org/NORAD/elements/gp.php?CATNR=25544&FORMAT=TLE"
    assert any("CelesTrak" in text for text in order[0][2])           # declared BEFORE the contact
    assert not [e for e in events if e.type == "permission_request"]    # public source: no dialog
    assert captured["args"]["tle"] == ISS_TLE and captured["operation"] == "satellite_passes"

    order.clear()
    given = asyncio.run(AstroSatellitePassesTool().run({"tle": ISS_TLE, "latitude": 44, "longitude": 10,
                                                        "export_ics": True}, context_for(services)))
    assert given.ok and order == [] and captured["operation"] == "calendar_ics"
    assert given.output.startswith("Orbital elements: the elements given")


def test_tide_constants_from_noaa_and_given(services, monkeypatch):
    import engine.domains.science.astronomy as astronomy
    from engine.domains.science.astronomy import tools as astronomy_tools
    from engine.domains.science.astronomy.tools import AstroTidesTool

    _only_modules(monkeypatch, {"numpy", "astropy"})
    fetched, captured = [], {}

    async def fetch(url):
        fetched.append(url)
        return json.dumps({"HarmonicConstituents": [{"name": "M2", "amplitude": 0.58, "phase_GMT": 191.4},
                                                    {"name": "K1", "amplitude": 0.37, "phase_GMT": 219.0}]})

    async def fake_compute(context, operation, args, arguments, needs_place=False, timeout_s=None):
        from engine.tools.framework.base import ToolResult
        captured.update(args)
        return ToolResult("tides computed")

    monkeypatch.setattr(astronomy, "fetch_text", fetch)
    monkeypatch.setattr(astronomy_tools, "compute", fake_compute)
    events = []
    result = asyncio.run(AstroTidesTool().run({"noaa_station": "9414290"}, context_for(services, events=events)))
    assert result.ok and "NOAA CO-OPS station 9414290" in result.output and "9414290/harcon.json" in fetched[0]
    assert captured["constituents"][0] == {"name": "M2", "amplitude": 0.58, "phase": 191.4}
    assert any("NOAA" in text for text in statuses(events))
    fetched.clear()
    given = asyncio.run(AstroTidesTool().run({"constituents": [{"name": "M2", "amplitude": 1, "phase": 0}]},
                                             context_for(services)))
    assert given.ok and fetched == []
    bad = asyncio.run(AstroTidesTool().run({"noaa_station": "abc"}, context_for(services)))
    assert not bad.ok and fetched == []


# --------------------------------------------------------------------------- #
# Main-loop tool, access, place
# --------------------------------------------------------------------------- #

def test_main_loop_tool_keyword_only_owner_only(services):
    from engine.tools.framework.access_guard import check_restricted_call

    tool = services.tools.get("astro_sky_today")
    assert tool is not None and tool.keyword_only and tool.owner_only
    selector = services.tool_selector
    for text in ("a che ora tramonta il sole oggi?", "what time is sunset in Bologna?", "fase lunare di stasera",
                 "is it a full moon tonight?", "quanto dura il giorno oggi?"):
        assert "astro_sky_today" in selector._optional_keyword_tools(text), text
    for text in ("what is the weather?", "plan a trip to the sea", "fammi il conto della spesa",
                 "why is the sky blue during the day and red at sunset?", "edit this sunset photo"):
        assert "astro_sky_today" not in selector._optional_keyword_tools(text), text
    assert services.permissions.policy_for("astro_sky_today") == "auto"
    refusal = asyncio.run(check_restricted_call(tool, {}, context_for(services, restricted=True)))
    assert refusal and "reserved to the owner" in refusal


def test_semantic_selection_never_adds_the_main_tool(services):
    import numpy as np

    selector = services.tool_selector
    names = [tool.name for tool in services.tools.all()]
    matrix = np.zeros((len(names), 4), dtype=np.float32)
    matrix[:, 1] = 1.0
    matrix[names.index("astro_sky_today")] = [1.0, 0.0, 0.0, 0.0]
    selector._names, selector._matrix = names, matrix

    async def embed(model, texts):
        return [[1.0, 0.0, 0.0, 0.0] for _ in texts]

    services.ollama.embed = embed
    chosen = asyncio.run(selector.select("tell me something nice about the sky", computer_access=True))
    assert "astro_sky_today" not in [t.name for t in chosen]


def test_place_resolution(services, monkeypatch):
    from engine.domains.science.astronomy import resolve_place, system_timezone

    given = resolve_place({"latitude": 45, "longitude": 9, "timezone": "Europe/Rome"}, services)
    assert given.data["latitude"] == 45.0 and given.source == "the coordinates given"
    monkeypatch.setattr(services.location, "_report", None, raising=False)
    nothing = resolve_place({}, services)
    assert nothing.data is None and "Settings" in nothing.notes[0]
    monkeypatch.setattr(services.location, "_report",
                        SimpleNamespace(latitude=44.5, longitude=11.3, city="Bologna", country="Italy"), raising=False)
    approximate = resolve_place({}, services)
    assert approximate.data["name"] == "Bologna, Italy" and "APPROXIMATE" in approximate.source
    assert approximate.data["timezone"] == (services.settings.astronomy.timezone or system_timezone())
    monkeypatch.setattr(services.settings.astronomy, "latitude", 44.49)
    monkeypatch.setattr(services.settings.astronomy, "longitude", 11.34)
    monkeypatch.setattr(services.settings.astronomy, "timezone", "Europe/Rome")
    home = resolve_place({}, services)
    assert home.data["timezone"] == "Europe/Rome" and home.source.startswith("the home place")
    assert resolve_place({"latitude": "x", "longitude": 1}, services).data is None


def test_compute_without_place_says_so(services, monkeypatch):
    from engine.domains.science.astronomy.tools import AstroComputeTool

    _only_modules(monkeypatch, {"numpy", "astropy"})
    monkeypatch.setattr(services.location, "_report", None, raising=False)
    result = asyncio.run(AstroComputeTool().run({"operation": "sun"}, context_for(services)))
    assert not result.ok and "no place known" in result.output
    bad = asyncio.run(AstroComputeTool().run({"operation": "horoscope"}, context_for(services)))
    assert not bad.ok and "unknown operation" in bad.output
