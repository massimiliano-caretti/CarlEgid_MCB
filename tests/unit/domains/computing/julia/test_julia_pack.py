"""
The Julia language pack of the coding turns (engine/coding/language_packs) and the Julia adapters of the coding
machinery (run_tests / verification, LanguageServer.jl), all mocked: no Julia process, no model.

  - the pack is decided once per chat (sticky), again only when the chat's project changes; julia.pack off = none;
  - its tools join the coding turns (never without computer access); its note says what is installed here;
  - ChatRunner, multi-turn: a non-Julia project's coding turn is byte-identical to a CarlEgid without packs; a Julia
    project's turns carry the Julia tools in every request (same schemas), the note once per chat;
  - run_tests on a Julia project: Pkg.test planned, results per testset; a missing julia is explained;
  - LanguageServer.jl is used only when the package is in the user's default environment.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, new_chat, setup, stable, this_turn
from tests.unit.domains.framework.test_framework_on_demand import _requests, _turn
from tests.unit.domains.computing.julia.test_julia_engine import FAILING_RUN
from tests.unit.agents.chat.test_workflow_examples import call

JULIA_TOOLS = {"julia_session", "julia_pkg", "julia_check", "julia_perf"}


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch):
    from engine.coding import language_packs
    from engine.domains.computing.julia import runtime

    monkeypatch.setattr(runtime, "find_julia", lambda settings=None: "")
    monkeypatch.setattr(runtime, "julia_version", lambda executable: (1, 12, 6) if executable else None)
    language_packs._chats.clear()
    yield
    language_packs._chats.clear()


def _fake_julia(monkeypatch, tmp_path):
    from engine.domains.computing.julia import runtime

    executable = tmp_path / "jl" / "bin" / "julia"
    executable.parent.mkdir(parents=True, exist_ok=True)
    executable.write_text("#!/bin/sh\nexit 0\n")
    executable.chmod(0o755)
    monkeypatch.setattr(runtime, "find_julia", lambda settings=None: str(executable))
    return executable


def _julia_project(root: Path) -> Path:
    (root / "src").mkdir(parents=True)
    (root / "test").mkdir()
    (root / "Project.toml").write_text('name = "Calc"\nuuid = "3f1c2c0e-6b8a-4d6e-9a59-2d0b3c1e7a11"\n'
                                       'version = "0.1.0"\n[deps]\nCSV = "336ed68f-0bac-5ca0-87d4-7b16caf5d00b"\n')
    (root / "src" / "Calc.jl").write_text("module Calc\nadd(a, b) = a - b\nend\n")
    (root / "test" / "runtests.jl").write_text("using Calc, Test\n@testset \"add\" begin\n"
                                               "@test Calc.add(1, 2) == 3\nend\n")
    return root


def _services(settings_pack=True):
    tools = {name: SimpleNamespace(name=name, group="code") for name in JULIA_TOOLS}
    return SimpleNamespace(settings=SimpleNamespace(julia=SimpleNamespace(pack=settings_pack, threads="auto")),
                           tools=SimpleNamespace(get=tools.get))


# --------------------------------------------------------------------------- #
# The pack
# --------------------------------------------------------------------------- #

def test_pack_decided_once_per_chat(tmp_path, monkeypatch):
    from engine.coding import language_packs

    julia = _julia_project(tmp_path / "Calc")
    python = tmp_path / "py"
    python.mkdir()
    (python / "calc.py").write_text("x = 1\n")
    services = _services()
    decisions = []
    original = language_packs.decide

    def counting(root, settings):
        decisions.append(Path(root).name)
        return original(root, settings)

    monkeypatch.setattr(language_packs, "decide", counting)
    assert asyncio.run(language_packs.for_chat(services, "c1", julia)).name == "julia"
    assert asyncio.run(language_packs.for_chat(services, "c1", julia)).name == "julia"
    assert decisions == ["Calc"]                                               # sticky: decided once
    # another project: decided again (a Python project gets the Python pack, never the Julia one)
    assert asyncio.run(language_packs.for_chat(services, "c1", python)).name == "python"
    assert asyncio.run(language_packs.for_chat(services, "c2", python)).name == "python"
    assert asyncio.run(language_packs.for_chat(services, "c3", None)) is None
    assert decisions == ["Calc", "py", "py"]
    assert asyncio.run(language_packs.for_chat(_services(False), "c4", julia)) is None   # julia.pack off
    language_packs.forget("c1")
    assert "c1" not in language_packs._chats


def test_pack_tools_added_once_and_only_with_computer_access():
    from engine.coding import language_packs
    from engine.coding.language_packs.julia import PACK

    services = _services()
    base = [SimpleNamespace(name="read_file", group="files"), SimpleNamespace(name="julia_pkg", group="code")]
    names = [t.name for t in language_packs.with_pack_tools(services, base, PACK, True)]
    assert names == ["read_file", "julia_pkg", "julia_session", "julia_check", "julia_perf"]
    assert language_packs.with_pack_tools(services, base, PACK, False) == base
    assert language_packs.with_pack_tools(services, base, None, True) is base


def test_note_says_what_is_installed(tmp_path, monkeypatch):
    from engine.coding.language_packs.julia import NOTE_TITLE, note

    root = _julia_project(tmp_path / "Calc")
    settings = SimpleNamespace(julia=SimpleNamespace(threads="auto"))
    without = note(root, settings)
    assert without.startswith(NOTE_TITLE) and "Julia is not installed on this computer" in without
    executable = _fake_julia(monkeypatch, tmp_path)
    depot = tmp_path / "depot"
    (depot / "environments" / "v1.12").mkdir(parents=True)
    (depot / "environments" / "v1.12" / "Project.toml").write_text(
        '[deps]\nRevise = "295af30f-e4ad-537b-8983-00126c2a3abe"\n')
    monkeypatch.setenv("JULIA_DEPOT_PATH", str(depot))
    text = note(root, settings)
    assert f"- Julia 1.12.6 ({executable}, threads auto)." in text
    assert "project Calc 0.1.0 (package); 1 dependencies; no Manifest" in text and "tests: test/runtests.jl" in text
    assert "No [compat] bound for: CSV" in text and "julia_session (ONE persistent process" in text
    assert "Not installed here: BenchmarkTools, JET, JuliaFormatter, Aqua, TestItemRunner, LanguageServer" in text
    assert "never estimated" in text and len(text.splitlines()) <= 10


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _no_packs(monkeypatch):
    """A CarlEgid without language packs: what every non-Julia turn must still look like."""
    from engine.coding import language_packs

    async def none(*args, **kwargs):
        return None

    monkeypatch.setattr(language_packs, "for_chat", none)


def test_non_julia_project_turn_byte_identical(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    services.settings.python.pack = False          # the Python pack's own byte-identity: test_pythonpack_I150_pack.py
    _fake_julia(monkeypatch, tmp_path)
    request = "Fix the bug in calc.py: average() crashes on an empty list"
    with_packs = new_chat(services, project)
    _turn(runner, fake, with_packs, request)
    packed = first_request(seen, 0)
    start = len(seen)
    with monkeypatch.context() as patch:
        _no_packs(patch)
        without = new_chat(services, project)
        _turn(runner, fake, without, request)
    plain = first_request(seen, start)
    ids = (with_packs["id"], without["id"])
    assert packed["schemas"] == plain["schemas"] and not JULIA_TOOLS & set(packed["tools"])
    assert stable(json.dumps(packed["messages"], ensure_ascii=False), *ids) == \
        stable(json.dumps(plain["messages"], ensure_ascii=False), *ids)
    assert "Julia" not in json.dumps(packed["messages"], ensure_ascii=False)


def test_julia_project_turns_get_the_tools_and_the_note_once(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    # A context with room for both turns: at 8k the length of the temporary folder's path (in the prompt) decides
    # whether turn 1 is archived before turn 2, and with it whether the note is still in the window
    small_model = services.models.get

    async def roomy_model(name):
        model = await small_model(name)
        return replace(model, context_length=32768) if model is not None else None

    async def roomy_options(*args, **kwargs):
        return {"num_ctx": 32768}

    services.models.get = roomy_model
    services.memory_planner.options_for = roomy_options
    _fake_julia(monkeypatch, tmp_path)
    julia = _julia_project(tmp_path / "Calc")
    chat = new_chat(services, julia)
    _turn(runner, fake, chat, "Fix the bug in src/Calc.jl: add() returns a - b instead of a + b",
          scripts=[call("read_file", path="src/Calc.jl"), {"message": {"content": "Fixed."}, "done": True}])
    first_turn = _requests(seen, 0)
    assert len(first_turn) >= 2 and all(JULIA_TOOLS <= set(r["tools"]) for r in first_turn)
    assert len({r["schemas"] for r in first_turn}) == 1                          # fixed for the whole turn
    whole = json.dumps(first_turn[0]["messages"], ensure_ascii=False)
    assert "## Julia project (Julia language pack)" in whole and "project Calc 0.1.0 (package)" in whole
    assert "## Julia project" not in first_turn[0]["messages"][0]["content"]       # never in the stable prompt
    start = len(seen)
    _turn(runner, fake, chat, "Now add a test for add() with negative numbers in test/runtests.jl")
    second = first_request(seen, start)
    assert second["tools"] == first_turn[0]["tools"]                            # sticky tool list
    # the note once per chat (like the environment facts): the second turn does not get it again (turn 1 keeps it,
    # byte-identical, in its own message)
    whole2 = json.dumps(second["messages"], ensure_ascii=False)
    assert whole2.count("## Julia project (Julia language pack)") == 1
    assert "## Julia project (Julia language pack)" not in json.dumps(
        this_turn(second["messages"], "Now add a test for add() with negative numbers"), ensure_ascii=False)

    services.settings.julia.pack = False                                       # off: Julia projects as before
    start = len(seen)
    off_chat = new_chat(services, julia)
    _turn(runner, fake, off_chat, "Fix the bug in src/Calc.jl: add() returns a - b instead of a + b")
    off = first_request(seen, start)
    assert not JULIA_TOOLS & set(off["tools"]) and "Julia language pack" not in json.dumps(off["messages"])


# --------------------------------------------------------------------------- #
# run_tests / verification and the language server
# --------------------------------------------------------------------------- #

def test_run_tests_plans_pkg_test_and_parses_testsets(tmp_path, monkeypatch):
    from engine.coding.strategies.test_runner import NoTests, plan_tests
    from engine.coding.verification import build_adapters as adapters
    from engine.coding.verification.frameworks import parse_outcome

    root = _julia_project(tmp_path / "Calc")
    why = NoTests()
    assert plan_tests(root, "", "python", tmp_path / "out" / "junit.xml", why) is None
    assert "julia is not installed" in why.reason
    executable = _fake_julia(monkeypatch, tmp_path)
    plan = plan_tests(root, "", "python", tmp_path / "out" / "junit.xml", NoTests())
    assert plan.framework == "julia" and plan.command[:5] == [str(executable), "--startup-file=no",
                                                             "--history-file=no", "--color=no", f"--project={root}"]
    assert plan.command[-1].endswith("using Pkg; Pkg.test()") and "JULIA_DEPOT_PATH" in plan.command[-1]
    outcome = parse_outcome(plan.adapter, 1, FAILING_RUN, None, root)
    assert outcome.statuses == {"test/runtests.jl::Calc/add": "failed", "test/runtests.jl::Calc/errors": "error"}
    assert outcome.counts == {"passed": 2, "failed": 1, "errors": 1, "skipped": 1}
    assert adapters.is_adapter_test_file("julia", "test/runtests.jl")
    assert not adapters.is_adapter_test_file("julia", "src/Calc.jl")
    files, packages, full, _ = adapters.adapter_selection(root, ["src/Calc.jl"], plan.adapter)
    assert full and not files                                                   # the whole suite runs


def test_python_project_tests_unchanged(tmp_path, monkeypatch):
    from engine.coding.strategies.test_runner import NoTests, plan_tests

    _fake_julia(monkeypatch, tmp_path)
    root = tmp_path / "py"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_x.py").write_text("def test_x():\n    assert True\n")
    plan = plan_tests(root, "", "python", tmp_path / "junit.xml", NoTests())
    assert plan.framework == "pytest"


def test_language_server_only_with_the_package(tmp_path, monkeypatch):
    from engine.coding.lsp.servers import find_server, language_for_path, language_id

    assert language_for_path("src/Calc.jl") == "julia" and language_id("a.jl") == "julia"
    assert find_server("julia") is None                                        # no Julia
    executable = _fake_julia(monkeypatch, tmp_path)
    depot = tmp_path / "depot"
    (depot / "environments" / "v1.12").mkdir(parents=True)
    monkeypatch.setenv("JULIA_DEPOT_PATH", str(depot))
    monkeypatch.setattr("engine.coding.lsp.servers.find_executable", lambda *a, **k: None)
    assert find_server("julia") is None                                        # Julia, but no LanguageServer
    (depot / "environments" / "v1.12" / "Project.toml").write_text(
        '[deps]\nLanguageServer = "2b0e0bc5-e4fd-59b4-8912-456d1b03d8d7"\n')
    spec, argv = find_server("julia")
    assert spec.name == "LanguageServer.jl" and argv[0] == str(executable) and argv[-1].endswith("runserver()")
