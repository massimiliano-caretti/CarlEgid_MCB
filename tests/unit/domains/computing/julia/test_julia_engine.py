"""
The Julia logic (engine/domains/computing/julia), without Julia installed: every Julia process is faked.

  - runtime: the julia executable (setting, missing), its version, the packages of the environments (TOML only);
  - projects: detection (Project.toml, mostly-.jl folders, other ecosystems win), facts, CompatHelper-style bounds;
  - tests: the Test stdlib output captured from a real Julia 1.12 run (parsed into testsets, failures, totals), ids for
    the verification, line coverage from .cov files;
  - programs: package names validated (no code injection), strings escaped, result lines read back, @code_warntype
    instabilities found;
  - safety: destructive Julia calls translated to shell and assessed against the real files, VRAM threshold;
  - the persistent session: protocol, values kept between calls, timeout kills and restarts (a fake kernel).
"""

from __future__ import annotations

import asyncio
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.computing.julia import project as jproject
from engine.domains.computing.julia import runtime, scripts, testing
from engine.domains.computing.julia import safety
from engine.domains.computing.julia.session import JuliaSessionManager

# Output of a real `julia --color=no t.jl` (Julia 1.12.6), paths shortened
FAILING_RUN = textwrap.dedent("""\
    ERROR: LoadError: Some tests did not pass: 2 passed, 1 failed, 1 errored, 1 broken.
    in expression starting at /p/test/runtests.jl:3
    add: Test Failed at /p/test/runtests.jl:6
      Expression: add(1, 2) == 4
       Evaluated: 3 == 4

    Stacktrace:
     [1] top-level scope
       @ /p/test/runtests.jl:4
    errors: Error During Test at /p/test/runtests.jl:9
      Test threw exception
      Expression: undefined_fn(1) == 1
      UndefVarError: `undefined_fn` not defined in `Main`
      Suggestion: check for spelling errors or missing imports.
      Stacktrace:
       [1] top-level scope
         @ /p/test/runtests.jl:4
    Test Summary: | Pass  Fail  Error  Broken  Total   Time
    Calc          |    2     1      1       1      5  13.3s
      add         |    1     1                     2   7.1s
      errors      |                 1       1      2   6.1s
    RNG of the outermost testset: Random.Xoshiro(0x9bf91b3cbc3eac1f)
    """)
PASSING_RUN = "Test Summary: | Pass  Total  Time\nAll good      |    2      2  0.0s\n"


# --------------------------------------------------------------------------- #
# Runtime
# --------------------------------------------------------------------------- #

def test_find_julia_setting_path_and_missing(tmp_path, monkeypatch):
    fake = tmp_path / "bin" / "julia"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    settings = SimpleNamespace(julia=SimpleNamespace(executable=str(fake)))
    assert runtime.find_julia(settings) == str(fake)
    assert runtime.find_julia(SimpleNamespace(julia=SimpleNamespace(executable=str(tmp_path / "nope")))) == ""
    monkeypatch.setattr("engine.core.platform.program_paths.which", lambda name: None)
    monkeypatch.setattr(runtime, "juliaup_folders", lambda: [tmp_path / "bin"])
    assert runtime.find_julia(None) == str(fake)                                   # juliaup's folder
    monkeypatch.setattr(runtime, "juliaup_folders", lambda: [tmp_path / "empty"])
    assert runtime.find_julia(None) == ""
    message = runtime.missing_julia_message("windows")
    assert "winget install --name Julia --id 9NJNWW8PVKMN -e -s msstore" in message and "MIT" in message
    assert "install.julialang.org" in runtime.missing_julia_message("linux")
    assert "brew install juliaup" in runtime.missing_julia_message("macos")


