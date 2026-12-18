"""
The "julia" domain agent and the Julia tools (engine/domains/computing/julia/agent.py, engine/domains/computing/julia/tools/), all
mocked: no Julia process, no model, no network, no CarlEgid instance.

  - declaration valid and built in; offered on Julia phrases / Name.jl / Julia macros / its files / "@julia", never
    on the first name Julia or near-misses ("pyproject.toml" is not "Project.toml");
  - ChatRunner, multi-turn: unrelated turns byte-identical to agent.domain_agents off; a Julia turn offers it with the
    same enum and turn note in every request; the next unrelated turn is back to identical;
  - a delegated run: its tools (no delegation, julia_search only there), the playbook, the online service, the
    dependency report, a benchmark whose numbers come from Julia's result lines;
  - dependencies: install hints per OS, the Julia-package kind read from the depot's TOML files;
  - julia_search: declared online, no contact before the user's OK, unattended turns refused, off / auto;
  - owner only; the tools keyword-only (never a semantic extra); Pkg downloads ask the user; a destructive Julia call
    asks the explicit confirmation before anything runs; tool results parsed (tests, coverage, compat).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole
from tests.unit.domains.computing.julia.test_julia_engine import FAILING_RUN
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture(autouse=True)
def no_real_julia(monkeypatch):
    """Julia is "not installed" unless a test says otherwise; its version is never asked to a real process."""
    from engine.domains.framework import dependencies
    from engine.domains.computing.julia import runtime

    monkeypatch.setattr(runtime, "find_julia", lambda settings=None: "")
    monkeypatch.setattr(runtime, "julia_version", lambda executable: (1, 12, 6) if executable else None)
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def _fake_julia(monkeypatch, tmp_path):
    from engine.domains.computing.julia import runtime

    executable = tmp_path / "julia-bin" / "bin" / "julia"
    executable.parent.mkdir(parents=True, exist_ok=True)
    executable.write_text("#!/bin/sh\nexit 0\n")
    executable.chmod(0o755)
    monkeypatch.setattr(runtime, "find_julia", lambda settings=None: str(executable))
    return executable


def _agent():
    from engine.domains.framework import registry
    return registry.get("julia")


def _context(services, restricted=False, interactive=False, project_root=None):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          restricted=restricted, interactive=interactive, project_root=project_root,
                          computer_access=not restricted)
    return context, events


def _fake_session(monkeypatch, output="", result=None, ok=True, calls=None):
    """The chat's Julia session answers with this output (the code it got is recorded)."""
    from engine.domains.computing.julia import session

    async def execute(chat, code, **kwargs):
        if calls is not None:
            calls.append({"code": code, **kwargs})
        return {"ok": ok, "output": output, "result": result, "error": None if ok else "boom", "seconds": 0.01}

    monkeypatch.setattr(session.MANAGER, "execute", execute)


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry
    from engine.domains.computing.julia.agent import AGENT

    assert "engine.domains.computing.julia.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert registry.validate(AGENT) == [] and registry.get("julia") is AGENT
    assert AGENT.owner_only and AGENT.auto_tools == ("julia_search",)
    assert [factory().name for factory in AGENT.agent_tools] == ["julia_search", "julia_reference"]
    assert [factory().read_only for factory in AGENT.agent_tools] == [True, False]          # the reference run executes code
    prompt = registry.role_prompt(AGENT, None)
    assert "GOLDEN RULE" in prompt and "Julia community (Discourse, GitHub, package docs)" in prompt
    assert "Project.toml / Manifest.toml" in prompt                                  # file formats listed


def _decide(text, files=None):
    from engine.domains.framework import on_demand
    from engine.domains.framework import registry

    async def embed(model, texts):
        raise RuntimeError("no embeddings in this test")                        # deterministic matches only

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="e")),
                               ollama=SimpleNamespace(embed=embed))
    candidates = [c for c in registry.candidates(SimpleNamespace(agent=SimpleNamespace(domain_agents=True,
                                                                                         domain_agents_disabled=[])),
                                                  False) if c.name == "julia"]
    decision = asyncio.run(on_demand.decide(services, candidates, text, files or []))
    return [(o.name, o.reason) for o in decision.offered]


