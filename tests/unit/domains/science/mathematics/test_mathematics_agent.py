"""
The "mathematics" domain agent (engine/domains/science/mathematics/agent.py), everything mocked (no model, no network,
no program that is not installed):

  - declaration valid and built in, its tools' operations in step with the carlegid_math package; offering on
    Italian / English triggers (case-sensitive "ODE"), file formats (attached and written), "@mathematics"; near
    misses with common words never offer it; turned off by agent.domain_agents_disabled; owner only;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, a mathematics turn offers it
    with the same enum and turn note in every request, the next unrelated turn identical again; network users never;
  - a delegated run: agent tools in, delegation out, the playbook with the golden rule and the non-Euclidean rules,
    a result computed by math_lab (helper mocked) reaching the model with its checks and status;
  - dependencies: install hints for every OS, the per-OS programs (Macaulay2 not on Windows, FEniCSx not on
    Windows), math_cas choosing the best installed program for an area and refusing when none is installed (nothing
    runs), Z3 / pix2tex missing -> "not installed: ask the user";
  - the existing `math` tool stays a keyword-only main-loop tool; engine.domains.science.mathematics.compute is the shared API.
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

    return registry.get("mathematics")


def _only_mathematics(services):
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"mathematics"})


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
                          restricted=restricted)
    return context, events


def _candidates(settings=None):
    from engine.domains.framework import registry

    settings = settings or SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    return [c for c in registry.candidates(settings, restricted=False) if c.name == "mathematics"]


def _no_similarity():
    vectors = {}

    async def embed(model, texts):                       # orthogonal vectors: no similarity offer
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    return SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                           ollama=SimpleNamespace(embed=embed))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_built_in_and_in_step_with_the_laboratory():
    import importlib
    import sys

    from engine.domains.framework import registry
    from engine.domains.science.mathematics import tools as mt

    agent = _agent()
    assert "engine.domains.science.mathematics.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only and agent.online == ()
    tools = {factory.name: factory() for factory in agent.agent_tools}
    assert set(tools) == {"math_lab", "math_figure", "math_read_file", "math_cas", "math_read_formula"}
    assert all(tools[name].read_only for name in agent.auto_tools)
    assert not tools["math_figure"].read_only and not tools["math_cas"].read_only
    assert "math_cas" not in agent.auto_tools and "math_figure" not in agent.auto_tools
    assert "math" in agent.tools                                    # the existing tool is the agent's first module
    # the operations named by the tools are exactly those of carlegid_math (importable without SymPy)
    pylib = str(Path(mt.__file__).resolve().parents[3] / "sandbox" / "helpers" / "pylib")
    sys.path.insert(0, pylib)
    try:
        gm = importlib.import_module("carlegid_math")
        gm.load()
        catalogue = gm.catalogue()
    finally:
        sys.path.remove(pylib)
    for area, operations in mt.COMPUTE_AREAS.items():
        assert sorted(operations) == sorted(line.split(":")[0] for line in catalogue[area]), area
    assert sorted(mt.FIGURE_OPERATIONS) == sorted([line.split(":")[0] for line in catalogue["plots"]] +
                                                  ["write_math_file"])


@pytest.mark.parametrize("message", [
    "fammi lo studio di funzione di f(x) = x^3 - 3x", "calcola autovalori e autovettori di questa matrice",
    "nel disco di Poincaré calcola l'area del triangolo", "risolvi questa equazione differenziale",
    "trova la base di Groebner dell'ideale", "applica il teorema cinese del resto", "esercizi di matematica per il liceo",
    "find the Jordan form of A", "compute the Christoffel symbols of this metric", "solve this ODE numerically",
    "what is the Galois group of x^3 - 2", "run it in PARI/GP", "Lagrange multipliers for this constrained problem",
    "draw the phase portrait of this dynamical system", "Black-Scholes price of the call",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["mathematics"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "an ode to the summer sea", "inequality in our society is growing", "the topology of the office network",
    "I am going to Monte Carlo next week", "the maxima of the temperature this week", "a maple tree in the garden",
    "the determinant of success is effort", "fammi un riassunto del capitolo", "the highs and lows of the market",
    "plan the decision tree for the support team",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    assert asyncio.run(decide(_no_similarity(), _candidates(), message, files=[])).names == [], message


def test_file_formats_mention_switch_and_owner_only():
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    for message, files in (("look at it", ["construction.ggb"]), ("open data.mat please", []),
                           ("read notebook.wxm", []), ("check proof.lean", []), ("solve model.mps", []),
                           ("summarise it", ["b000045.txt"]), ("what is in worksheet.mw", [])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["mathematics"] and decision.offered[0].reason == "file", message
    decision = asyncio.run(decide(fake_services(), _candidates(), "@mathematics help me", files=[]))
    assert decision.offered[0].reason == "mention"
    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=["mathematics"]))
    assert _candidates(settings) == []
    settings.agent.domain_agents_disabled = []
    assert "mathematics" not in [c.name for c in registry.candidates(settings, restricted=True)]


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_mathematics_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_mathematics(services)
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
    assert "mathematics" not in _enum(plain)

    for message in ("calcola gli autovalori di questa matrice", "solve this differential equation",
                    "@mathematics check my proof"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("mathematics" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- mathematics: domain agent (Mathematics): mathematics laboratory" in everything
        later = json.dumps(requests[-1]["messages"], ensure_ascii=False)
        assert "- mathematics: domain agent (Mathematics)" in later

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_mathematics(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "calcola gli autovalori di questa matrice", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "- mathematics: domain agent" not in json.dumps(request["messages"])
    assert '"mathematics"' not in request["schemas"]
    context, _events = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("mathematics", "x", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

LAB_ANSWER = {"ok": True, "result": {"angles_deg": [90.0, 30.96, 30.96], "angle_sum_deg": 151.93, "area": 0.48996},
              "status": "verified", "method": "hyperbolic law of cosines",
              "space": {"space": "hyperbolic plane H^2", "model": "Poincare disk", "curvature": "K = -1"},
              "checks": [{"method": "angles from the conformal disk model", "agrees": True, "detail": "same"},
                         {"method": "angle sum < 180 deg (hyperbolic rule)", "agrees": True, "detail": "151.93"}]}


def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    import engine.domains.science.mathematics as mathematics
    from engine.domains.framework import dependencies
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("math_lab", "auto")
    monkeypatch.setattr(dependencies, "require", lambda agent, keys, settings=None: "")
    calls = []

    async def fake_helper(context, operation, args, timeout_s=None, readable=None):
        calls.append((operation, args))
        return LAB_ANSWER

    monkeypatch.setattr(mathematics, "run_helper", fake_helper)
    context, _events = _context(services)
    start = len(seen)
    args = {"model": "disk", "vertices": [[0, 0], [0.5, 0], [0, 0.5]]}
    fake.scripts = [call("math_lab", operation="hyperbolic_triangle", args=args),
                    {"message": {"content": "Angle sum 151.93 deg."}, "done": True}]
    report, _ = asyncio.run(run_specialist("mathematics", "angles of the hyperbolic triangle", context))
    assert report == "Angle sum 151.93 deg."
    assert calls == [("hyperbolic_triangle", args)]
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"math_lab", "math_figure", "math_read_file", "math_cas", "math_read_formula", "math", "run_python"} <= tools
    assert not tools & {"delegate_parallel", "find_tools", "arena", "team_task"}
    # nested delegation (I190): a delegate_task listing only its declared helper, when that helper is usable
    assert all(s["function"]["parameters"]["properties"]["agent"]["enum"] == ["julia"]
               for s in json.loads(first["schemas"]) if s["function"]["name"] == "delegate_task")
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Mathematics" agent' in system and "## Method (Mathematics)" in system
    assert "GOLDEN RULE: you never compute" in system and "DECLARE the space, the model and the curvature" in system
    assert "## Tools on this computer" in system and "GeoGebra .ggb" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "Declared space: space: hyperbolic plane H^2" in result and "Status: VERIFIED" in result
    assert "angle sum < 180 deg (hyperbolic rule): agrees" in result


def test_lab_tool_routes_operations_and_reports_disagreement(services, monkeypatch):
    import engine.domains.science.mathematics as mathematics
    from engine.domains.framework import dependencies
    from engine.domains.science.mathematics.tools import MathFigureTool, MathLabTool

    monkeypatch.setattr(dependencies, "require", lambda agent, keys, settings=None: "")
    context, _events = _context(services)
    unknown = asyncio.run(MathLabTool().run({"operation": "teleport"}, context))
    assert not unknown.ok and "catalogue" in unknown.output
    wrong_tool = asyncio.run(MathLabTool().run({"operation": "plot_function"}, context))
    assert not wrong_tool.ok and "math_figure" in wrong_tool.output
    listing = asyncio.run(MathLabTool().run({"operation": "catalogue"}, context))
    assert listing.ok and "noneuclid: hyperbolic_point" in listing.output

    async def disagreeing(context, operation, args, timeout_s=None, readable=None):
        return {"ok": True, "result": {"value": 1}, "status": "DISAGREEMENT",
                "checks": [{"method": "numeric quadrature", "agrees": False, "detail": "0.98"}]}

    monkeypatch.setattr(mathematics, "run_helper", disagreeing)
    result = asyncio.run(MathLabTool().run({"operation": "integral", "args": {"expression": "x"}}, context))
    assert result.ok and "DISAGREES" in result.output and "do NOT present this result as verified" in result.output

    async def with_file(context, operation, args, timeout_s=None, readable=None):
        path = context.workspace / "outputs" / "graph.png"
        return {"ok": True, "result": {"file": str(path)}, "status": "verified", "files": [str(path)],
                "checks": [{"method": "mpmath", "agrees": True, "detail": ""}]}

    monkeypatch.setattr(mathematics, "run_helper", with_file)
    figure = asyncio.run(MathFigureTool().run({"operation": "plot_function", "args": {"expression": "x"}}, context))
    assert figure.ok and figure.files and figure.files[0].name == "graph.png"


def test_shared_compute_api_reports_missing_libraries_and_timeouts(services, monkeypatch):
    import engine.domains.science.mathematics as mathematics

    context, _events = _context(services)

    async def missing(context, operation, args, timeout_s=None, readable=None):
        return {"ok": False, "missing": "sympy", "error": "No module named 'sympy'"}

    monkeypatch.setattr(mathematics, "run_helper", missing)
    text, files, ok = asyncio.run(mathematics.compute(context, "integral", {"expression": "x"}))
    assert not ok and "SymPy is not installed: ask the user" in text and "pip install sympy" in text

    async def slow(context, operation, args, timeout_s=None, readable=None):
        raise mathematics.MathematicsError("the computation took longer than 180 s (mathematics.timeout_s)")

    monkeypatch.setattr(mathematics, "run_helper", slow)
    text, files, ok = asyncio.run(mathematics.compute(context, "integral", {"expression": "x"}))
    assert not ok and "mathematics.timeout_s" in text


# --------------------------------------------------------------------------- #
# Dependencies, external CAS, formula reading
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
    assert not dependencies.applies(by_key["macaulay2"], "windows") and dependencies.applies(by_key["macaulay2"], "macos")
    assert not dependencies.applies(by_key["dolfinx"], "windows")
    assert "winget install GNU.Octave" in dependencies.missing_message(by_key["octave"], "windows")
    assert "sudo apt install pari-gp" in dependencies.missing_message(by_key["pari"], "linux")
    assert "brew install gap" in dependencies.missing_message(by_key["gap"], "macos")


def test_cas_picks_the_best_installed_program_per_os(monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.science.mathematics import cas

    assert cas.candidates("commutative_algebra", "windows") == ("singular",)
    assert cas.candidates("commutative_algebra", "linux")[0] == "macaulay2"
    found = {"Singular": "/usr/bin/Singular"}
    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: next((found[t] for t in target.split("|")
                                                                       if t in found), ""))
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")
    monkeypatch.setattr(dependencies, "current_os", lambda: "linux")
    try:
        program, executable, problem = cas.choose("commutative_algebra", _agent(), None)
        assert program.key == "singular" and executable == "/usr/bin/Singular" and problem == ""
        assert program.argv(executable, Path("/tmp/s.sing"))[:2] == ["/usr/bin/Singular", "-q"]
        program, executable, problem = cas.choose("groups", _agent(), None)
        assert program is None and "GAP is not installed: ask the user" in problem and "sudo apt install gap" in problem
    finally:
        dependencies.clear_cache()
    with pytest.raises(KeyError):
        cas.candidates("astrology", "linux")


def test_cas_tool_refuses_without_running_anything(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.science.mathematics import cas
    from engine.domains.science.mathematics.tools import MathCasTool

    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")
    ran = []

    async def never(*args, **kwargs):
        ran.append(args)
        raise AssertionError("no program may run when it is missing")

    monkeypatch.setattr(cas, "run_code", never)
    context, _events = _context(services)
    try:
        missing = asyncio.run(MathCasTool().run({"program": "number_theory", "code": "factor(2^64+1)"}, context))
        unknown = asyncio.run(MathCasTool().run({"program": "astrology", "code": "x"}, context))
    finally:
        dependencies.clear_cache()
    assert not missing.ok and "PARI/GP is not installed: ask the user" in missing.output
    assert not unknown.ok and "unknown program or area" in unknown.output
    assert not ran
    assert MathCasTool().read_only is False                     # executes model-written code: never "auto"


def test_cas_tool_reports_the_program_used(services, monkeypatch):
    from engine.domains.science.mathematics import cas
    from engine.domains.science.mathematics.tools import MathCasTool

    monkeypatch.setattr(cas, "choose", lambda choice, agent, settings: (cas.PROGRAMS["pari"], "/usr/bin/gp", ""))

    async def fake_run(context, program, executable, code, timeout_s=None):
        assert code == "factor(2^64+1)"
        return 0, "[274177 1; 67280421310721 1]", False

    monkeypatch.setattr(cas, "run_code", fake_run)
    context, _events = _context(services)
    result = asyncio.run(MathCasTool().run({"program": "number_theory", "code": "factor(2^64+1)"}, context))
    assert result.ok and "PARI/GP (/usr/bin/gp)" in result.output and "274177" in result.output


def test_missing_optional_libraries_are_named(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.science.mathematics.tools import MathLabTool, MathReadFormulaTool

    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset(
        n for n in names if n not in ("z3", "pix2tex")))
    context, _events = _context(services)
    image = context.workspace / "formula.png"
    image.parent.mkdir(parents=True, exist_ok=True)
    image.write_bytes(b"\x89PNG")
    try:
        smt = asyncio.run(MathLabTool().run({"operation": "smt", "args": {"smtlib": "(check-sat)"}}, context))
        ocr = asyncio.run(MathReadFormulaTool().run({"image": str(image)}, context))
    finally:
        dependencies.clear_cache()
    assert not smt.ok and "Z3 (z3-solver) is not installed: ask the user" in smt.output and "z3-solver" in smt.output
    assert not ocr.ok and "pix2tex" in ocr.output and "is not installed" in ocr.output


def test_a_malformed_formula_reader_answer_is_a_tool_error(services, monkeypatch):
    from types import SimpleNamespace

    from engine.domains.framework import dependencies
    from engine.sandbox import core as sandbox
    from engine.domains.science.mathematics.tools import MathReadFormulaTool

    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset(names))

    async def fake_run(*args, **kwargs):
        return SimpleNamespace(code=1, output="CARLEGID_MATHOCR_RESULT {not json")

    monkeypatch.setattr(sandbox.runner, "run_sandboxed", fake_run)
    context, _events = _context(services)
    image = context.workspace / "formula.png"
    image.parent.mkdir(parents=True, exist_ok=True)
    image.write_bytes(b"\x89PNG")
    try:
        ocr = asyncio.run(MathReadFormulaTool().run({"image": str(image)}, context))
    finally:
        dependencies.clear_cache()
    assert not ocr.ok and "could not run" in ocr.output


def test_existing_math_tool_stays_in_the_main_loop(services):
    from engine.tools.framework.registry import ToolRegistry
    from tests.unit.formats.health.test_medsignals_tool import selected

    names = [t.name for t in selected(ToolRegistry(), "risolvi l'equazione x^2 - 4 = 0")]
    assert "math" in names and not any(n.startswith("math_") for n in names)
    assert services.tools.get("math") is not None and services.tools.get("math").keyword_only is False
    assert services.tools.get("math_lab") is None                   # agent-only tools stay out of the main loop


def test_settings_defaults(services):
    from engine.core.settings import MathematicsSettings

    defaults = MathematicsSettings()
    assert defaults.timeout_s == 180 and defaults.cas_timeout_s == 300 and defaults.digits == 15 and defaults.seed == 0
    assert services.settings.mathematics.timeout_s > 0