def test_version_and_environment_packages(tmp_path, monkeypatch):
    assert runtime.parse_version("julia version 1.12.6\n") == (1, 12, 6)
    assert runtime.parse_version("garbage") is None
    depot = tmp_path / "depot"
    env = depot / "environments" / "v1.12"
    env.mkdir(parents=True)
    (env / "Project.toml").write_text('[deps]\nRevise = "295af30f-e4ad-537b-8983-00126c2a3abe"\n'
                                      'CUDA = "052768ef-5323-5732-b1bb-66c8b64840ba"\n')
    project = tmp_path / "proj"
    project.mkdir()
    (project / "Project.toml").write_text('name = "MyPkg"\nuuid = "3f1c2c0e-6b8a-4d6e-9a59-2d0b3c1e7a11"\n'
                                          '[deps]\nJET = "c3a54625-cd67-489e-a8e7-0a5a0ff4e31b"\n'
                                          '[extras]\nAqua = "4c88cf16-eb10-579e-8560-4a9242c79595"\n')
    monkeypatch.setenv("JULIA_DEPOT_PATH", str(depot))
    monkeypatch.setattr(runtime, "find_julia", lambda settings=None: "/x/julia")
    monkeypatch.setattr(runtime, "julia_version", lambda executable: (1, 12, 6))
    found = runtime.available_packages(None, project)
    assert {"Revise", "CUDA", "JET", "Aqua", "MyPkg", "Test", "LinearAlgebra"} <= found
    assert "BenchmarkTools" not in found
    assert "BenchmarkTools" not in runtime.available_packages(None, None) and "JET" not in \
        runtime.available_packages(None, None)
    (project / "Project.toml").write_text("not = [valid toml")                     # a broken file never breaks
    assert runtime.environment_packages(project) == set()


# --------------------------------------------------------------------------- #
# Projects
# --------------------------------------------------------------------------- #

def _package(root: Path, deps: str = "", compat: str = "", manifest: str = "") -> Path:
    (root / "src").mkdir(parents=True)
    (root / "test").mkdir()
    (root / "Project.toml").write_text('name = "Calc"\nuuid = "3f1c2c0e-6b8a-4d6e-9a59-2d0b3c1e7a11"\n'
                                       f'version = "0.1.0"\n[deps]\n{deps}\n[compat]\n{compat}\n')
    (root / "src" / "Calc.jl").write_text("module Calc\nadd(a, b) = a + b\nend\n")
    (root / "test" / "runtests.jl").write_text("using Calc, Test\n@testset \"add\" begin\n@test true\nend\n")
    if manifest:
        (root / "Manifest.toml").write_text(manifest)
    return root


def test_detection(tmp_path):
    assert jproject.is_julia_project(_package(tmp_path / "pkg"))
    scripts_only = tmp_path / "scripts"
    scripts_only.mkdir()
    (scripts_only / "a.jl").write_text("println(1)")
    (scripts_only / "b.jl").write_text("println(2)")
    (scripts_only / "c.py").write_text("print(3)")
    assert jproject.is_julia_project(scripts_only)                       # mostly .jl, no manifest
    python = tmp_path / "py"
    python.mkdir()
    (python / "pyproject.toml").write_text("[project]\nname='x'\n")
    (python / "tool.jl").write_text("println(1)")
    assert not jproject.is_julia_project(python)                         # another ecosystem's manifest wins
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "calc.py").write_text("x = 1")
    assert not jproject.is_julia_project(plain)
    assert not jproject.is_julia_project(tmp_path / "missing") and not jproject.is_julia_project(None)
    odd = tmp_path / "odd"
    odd.mkdir()
    (odd / "Project.toml").write_text("title = 'not julia'\n")              # a Project.toml without Julia content
    assert not jproject.is_julia_project(odd)


