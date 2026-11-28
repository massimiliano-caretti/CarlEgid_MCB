"""
Type checkers of the batch-end static checks (engine/coding/verification/type_checks.py; coding review 2026-10-12
item 14, R1 B2 and D-f): mypy and pyright on the changed Python files from the standard level when the project
configures them (agent.type_checks), new problems only, their errors blocking; the project's own pyright only in a
trusted project; the new_warnings_on_changed_lines number of the static card.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from engine.coding.verification import type_checks
from engine.coding.verification.static_checks import StaticChecker, outcome_findings
from engine.coding.verification.type_checks import due, parse_pyright, pyright_configured


def write(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def test_pyright_configuration_detection(tmp_path):
    assert pyright_configured(write(tmp_path / "a", {"pyrightconfig.json": "{}"}))
    assert pyright_configured(write(tmp_path / "b", {"pyproject.toml": "[tool.pyright]\nstrict = []\n"}))
    assert not pyright_configured(write(tmp_path / "c", {"pyproject.toml": "[tool.ruff]\n"}))
    assert not pyright_configured(tmp_path / "missing")


def test_parse_pyright_reads_general_diagnostics(tmp_path):
    root = tmp_path / "proj"
    output = json.dumps({"generalDiagnostics": [
        {"file": str(root / "pkg" / "a.py"), "severity": "error", "message": "Type \"str\" is not assignable\n  details",
         "range": {"start": {"line": 4, "character": 2}}, "rule": "reportAssignmentType"},
        {"file": str(root / "b.py"), "severity": "warning", "message": "Unused import", "range": {"start": {"line": 0}},
         "rule": "reportUnusedImport"},
        {"file": str(root / "b.py"), "severity": "information", "message": "hint", "range": {"start": {"line": 1}}}]})
    problems = parse_pyright("No configuration file found.\n" + output, root, root)
    assert [(p.file, p.line, p.code, p.severity, p.message) for p in problems] == [
        ("pkg/a.py", 5, "reportAssignmentType", "error", 'Type "str" is not assignable'),
        ("b.py", 1, "reportUnusedImport", "warning", "Unused import")]
    assert parse_pyright("not json", root, root) == []


def test_due_follows_the_configured_level():
    cases = [("standard", "standard", True), ("thorough", "standard", True), ("light", "standard", False),
             ("standard", "thorough", False), ("thorough", "thorough", True), ("standard", "off", False),
             ("thorough", "off", False), ("standard", "", True)]
    for level, wanted, expected in cases:
        assert due(SimpleNamespace(level=level, type_checks=wanted)) is expected, (level, wanted)


def test_mypy_and_pyright_run_from_standard_when_the_project_configures_them(tmp_path, monkeypatch):
    root = write(tmp_path / "proj", {"mypy.ini": "[mypy]\nstrict = True\n", "a.py": "x: int = 1\n"})
    monkeypatch.setattr(type_checks, "program", lambda checker, name: f"/opt/fake/{name}")
    checker = StaticChecker(root, level="standard", python=sys.executable, work_dir=tmp_path / "work")
    tools = checker.project_tools(["a.py", "notes.txt"])
    assert [(tool.name, files) for tool, files in tools] == [("mypy", ["a.py"])]
    assert tools[0][0].command[0] == "/opt/fake/mypy" and tools[0][0].command[-1] == "a.py"
    checker.type_checks = "thorough"                                        # as before: thorough only
    assert checker.project_tools(["a.py"]) == []
    checker.level = "thorough"
    assert [tool.name for tool, _ in checker.project_tools(["a.py"])] == ["mypy"]
    checker.type_checks = "off"
    assert checker.project_tools(["a.py"]) == []
    write(root, {"pyrightconfig.json": "{}"})
    checker.type_checks, checker.level = "standard", "standard"
    assert [tool.name for tool, _ in checker.project_tools(["a.py"])] == ["mypy", "pyright"]
    assert checker.project_tools(["a.py"])[1][0].command[:2] == ["/opt/fake/pyright", "--outputjson"]
    assert StaticChecker(root, level="light", python=sys.executable).project_tools(["a.py"]) == []


def test_the_projects_own_pyright_runs_only_in_a_trusted_project(tmp_path, monkeypatch):
    root = write(tmp_path / "proj", {"pyrightconfig.json": "{}", "a.py": "x = 1\n", "node_modules/.bin/pyright": "#!/bin/sh\n"})
    monkeypatch.setattr(type_checks, "_sibling_or_path", lambda name, python="": None)
    monkeypatch.setattr("engine.coding.language_packs.toolchains.find_program", lambda name, root, local=True: "")
    untrusted = StaticChecker(root, level="standard", python=sys.executable, local_tools=lambda: False)
    assert untrusted.project_tools(["a.py"]) == [] and "pyright" in untrusted.untrusted
    trusted = StaticChecker(root, level="standard", python=sys.executable, local_tools=lambda: True)
    [(tool, files)] = trusted.project_tools(["a.py"])
    assert tool.command[0] == str(root / "node_modules" / ".bin" / "pyright") and files == ["a.py"]


def test_pyright_errors_on_the_changed_code_are_new_blocking_problems(tmp_path, monkeypatch):
    root = write(tmp_path / "proj", {"pyrightconfig.json": "{}", "a.py": "x: int = 'BAD'\n"})
    monkeypatch.setattr(type_checks, "program", lambda checker, name: "/opt/fake/pyright")

    async def execute(command, cwd, timeout, env):
        if "--outputjson" not in command:
            return 0, "[]"                                                   # the per-file linter: nothing
        text = (Path(cwd) / "a.py").read_text(encoding="utf-8")
        diagnostics = [{"file": str(Path(cwd) / "a.py"), "severity": "error", "rule": "reportAssignmentType",
                        "message": 'Type "str" is not assignable to "int"', "range": {"start": {"line": 0}}}] if "BAD" in text else []
        return (1 if diagnostics else 0), json.dumps({"generalDiagnostics": diagnostics})

    checker = StaticChecker(root, level="standard", python=sys.executable, executor=execute, work_dir=tmp_path / "work")
    outcome = asyncio.run(checker.check(["a.py"], {"a.py": "x: int = 1\n"}, allowance=lambda: 60.0))
    assert "pyright" in outcome.checked
    [problem] = [p for p in outcome.new if p.tool == "pyright"]
    assert (problem.file, problem.line, problem.code, problem.severity) == ("a.py", 1, "reportAssignmentType", "error")
    assert any(f.kind == "static_error" and f.blocking for f in outcome_findings(outcome))
    card = outcome.to_dict()
    assert card["errors"] >= 1 and card["new_warnings_on_changed_lines"] == len(outcome.warnings)
