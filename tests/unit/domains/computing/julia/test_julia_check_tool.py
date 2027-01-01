"""
engine/domains/computing/julia/tools/check.py (L5.3c): julia_check on real Julia project folders (Project.toml,
test/, src/, docs/) with Julia's boundary faked (find_julia, the packages available, the one-off sandboxed run):
tests of a file / a script project / a package, the missing-test and missing-project refusals, JuliaFormatter
check and format (files changed counted from their contents), JET on a file or a package, Aqua, Documenter with
its own docs environment, refusals and run notes passed through.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.computing.julia import runtime
from engine.domains.computing.julia.scripts import RESULT
from engine.domains.computing.julia.tools import common
from engine.domains.computing.julia.tools.check import JuliaCheckTool, _digest
from engine.tools.framework.base import ToolResult
from tests.unit.domains.computing.julia.test_julia_perf_tool import light_context

UUID = "3f1c2c0e-6b8a-4d6e-9a59-2d0b3c1e7a11"
PASSING = "Test Summary: | Pass  Total  Time\nCalc          |    3      3  0.1s\n"


def _package(root: Path, package: bool = True) -> Path:
    (root / "src").mkdir(parents=True)
    (root / "test").mkdir()
    (root / "Project.toml").write_text(f'name = "Calc"\nuuid = "{UUID}"\n' if package else '[deps]\n')
    (root / "src" / "Calc.jl").write_text("module Calc\nf(x) = x\nend\n")
    (root / "test" / "runtests.jl").write_text("using Test\n@test true\n")
    return root


@pytest.fixture
def julia(monkeypatch):
    """Julia "installed"; `state["packages"]` loadable (per environment folder name when a dict); one-off runs
    answer `state["run"]` (code, output) or call it with the program."""
    state = {"packages": set(), "run": (0, PASSING), "calls": [], "note": "", "refusal": None}
    monkeypatch.setattr(runtime, "find_julia", lambda settings=None: "/opt/julia/bin/julia")

    def available(settings=None, project=None):
        packages = state["packages"]
        return set(packages.get(Path(project).name if project else "", set()) if isinstance(packages, dict)
                   else packages)

    monkeypatch.setattr(runtime, "available_packages", available)

    async def run_program(tool, arguments, context, program, **options):
        state["calls"].append((program, options))
        if state["refusal"] is not None:
            return None, state["refusal"]
        code, output = state["run"](program) if callable(state["run"]) else state["run"]
        return SimpleNamespace(code=code, output=output, note=lambda: state["note"]), None

    monkeypatch.setattr(common, "_run_program", run_program)
    return state


def run(context, **arguments):
    return asyncio.run(JuliaCheckTool().run(arguments, context))


# --------------------------------------------------------------------------- #
# Refusals
# --------------------------------------------------------------------------- #

def test_unknown_action_no_julia_and_no_project(tmp_path, julia, monkeypatch):
    context = light_context(tmp_path, project_root=tmp_path)
    assert "unknown action 'lint'" in run(context, action="lint").output
    for action in ("coverage", "aqua", "docs"):
        assert run(context, action=action).output == "ERROR: no Julia project (Project.toml) here"
    monkeypatch.setattr(runtime, "find_julia", lambda settings=None: "")
    assert not run(context, action="test").ok and julia["calls"] == []
    assert JuliaCheckTool().permission_summary({"action": "jet", "path": "src"}).endswith("jet src")


def test_missing_tests_are_said_before_running(tmp_path, julia):
    script = tmp_path / "script"
    script.mkdir()
    (script / "Project.toml").write_text("[deps]\n")
    no_tests = run(light_context(tmp_path, project_root=script), action="test")
    assert "test/runtests.jl is missing" in no_tests.output
    loose = tmp_path / "loose"
    loose.mkdir()
    nothing = run(light_context(tmp_path, project_root=loose), action="test")
    assert "no Julia tests found here" in nothing.output and julia["calls"] == []


# --------------------------------------------------------------------------- #
# Tests and coverage
# --------------------------------------------------------------------------- #

def test_a_test_file_runs_alone_with_the_note(tmp_path, julia):
    root = _package(tmp_path / "Calc")
    julia["note"] = "(1 file put back by the deletion snapshot)"
    result = run(light_context(tmp_path, project_root=root), action="test", path="test/runtests.jl")
    program, options = julia["calls"][0]
    assert program.startswith("using Test\ninclude(") and str(root / "test" / "runtests.jl") in program
    assert options["project"] == root and options["cwd"] == root
    assert result.ok and result.output.startswith("PASSED: 3 passed") and "[include(" in result.output
    assert result.output.endswith("(1 file put back by the deletion snapshot)")


def test_a_script_project_with_runtests_and_unparsed_output(tmp_path, julia):
    root = _package(tmp_path / "App", package=False)
    julia["run"] = (1, "ERROR: LoadError: syntax error\n")
    result = run(light_context(tmp_path, project_root=root), action="test")
    assert not result.ok and "no Julia test results found in the output (exit code 1)" in result.output
    assert "syntax error" in result.output and "[include(test/runtests.jl)]" not in result.output


def test_coverage_needs_a_package_and_a_refusal_is_passed_on(tmp_path, julia):
    script = _package(tmp_path / "App", package=False)
    assert "coverage needs a Julia package" in run(light_context(tmp_path, project_root=script),
                                                   action="coverage").output
    root = _package(tmp_path / "Calc")
    julia["refusal"] = ToolResult.failure("not now")
    assert run(light_context(tmp_path, project_root=root), action="test").output == "ERROR: not now"


# --------------------------------------------------------------------------- #
# JuliaFormatter
# --------------------------------------------------------------------------- #

def test_format_check_needs_juliaformatter(tmp_path, julia):
    root = _package(tmp_path / "Calc")
    result = run(light_context(tmp_path, project_root=root), action="format_check")
    assert "JuliaFormatter is not installed" in result.output and julia["calls"] == []


def test_format_check_lists_the_unformatted_files(tmp_path, julia):
    root = _package(tmp_path / "Calc")
    julia["packages"] = {"JuliaFormatter"}
    context = light_context(tmp_path, project_root=root)
    julia["run"] = (0, f"{RESULT} checked 2\n")
    assert run(context, action="format_check").output == "Format check: all 2 files are formatted."
    julia["run"] = (0, f"{RESULT} unformatted {root / 'src' / 'Calc.jl'}\n{RESULT} checked 2\n")
    listed = run(context, action="format_check")
    assert not listed.ok and listed.output == "Format check: 1 of 2 files are not formatted:\n- src/Calc.jl"
    julia["run"] = (1, "ERROR: ParseError\n")
    failed = run(context, action="format_check")
    assert not failed.ok and "JuliaFormatter failed (exit 1)" in failed.output and "ParseError" in failed.output


def test_format_counts_the_files_it_changed(tmp_path, julia):
    root = _package(tmp_path / "Calc")
    hidden = root / ".git" / "hook.jl"
    hidden.parent.mkdir()
    hidden.write_text("x=1")
    julia["packages"] = {"JuliaFormatter"}

    def formatter(program):
        assert "format(" in program
        (root / "src" / "Calc.jl").write_text("module Calc\n\nf(x) = x\n\nend\n")
        return 0, f"{RESULT} formatted true\n"

    julia["run"] = formatter
    result = run(light_context(tmp_path, project_root=root), action="format")
    assert result.ok and result.output == "Formatted: 1 of 2 files changed\n- src/Calc.jl"
    unchanged = run(light_context(tmp_path, project_root=root), action="format", path="test/runtests.jl")
    assert unchanged.output == "Formatted: 0 of 1 files changed"


def test_digest_of_an_unreadable_file(tmp_path):
    assert _digest(tmp_path / "missing.jl") == ""


# --------------------------------------------------------------------------- #
# JET, Aqua, Documenter
# --------------------------------------------------------------------------- #

def test_jet_on_a_file_or_the_package(tmp_path, julia):
    root = _package(tmp_path / "Calc")
    context = light_context(tmp_path, project_root=root)
    assert "JET is not installed" in run(context, action="jet").output
    julia["packages"] = {"JET"}
    julia["run"] = (0, f"═════ 2 possible errors found ═════\n{RESULT} jet_reports 2\n")
    by_package = run(context, action="jet")
    assert not by_package.ok and by_package.output.startswith("JET: 2 possible problem(s) found")
    assert 'report_package("Calc")' in julia["calls"][0][0] and RESULT not in by_package.output
    julia["run"] = (0, f"{RESULT} jet_reports 0\n")
    by_file = run(context, action="jet", path="src/Calc.jl")
    assert by_file.ok and "report_file(" in julia["calls"][1][0]
    julia["run"] = (1, "killed\n")
    assert run(context, action="jet").output.startswith("JET did not finish (exit 1)")


def test_jet_needs_a_package_or_a_file(tmp_path, julia):
    julia["packages"] = {"JET"}
    script = _package(tmp_path / "App", package=False)
    assert "jet needs a Julia package project or a .jl file" in run(light_context(tmp_path, project_root=script),
                                                                    action="jet").output


def test_aqua_on_a_package(tmp_path, julia):
    root = _package(tmp_path / "Calc")
    context = light_context(tmp_path, project_root=root)
    assert "Aqua is not installed" in run(context, action="aqua").output
    julia["packages"] = {"Aqua"}
    result = run(context, action="aqua")
    assert result.ok and "[Aqua.test_all(Calc)]" in result.output and "Aqua.test_all" in julia["calls"][0][0]
    julia["run"] = (1, "nothing parseable\n")
    broken = run(context, action="aqua")
    assert not broken.ok and "nothing parseable" in broken.output
    script = _package(tmp_path / "App", package=False)
    assert "aqua needs a Julia package" in run(light_context(tmp_path, project_root=script), action="aqua").output


def test_docs_with_their_own_environment(tmp_path, julia):
    root = _package(tmp_path / "Calc")
    context = light_context(tmp_path, project_root=root)
    assert "no docs/make.jl" in run(context, action="docs").output
    (root / "docs").mkdir()
    (root / "docs" / "make.jl").write_text("using Documenter\n")
    assert "Documenter is not installed" in run(context, action="docs").output
    julia["packages"] = {"docs": {"Documenter"}}
    (root / "docs" / "Project.toml").write_text("[deps]\n")

    def build(program):
        (root / "docs" / "build").mkdir()
        (root / "docs" / "build" / "index.html").write_text("<html>")
        return 0, "[ Info: HTMLWriter: rendering HTML pages.\n"

    julia["run"] = build
    result = run(context, action="docs")
    program, options = julia["calls"][0]
    assert program == f'include("{root / "docs" / "make.jl"}")\n' and options["project"] == root / "docs"
    assert result.ok and f"built: {root / 'docs' / 'build' / 'index.html'}" in result.output


def test_docs_without_a_docs_project_use_the_package_and_refusals_pass(tmp_path, julia):
    root = _package(tmp_path / "Calc")
    (root / "docs").mkdir()
    (root / "docs" / "make.jl").write_text("using Documenter\n")
    julia["packages"] = {"docs": {"Documenter"}}
    julia["run"] = (1, "ERROR: missing docstring\n")
    context = light_context(tmp_path, project_root=root)
    result = run(context, action="docs")
    assert not result.ok and result.output.startswith("Documenter exit code 1\n") and "built" not in result.output
    assert julia["calls"][0][1]["project"] == root
    julia["refusal"] = ToolResult.failure("denied")
    for action in ("docs", "aqua", "jet", "format_check"):
        julia["packages"] = {"docs": {"Documenter"}} if action == "docs" else {"Aqua", "JET", "JuliaFormatter"}
        assert run(context, action=action).output == "ERROR: denied"