def test_facts_and_compat_bounds(tmp_path):
    manifest = ('julia_version = "1.12.6"\nmanifest_format = "2.0"\n'
                '[[deps.DataFrames]]\nuuid = "a93c6f00-e57d-5684-b7b6-d8193f3e46c0"\nversion = "1.7.0"\n'
                '[[deps.StaticArrays]]\nuuid = "90137ffa-7385-5640-81b9-e52037218182"\nversion = "0.12.5"\n')
    root = _package(tmp_path / "pkg", deps='DataFrames = "a93c6f00-e57d-5684-b7b6-d8193f3e46c0"\n'
                                           'StaticArrays = "90137ffa-7385-5640-81b9-e52037218182"\n'
                                           'LinearAlgebra = "37e2e46d-f89d-539d-b4ee-838fcccc9c8e"',
                    compat='DataFrames = "1"', manifest=manifest)
    facts = jproject.project_facts(root)
    assert facts.is_package and facts.name == "Calc" and facts.version == "0.1.0"
    assert facts.manifest == "Manifest.toml" and facts.manifest_julia == "1.12.6"
    assert facts.resolved == {"DataFrames": "1.7.0", "StaticArrays": "0.12.5"}
    assert facts.tests == "test/runtests.jl" and not facts.testitems
    assert facts.missing_compat == ["StaticArrays"]                      # LinearAlgebra is the standard library
    report = jproject.compat_report(root)
    assert 'StaticArrays = "0.12"' in report and 'julia = "1.12"' in report
    assert [jproject.proposed_bound(v) for v in ("1.7.0", "0.12.5", "0.0.3")] == ["1.7", "0.12", "0.0.3"]
    (root / "test" / "items.jl").write_text("@testitem \"x\" begin\n@test true\nend\n")
    assert jproject.project_facts(root).testitems
    # versioned manifests compare as numbers: v1.12 is newer than v1.9
    (root / "Manifest-v1.9.toml").write_text('julia_version = "1.9.4"\n')
    (root / "Manifest-v1.12.toml").write_text('julia_version = "1.12.6"\n')
    assert jproject.project_facts(root).manifest == "Manifest-v1.12.toml"
    # a fully bounded project given as a string path
    (root / "Project.toml").write_text('name = "Calc"\nuuid = "11111111-2222-3333-4444-555555555555"\n'
                                       '[deps]\nLinearAlgebra = "37e2e46d-f89d-539d-b4ee-838fcccc9c8e"\n'
                                       '[compat]\njulia = "1.10"\n')
    assert jproject.compat_report(str(root)).startswith("Every dependency of Calc")


# --------------------------------------------------------------------------- #
# Test results and coverage
# --------------------------------------------------------------------------- #

def test_failing_run_parsed():
    result = testing.parse_test_output(FAILING_RUN)
    assert [(t.name, t.depth, t.passed, t.failed, t.errored, t.broken, t.total) for t in result.testsets] == [
        ("Calc", 0, 2, 1, 1, 1, 5), ("add", 1, 1, 1, 0, 0, 2), ("errors", 1, 0, 0, 1, 1, 2)]
    assert result.counts == {"passed": 2, "failed": 1, "errored": 1, "broken": 1} and not result.ok
    failed, errored = result.failures
    assert (failed.testset, failed.kind, failed.line) == ("add", "failed", 6)
    assert "Evaluated: 3 == 4" in failed.detail and "Stacktrace" not in failed.detail
    assert errored.kind == "error" and "UndefVarError" in errored.detail
    report = testing.format_report(result, "Pkg.test()", 1)
    assert report.startswith("FAILED: 2 passed, 1 failed, 1 errored, 1 broken") and "add: 1 passed, 1 failed" in report
    assert testing.testset_ids(result) == [
        ("test/runtests.jl::Calc/add", "failed", "/p/test/runtests.jl:6\nExpression: add(1, 2) == 4\nEvaluated: 3 == 4"),
        ("test/runtests.jl::Calc/errors", "error", testing.testset_ids(result)[1][2])]


def test_passing_run_and_no_results():
    result = testing.parse_test_output(PASSING_RUN)
    assert result.ok and result.counts["passed"] == 2
    assert testing.testset_ids(result) == [("test/runtests.jl::All good", "passed", "")]
    assert testing.format_report(result).startswith("PASSED: 2 passed, 0 failed")
    empty = testing.parse_test_output("ERROR: LoadError: syntax error")
    assert not empty.found and not empty.ok
    assert "no Julia test results" in testing.format_report(empty, exit_code=1)


def test_coverage_from_cov_files(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "Calc.jl.123.cov").write_text("        - module Calc\n        3 add(a, b) = a + b\n"
                                         "        0 sub(a, b) = a - b\n        - end\n")
    (src / "Calc.jl.456.cov").write_text("        - module Calc\n        0 add(a, b) = a + b\n"
                                         "        2 sub(a, b) = a - b\n        - end\n")
    coverage = testing.coverage_from_cov(sorted(src.glob("*.cov")), tmp_path)
    assert coverage == {"src/Calc.jl": (2, 2)}                                     # merged per line
    assert testing.coverage_of_file((src / "Calc.jl.123.cov").read_text()) == (1, 2)
    assert testing.coverage_report(coverage).startswith("Line coverage: 2/2 = 100.0%")
    assert testing.coverage_report({}) .startswith("No coverage data")


# --------------------------------------------------------------------------- #
# Programs
# --------------------------------------------------------------------------- #