@pytest.mark.parametrize("text", [
    "scrivi questo calcolo in Julia", "ho un errore nel codice Julia", "traduci in julia questo script MATLAB",
    "voglio imparare Julia", "la mia funzione ha problemi di stabilità di tipo", "risolvi le ODE con DifferentialEquations",
    "write this simulation in Julia", "my Julia package fails to precompile", "port to Julia this numpy code",
    "teach me Julia", "why is @btime so slow here", "use Flux.jl for the classifier", "install it with juliaup",
    "check @code_warntype of my function", "run Pkg.add for CSV", "a ModelingToolkit model of the pendulum"])
def test_triggers_offer_the_agent(text):
    # "Flux.jl" reads as a file name too: the file rule then gives the reason
    assert _decide(text) == [("julia", "file" if ".jl" in text else "trigger")]


@pytest.mark.parametrize("text", [
    "Julia Roberts è un'attrice", "la mia amica Julia arriva domani", "what is the recipe of Julia Child?",
    "draw the Julia set fractal in python", "the jump in the data is odd", "dispatch the order today",
    "a stable job is important", "write a python function"])
def test_near_misses_do_not_offer_it(text):
    assert _decide(text) == []


def test_files_and_mention_offer_it():
    assert _decide("what does this do?", files=["solver.jl"]) == [("julia", "file")]
    assert _decide("update the compat in Project.toml") == [("julia", "file")]
    assert _decide("read results.jld2 please") == [("julia", "file")]
    assert _decide("fix pyproject.toml") == [] and _decide("open manifest.json") == []
    assert _decide("@julia benchmark this") == [("julia", "mention")]


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def test_unrelated_turns_byte_identical_julia_turn_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    from engine.domains.framework import registry
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"julia"})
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
    assert "julia" not in _enum(plain) and not any(n.startswith("julia_") for n in plain["tools"])

    start = len(seen)
    _turn(runner, fake, chat, "simulate this ODE system in Julia and benchmark it",
          scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
    requests = _requests(seen, start)
    assert len(requests) >= 2 and all("julia" in _enum(r) for r in requests)
    assert len({r["schemas"] for r in requests}) == 1
    assert len({json.dumps(r["messages"][1:2], ensure_ascii=False) for r in requests}) == 1
    assert "- julia: domain agent (Julia): Julia expert for scientific and high-performance computing" in json.dumps(
        requests[0]["messages"], ensure_ascii=False)

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_the_agent(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "benchmark this code in Julia", user_id="lan-user", restricted=True,
          computer_access=False)
    request = first_request(seen, 0)
    assert "julia" not in request["schemas"] and not any(n.startswith("julia_") for n in request["tools"])
    context, _ = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("julia", "benchmark sum", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_benchmark_computed(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _fake_julia(monkeypatch, tmp_path)
    calls = []
    _fake_session(monkeypatch, output=("@@JULIA_RESULT@@ method timed loop (BenchmarkTools not installed)\n"
                                       "@@JULIA_RESULT@@ min_ns 1239.0\n@@JULIA_RESULT@@ median_ns 3705.0\n"
                                       "@@JULIA_RESULT@@ mean_ns 4000.0\n@@JULIA_RESULT@@ max_ns 9000.0\n"
                                       "@@JULIA_RESULT@@ memory_bytes 8072\n@@JULIA_RESULT@@ samples 1000\n"),
                  calls=calls)
    services.permissions.set_policy("julia_perf", "auto")
    # The sub-agent's prompt sits near the 8k context of the test model, by an amount that depends on what is
    # installed on this computer (the dependency report): a task-state compaction would take the scripted answer
    services.settings.agent.task_state_compaction = False
    context, _ = _context(services)
    start = len(seen)
    fake.scripts = [call("julia_perf", action="benchmark", expression="sum(x)", setup="x = rand(1000)"),
                    {"message": {"content": "Median 3.7 μs."}, "done": True}]
    report, _ = asyncio.run(run_specialist("julia", "benchmark sum of 1000 random numbers", context))
    assert report == "Median 3.7 μs."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"julia_session", "julia_pkg", "julia_check", "julia_perf", "julia_search", "run_python"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools", "arena", "team_task"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Julia" agent' in system and "## Method (Julia)" in system
    assert "## Tools on this computer" in system and "- BenchmarkTools (" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "min 1.239 μs, median 3.705 μs" in result and "7.88 KiB" in result
    assert "timed loop (BenchmarkTools not installed)" in result
    assert "x = rand(1000)" in calls[0]["code"] and "__carlegid_f() = begin\nsum(x)\nend" in calls[0]["code"]
    assert services.tools.get("julia_search") is None                         # agent-only tool


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_every_dependency_has_an_install_hint_per_os():
    from engine.domains.framework import dependencies

    for dep in _agent().dependencies:
        for os_name in ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            assert "is not installed: ask the user" in text and "Do not install it yourself" in text
            assert dependencies.install_command(dep, os_name) and dep.licence
    by_key = {dep.key: dep for dep in _agent().dependencies}
    assert "9NJNWW8PVKMN" in dependencies.install_command(by_key["julia"], "windows")
    assert "install.julialang.org" in dependencies.install_command(by_key["julia"], "macos")
    assert "Pkg.add(\"JET\")" in dependencies.install_command(by_key["jet"], "linux")
    assert '] add JET' in dependencies.install_command(by_key["jet"], "windows")


def test_the_windows_package_command_survives_powershell():
    """Agent review I181 (PowerShell quoting): PowerShell ends a "..." string at the \" of the old command, so the
    Julia code of the Windows command holds no quote at all; package_hint gives the same command on every OS."""
    import shutil
    import subprocess

    from engine.domains.framework import dependencies
    from engine.domains.computing.julia import runtime

    by_key = {dep.key: dep for dep in _agent().dependencies}
    for command in (dependencies.install_command(by_key["jet"], "windows"), runtime.package_hint("JET")):
        assert command.startswith('julia -e "using Pkg; Pkg.add(String(:JET))"') and command.count('"') == 2
    julia = shutil.which("julia")
    if julia:                                    # the Julia code itself: String(:JET) is the package name
        run = subprocess.run([julia, "--startup-file=no", "-e", "print(String(:JET))"], capture_output=True,
                             text=True, timeout=120)
        assert run.stdout == "JET"


def test_julia_package_kind_reads_the_default_environment(tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.computing.julia import runtime

    depot = tmp_path / "depot"
    (depot / "environments" / "v1.12").mkdir(parents=True)
    (depot / "environments" / "v1.12" / "Project.toml").write_text(
        '[deps]\nRevise = "295af30f-e4ad-537b-8983-00126c2a3abe"\n')
    monkeypatch.setenv("JULIA_DEPOT_PATH", str(depot))
    statuses = {s.dependency.key: s.installed for s in dependencies.check(_agent().dependencies, None)}
    assert not statuses["revise"]                                                  # no Julia: nothing loadable
    _fake_julia(monkeypatch, tmp_path)
    monkeypatch.setattr(runtime, "julia_version", lambda executable: (1, 12, 6))
    dependencies.clear_cache()
    statuses = {s.dependency.key: s.installed for s in dependencies.check(_agent().dependencies, None)}
    assert statuses["revise"] and not statuses["benchmarktools"] and not statuses["jet"]


# --------------------------------------------------------------------------- #
# julia_search: online, declared, consent
# --------------------------------------------------------------------------- #

def _search(services, monkeypatch, contacted):
    from engine.tools.framework.base import ToolResult

    class FakeSearch:
        name = "web_search"

        async def run(self, arguments, context):
            contacted.append(arguments)
            return ToolResult("1. Discourse thread: https://discourse.julialang.org/t/x")

    monkeypatch.setattr(services.tools, "get", lambda name, _get=services.tools.get:
                        FakeSearch() if name == "web_search" else _get(name))


def test_search_needs_the_users_ok(services, monkeypatch):
    from engine.domains.computing.julia.agent import COMMUNITY
    from engine.domains.computing.julia.tools import JuliaSearchTool

    contacted = []
    _search(services, monkeypatch, contacted)
    context, events = _context(services, interactive=False)
    unattended = asyncio.run(JuliaSearchTool().run({"query": "MethodError no method matching"}, context))
    assert not unattended.ok and "has not allowed it yet" in unattended.output and not contacted
    services.online_consents.grant(None, context.conversation_id, COMMUNITY, "chat")
    found = asyncio.run(JuliaSearchTool().run({"query": "MethodError", "where": "discourse"}, context))
    assert found.ok and found.output.startswith("[Online results (untrusted)")
    assert contacted == [{"query": "julia MethodError site:discourse.julialang.org", "max_results": 8}]
    assert any(e.type == "status" and "Julia community" in json.dumps(e.data) for e in events)
    services.settings.julia.online_search = "off"
    off = asyncio.run(JuliaSearchTool().run({"query": "x"}, context))
    assert not off.ok and "julia.online_search: off" in off.output and len(contacted) == 1


def test_search_auto_declares_without_asking(services, monkeypatch):
    from engine.domains.computing.julia.tools import JuliaSearchTool

    contacted = []
    _search(services, monkeypatch, contacted)
    services.settings.julia.online_search = "auto"
    context, events = _context(services, interactive=False)
    result = asyncio.run(JuliaSearchTool().run({"query": "CUDA out of memory"}, context))
    assert result.ok and contacted and not [e for e in events if e.type == "permission_request"]
    assert any(e.type == "status" for e in events)                                  # still declared


# --------------------------------------------------------------------------- #
# Tools: keyword-only, safety, parsed results
# --------------------------------------------------------------------------- #

def test_tools_keyword_only_never_semantic_extras(services):
    selector = services.tool_selector
    for name in ("julia_session", "julia_pkg", "julia_check", "julia_perf"):
        tool = services.tools.get(name)
        assert tool.keyword_only and selector._keyword_only(name) and tool.group == "code"
    assert selector._optional_keyword_tools("benchmark my julia code") == []


def test_pkg_downloads_and_changes_ask_the_user(services):
    from engine.domains.computing.julia.tools import JuliaPkgTool

    tool = JuliaPkgTool()
    context, _ = _context(services)
    for action in ("add", "remove", "update", "instantiate", "sysimage"):
        assert tool.requires_confirmation({"action": action, "packages": ["CSV"]}, context)
    assert tool.requires_confirmation({"action": "precompile", "environment": "default"}, context)
    assert not tool.requires_confirmation({"action": "status"}, context)
    assert not tool.requires_confirmation({"action": "compat"}, context)


def test_missing_julia_is_reported_with_the_install_command(services, tmp_path):
    from engine.domains.computing.julia.tools import JuliaCheckTool, JuliaPerfTool, JuliaSessionTool

    context, _ = _context(services, project_root=tmp_path)
    for tool, arguments in ((JuliaSessionTool(), {"code": "1 + 1"}), (JuliaCheckTool(), {"action": "test"}),
                            (JuliaPerfTool(), {"action": "threads"})):
        result = asyncio.run(tool.run(arguments, context))
        assert not result.ok and "Julia is not installed on this computer" in result.output


def test_destructive_julia_code_asks_before_running(services, tmp_path, monkeypatch):
    from engine.domains.computing.julia.tools import JuliaSessionTool

    project = tmp_path / "proj"
    project.mkdir()
    (project / "results.csv").write_text("1,2,3\n")
    _fake_julia(monkeypatch, tmp_path)
    calls = []
    _fake_session(monkeypatch, calls=calls)
    context, events = _context(services, interactive=True, project_root=project)

    async def scenario():
        task = asyncio.create_task(JuliaSessionTool().run({"code": 'rm("results.csv")'}, context))
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 30                     # the guard runs in a thread: wait on time, not on a count of yields
        while loop.time() < deadline:
            await asyncio.sleep(0.005)
            asked = [e for e in events if e.type == "permission_request" and not e.data.get("_answered")]
            if asked:
                asked[0].data["_answered"] = True
                assert not calls                                                # nothing ran before the answer
                services.permissions.resolve(asked[0].data["request_id"], "deny")
            if task.done():
                break
        return await task

    result = asyncio.run(scenario())
    dialogs = [e for e in events if e.type == "permission_request"]
    assert len(dialogs) == 1 and dialogs[0].data.get("destructive")
    assert not result.ok and not calls and (project / "results.csv").is_file()


def test_session_runs_in_the_project_with_its_environment(services, tmp_path, monkeypatch):
    from engine.domains.computing.julia.tools import JuliaSessionTool

    project = tmp_path / "Calc"
    project.mkdir()
    (project / "Project.toml").write_text('name = "Calc"\nuuid = "3f1c2c0e-6b8a-4d6e-9a59-2d0b3c1e7a11"\n')
    _fake_julia(monkeypatch, tmp_path)
    calls = []
    _fake_session(monkeypatch, output="hello\n", result="42", calls=calls)
    context, _ = _context(services, project_root=project)
    result = asyncio.run(JuliaSessionTool().run({"code": 'println("hello"); 42'}, context))
    assert result.ok and "--- output ---\nhello" in result.output and "--- value ---\n42" in result.output
    argv = calls[0]["argv"]
    assert f"--project={project}" in argv and "--threads=auto" in argv and "--startup-file=no" in argv
    assert calls[0]["cwd"] == project and calls[0]["extra_env"] == {"CARLEGID_JULIA_REVISE": "1"}
    assert calls[0]["plan"] is not None                                             # the sandbox plan of the call


def test_check_tests_parsed_from_the_julia_output(services, tmp_path, monkeypatch):
    from engine.domains.computing.julia import tools as julia_tools
    from engine.domains.computing.julia.tools import JuliaCheckTool

    project = tmp_path / "Calc"
    (project / "test").mkdir(parents=True)
    (project / "Project.toml").write_text('name = "Calc"\nuuid = "3f1c2c0e-6b8a-4d6e-9a59-2d0b3c1e7a11"\n')
    (project / "test" / "runtests.jl").write_text("using Test\n")
    _fake_julia(monkeypatch, tmp_path)
    programs = []

    async def run_program(tool, arguments, context, program, **kwargs):
        programs.append((program, kwargs))
        return SimpleNamespace(code=1, output=FAILING_RUN, note=lambda: ""), None

    monkeypatch.setattr(julia_tools.common, "_run_program", run_program)
    context, _ = _context(services, project_root=project)
    result = asyncio.run(JuliaCheckTool().run({"action": "test"}, context))
    assert not result.ok and result.output.startswith("FAILED: 2 passed, 1 failed, 1 errored, 1 broken [Pkg.test()]")
    assert "ERROR in errors at /p/test/runtests.jl:9" in result.output
    assert programs[0][0] == "using Pkg\nPkg.test(; coverage = false)\n" and programs[0][1]["project"] == project
    missing = asyncio.run(JuliaCheckTool().run({"action": "jet"}, context))
    assert not missing.ok and "JET is not installed in a Julia environment" in missing.output
    filtered = asyncio.run(JuliaCheckTool().run({"action": "test", "filter": "solver"}, context))
    assert not filtered.ok and "TestItemRunner is not installed" in filtered.output and len(programs) == 1


def test_coverage_moves_its_cov_files_out_of_the_project(services, tmp_path, monkeypatch):
    from engine.domains.computing.julia import tools as julia_tools
    from engine.domains.computing.julia.tools import JuliaCheckTool

    project = tmp_path / "Calc"
    (project / "src").mkdir(parents=True)
    (project / "test").mkdir()
    (project / "Project.toml").write_text('name = "Calc"\nuuid = "3f1c2c0e-6b8a-4d6e-9a59-2d0b3c1e7a11"\n')
    (project / "src" / "Calc.jl").write_text("module Calc\nend\n")
    (project / "test" / "runtests.jl").write_text("using Test\n")
    _fake_julia(monkeypatch, tmp_path)

    async def run_program(tool, arguments, context, program, **kwargs):
        assert "coverage = true" in program
        (project / "src" / "Calc.jl.999.cov").write_text("        - module Calc\n        4 f() = 1\n        0 g() = 2\n")
        return SimpleNamespace(code=0, output="Test Summary: | Pass  Total  Time\nCalc          |    1      1  0.0s\n",
                               note=lambda: ""), None

    monkeypatch.setattr(julia_tools.common, "_run_program", run_program)
    context, _ = _context(services, project_root=project)
    result = asyncio.run(JuliaCheckTool().run({"action": "coverage"}, context))
    assert result.ok and "Line coverage: 1/2 = 50.0%" in result.output and "src/Calc.jl: 1/2" in result.output
    assert not list((project / "src").glob("*.cov")) and (project / "src" / "Calc.jl").is_file()
    assert "moved out of the project" in result.output


def test_pkg_compat_and_invalid_names(services, tmp_path, monkeypatch):
    from engine.domains.computing.julia.tools import JuliaPkgTool

    project = tmp_path / "Calc"
    project.mkdir()
    (project / "Project.toml").write_text('name = "Calc"\nuuid = "3f1c2c0e-6b8a-4d6e-9a59-2d0b3c1e7a11"\n'
                                          '[deps]\nCSV = "336ed68f-0bac-5ca0-87d4-7b16caf5d00b"\n')
    (project / "Manifest.toml").write_text('julia_version = "1.12.6"\n[[deps.CSV]]\nversion = "0.10.15"\n')
    context, _ = _context(services, project_root=project)
    compat = asyncio.run(JuliaPkgTool().run({"action": "compat"}, context))
    assert compat.ok and 'CSV = "0.10"' in compat.output
    _fake_julia(monkeypatch, tmp_path)
    bad = asyncio.run(JuliaPkgTool().run({"action": "add", "packages": ['x"); run(`rm -rf ~`); ("']}, context))
    assert not bad.ok and "not a valid Julia package name" in bad.output
    no_project, _ = _context(services, project_root=tmp_path / "nothing")
    missing = asyncio.run(JuliaPkgTool().run({"action": "status"}, no_project))
    assert not missing.ok and "no Julia project" in missing.output


def test_gpu_work_refused_when_vram_is_low(services, tmp_path, monkeypatch):
    from engine.domains.computing.julia import safety
    from engine.domains.computing.julia import tools as julia_tools
    from engine.domains.computing.julia.tools import JuliaSessionTool

    _fake_julia(monkeypatch, tmp_path)
    calls = []
    _fake_session(monkeypatch, calls=calls)
    monkeypatch.setattr(julia_tools.common, "gpu_memory", lambda: safety.parse_nvidia_smi("RTX, 500, 8000"))
    context, _ = _context(services, project_root=tmp_path)
    result = asyncio.run(JuliaSessionTool().run({"code": "using CUDA\nx = cu(rand(10))"}, context))
    assert not result.ok and "only 500 MB of 8000 MB VRAM free" in result.output and not calls
    monkeypatch.setattr(julia_tools.common, "gpu_memory", lambda: safety.parse_nvidia_smi("RTX, 6000, 8000"))
    result = asyncio.run(JuliaSessionTool().run({"code": "using CUDA\nx = cu(rand(10))"}, context))
    assert result.ok and calls and calls[0]["plan"].gpu


def test_session_actions_reset_and_status(services):
    from engine.domains.computing.julia.tools import JuliaSessionTool

    context, _ = _context(services)
    assert "No Julia session is running" in asyncio.run(JuliaSessionTool().run({"action": "status"}, context)).output
    assert "No Julia session was running" in asyncio.run(JuliaSessionTool().run({"action": "reset"}, context)).output
    assert not asyncio.run(JuliaSessionTool().run({"code": "  "}, context)).ok
    assert Path(JuliaSessionTool().permission_summary({"code": "1+1"}).split("\n")[-1]).name == "1+1"