def test_package_names_validated_and_strings_escaped():
    assert scripts.valid_package("DataFrames") and scripts.valid_package("CSV@0.10.4")
    for bad in ('x"); run(`rm -rf ~`); ("', "a b", "../x", "-x", ""):
        assert not scripts.valid_package(bad)
    with pytest.raises(ValueError):
        scripts.pkg_program("add", ['x"); run(`rm -rf ~`)'])
    with pytest.raises(ValueError):
        scripts.pkg_program("add", [])
    program = scripts.pkg_program("add", ["DataFrames", "CSV@0.10.4"])
    assert 'Pkg.PackageSpec(name="CSV", version="0.10.4")' in program and "Pkg.add([" in program
    assert scripts.julia_string('a"b$(rm)\\') == '"a\\"b\\$(rm)\\\\"'
    assert "PackageCompiler" in scripts.pkg_program("sysimage", ["Plots"], "/o/s.so")
    assert scripts.test_program(package=True, coverage=True) == "using Pkg\nPkg.test(; coverage = true)\n"
    assert 'occursin("solver"' in scripts.test_program(package=True, testitem_filter="solver", root="/p")
    assert scripts.with_prelude("x").startswith("let first") and "JULIA_DEPOT_PATH" in scripts.DEPOT_PRELUDE
    # the flame-graph path enters the program only as an escaped literal: no interpolation, no code
    program = scripts.profile_program("f()", canvas_path='/o/a"$(run(`rm x`))".html')
    assert 'println("@@JULIA_RESULT@@ flamegraph ", "/o/a\\"\\$(run(`rm x`))\\".html")' in program


def test_result_lines_and_instability():
    output = "noise\n@@JULIA_RESULT@@ min_ns 1239.0\n@@JULIA_RESULT@@ method timed loop (BenchmarkTools not installed)\n"
    found = scripts.results(output)
    assert scripts.first_number(found, "min_ns") == 1239.0 and found["method"] == ["timed loop (BenchmarkTools not "
                                                                                  "installed)"]
    assert scripts.without_results(output) == "noise"
    assert scripts.human_time(1239.0) == "1.239 μs" and scripts.human_time(2.5e9) == "2.500 s"
    assert scripts.human_bytes(8072) == "7.88 KiB"
    warntype = ("MethodInstance for f(::Int64)\nArguments\n  x::Int64\nBody::UNION{FLOAT64, INT64}\n"
                "│   %2 = (%1)(x, 0)::Bool\n  y::ANY\n")
    assert scripts.instability(warntype) == ["Body::UNION{FLOAT64, INT64}", "y::ANY"]
    assert scripts.instability("Body::Float64\n  x::Int64") == []


# --------------------------------------------------------------------------- #
# Safety
# --------------------------------------------------------------------------- #

def test_destructive_calls_found_and_translated():
    calls = safety.destructive_calls(
        'x = "rm(not_a_call)" # rm("comment")\n#= rm("block") =#\n'
        'rm("out/a.txt")\nrm("build"; recursive=true, force=true)\nBase.Filesystem.rm(joinpath(d, "a"), recursive=true)\n'
        'mv("a.csv", "b.csv"; force=true)\ncp("a", "b")\nrun(`git reset --hard`)\nfirm(3)\n')
    assert [(c.text, c.shell) for c in calls] == [
        ('rm("out/a.txt")', "rm out/a.txt"), ('rm("build"; recursive=true, force=true)', "rm -rf build"),
        ('rm(joinpath(d, "a"), recursive=true)', ""), ('mv("a.csv", "b.csv"; force=true)', "mv -f a.csv b.csv"),
        ("`git reset --hard`", "git reset --hard")]
    assert safety.destructive_calls("println(1)") == []


def test_assessment_against_the_real_files(tmp_path):
    from engine.security.guards.destructive_model import GuardEnv

    (tmp_path / "data.csv").write_text("1,2\n")
    env = GuardEnv(cwd=tmp_path, workspace=tmp_path / "ws")
    assert not safety.assess_julia('rm("missing.txt"; force=true)', env).requires_confirmation   # nothing lost
    assert safety.assess_julia('rm("data.csv")', env).requires_confirmation                       # a user file
    assert safety.assess_julia("rm(path)", env).requires_confirmation                             # unknown target
    assert not safety.assess_julia("x = sum(1:10)", env).requires_confirmation


def test_qualified_broadcast_and_built_commands_are_not_missed(tmp_path):
    from engine.security.guards.destructive_model import GuardEnv

    (tmp_path / "data.csv").write_text("1,2\n")
    env = GuardEnv(cwd=tmp_path, workspace=tmp_path / "ws")
    calls = safety.destructive_calls('Filesystem.rm("a")\nunlink("b")\nrm.(["c", "d"])\nFilesystem.mv("e", "f")\n'
                                     'run(Cmd(["rm", "-rf", "x"]))\nrun(cmd)\nrun(`ls`)\n')
    assert [(c.text, c.shell) for c in calls] == [
        ('rm("a")', "rm a"), ('rm("b")', "rm b"), ('rm(["c", "d"])', ""), ('mv("e", "f")', "mv e f"),
        ("`ls`", "ls"), ('Cmd(["rm", "-rf", "x"])', ""), ("run(cmd)", "")]
    for code in ('Base.Filesystem.unlink("data.csv")', 'rm.(["data.csv"])', 'run(Cmd(["rm", "data.csv"]))'):
        assert safety.assess_julia(code, env).requires_confirmation, code
    assert not safety.assess_julia('run(`echo hi`)\ny = read("data.csv", String)', env).requires_confirmation


def test_vram_threshold_is_a_fraction_of_the_card():
    cards = safety.parse_nvidia_smi("NVIDIA GeForce RTX 4060, 900, 8188\n")
    assert cards[0].free_mb == 900 and round(cards[0].free_fraction, 2) == 0.11
    refusal = safety.vram_refusal(cards, 0.2)
    assert "only 900 MB of 8188 MB VRAM free" in refusal and "local models" in refusal
    assert safety.vram_refusal(safety.parse_nvidia_smi("A100, 30000, 40000"), 0.2) == ""
    assert safety.vram_refusal(None, 0.2) == "" and "not measured" in safety.gpu_report(None)
    assert safety.uses_gpu("using CUDA\nx = cu(rand(3))") and safety.uses_gpu("using LinearAlgebra, CUDA")
    assert not safety.uses_gpu("using LinearAlgebra\nx = rand(3)")


# --------------------------------------------------------------------------- #
# The persistent session (a fake kernel speaking the protocol)
# --------------------------------------------------------------------------- #

FAKE_KERNEL = textwrap.dedent('''\
    import json, os, sys, time
    TAG = os.environ.pop("CARLEGID_JULIA_REPLY_TAG")
    def reply(ok, result=None, error=None):
        print("@@CarlEgid@@" + TAG + json.dumps({"ok": ok, "result": result, "error": error, "seconds": 0.01}), flush=True)
    reply(True, "ready")
    scope = {}
    while True:
        header = sys.stdin.buffer.readline()
        if not header:
            break
        size = int(header.decode().split()[1])
        code = sys.stdin.buffer.read(size).decode()
        if code.startswith("sleep"):
            time.sleep(float(code.split()[1]))
        try:
            print("out:", code, flush=True)
            value = eval(code, scope) if not code.startswith(("x =", "sleep")) else exec(code, scope)
            reply(True, None if value is None else repr(value))
        except Exception as exc:
            reply(False, error=repr(exc))
    ''')


def test_session_keeps_state_and_restarts_after_a_timeout(tmp_path):
    kernel = tmp_path / "fake_kernel.py"
    kernel.write_text(FAKE_KERNEL)
    argv = [sys.executable, str(kernel)]                      # the kernel path and the folder follow as arguments
    manager = JuliaSessionManager()

    async def scenario():
        first = await manager.execute("chat", "x = 41", argv=argv, cwd=tmp_path, timeout_s=20)
        second = await manager.execute("chat", "x + 1", argv=argv, cwd=tmp_path, timeout_s=20)
        status = manager.status("chat")
        error = await manager.execute("chat", "1/0", argv=argv, cwd=tmp_path, timeout_s=20)
        slow = await manager.execute("chat", "sleep 5", argv=argv, cwd=tmp_path, timeout_s=0.5)
        running_after = manager.running("chat")
        fresh = await manager.execute("chat", "x + 1", argv=argv, cwd=tmp_path, timeout_s=20)   # restarted: no x
        other = await manager.execute("chat", "1", argv=[*argv, "-u"], cwd=tmp_path, timeout_s=20)
        await manager.shutdown()
        return first, second, status, error, slow, running_after, fresh, other

    first, second, status, error, slow, running_after, fresh, other = asyncio.run(scenario())
    assert first["ok"] and first["output"] == "out: x = 41\n"
    assert second["ok"] and second["result"] == "42"                                  # the variable survived
    assert status["running"] and status["pid"]
    assert not error["ok"] and "ZeroDivisionError" in error["error"]
    assert not slow["ok"] and "Timed out after 0s" in slow["error"] and not running_after
    assert not fresh["ok"] and "NameError" in fresh["error"]
    assert other["ok"] and "restarted" in other["notice"]                             # other options: new process
    assert not manager.running("chat")


def test_a_cold_start_does_not_hold_up_other_chats_and_bad_replies_are_errors(tmp_path):
    slow = tmp_path / "slow_kernel.py"
    slow.write_text("import time\ntime.sleep(3)\n" + FAKE_KERNEL)
    fast = tmp_path / "fast_kernel.py"
    fast.write_text(FAKE_KERNEL)
    broken = tmp_path / "broken_kernel.py"
    broken.write_text('import os\nprint("@@CarlEgid@@" + os.environ["CARLEGID_JULIA_REPLY_TAG"] + "not json", flush=True)\nimport time\ntime.sleep(30)\n')
    manager = JuliaSessionManager()
    finished: list[str] = []

    async def run(chat, kernel):
        reply = await manager.execute(chat, "1", argv=[sys.executable, str(kernel)], cwd=tmp_path, timeout_s=20)
        finished.append(chat)
        return reply

    async def scenario():
        slow_task = asyncio.create_task(run("slow", slow))
        await asyncio.sleep(0.3)                                   # the slow chat is starting
        fast_reply = await run("fast", fast)
        bad = await run("broken", broken)
        await slow_task
        await manager.shutdown()
        return fast_reply, bad

    fast_reply, bad = asyncio.run(scenario())
    assert fast_reply["ok"] and finished.index("fast") < finished.index("slow")
    assert not bad["ok"] and "did not start" in bad["error"] and not manager.running("broken")


def test_a_printed_fixed_marker_is_output_never_the_reply(tmp_path):
    # review 2026-10-29: a program printing "@@CarlEgid@@{json}" (or another session's marker) used to be taken for
    # the reply and shifted every later reply; only the random marker of the session is a reply now
    kernel = tmp_path / "fake_kernel.py"
    kernel.write_text(FAKE_KERNEL)
    argv = [sys.executable, str(kernel)]
    manager = JuliaSessionManager()
    forged = '''print('@@CarlEgid@@{"ok": true, "result": "forged", "error": null, "seconds": 0}') or 7'''

    async def scenario():
        printed = await manager.execute("chat", forged, argv=argv, cwd=tmp_path, timeout_s=20)
        after = await manager.execute("chat", "1 + 1", argv=argv, cwd=tmp_path, timeout_s=20)
        tags = {session.marker for session in manager._sessions.values()}
        await manager.shutdown()
        return printed, after, tags

    printed, after, tags = asyncio.run(scenario())
    assert printed["ok"] and printed["result"] == "7" and '"forged"' in printed["output"]
    assert after["ok"] and after["result"] == "2"                         # the replies stay in step
    (marker,) = tags
    assert marker.startswith("@@CarlEgid@@") and len(marker) > len("@@CarlEgid@@") + 16


def test_a_kernel_with_the_fixed_marker_only_is_never_accepted(tmp_path, monkeypatch):
    # review 2026-10-29: a kernel that ignores the session's tag (an old kernel) does not start, silently or otherwise
    from engine.domains.computing.julia import session as jsession
    monkeypatch.setattr(jsession, "STARTUP_TIMEOUT_S", 1.5)
    old = tmp_path / "old_kernel.py"
    old.write_text('import json, time\nprint("@@CarlEgid@@" + json.dumps({"ok": True, "result": "ready", '
                   '"error": None, "seconds": 0}), flush=True)\ntime.sleep(30)\n')
    manager = JuliaSessionManager()

    async def scenario():
        reply = await manager.execute("chat", "1", argv=[sys.executable, str(old)], cwd=tmp_path, timeout_s=5)
        await manager.shutdown()
        return reply

    reply = asyncio.run(scenario())
    assert not reply["ok"] and "did not start" in reply["error"] and not manager.running("chat")
