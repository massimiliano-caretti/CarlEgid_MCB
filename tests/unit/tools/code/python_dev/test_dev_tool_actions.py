"""
L5.3c - the python_dev tool (engine/tools/code/python_dev/dev_tool.py), every external program faked: the sandboxed
run (_execute) answers per program with the output the real one prints, the optional programs are "installed" per
test. Covered: env status / changes, types with mypy / pyright, profile (cProfile, py-spy, scalene), memory, debug,
quality with radon + vulture, audit, upgrade with pyupgrade on copies, package check / inspect / build, notebook lint,
docs build (MkDocs / Sphinx), coverage, a refused run, the sandbox plan of _execute and the permission texts.
"""

from __future__ import annotations

import asyncio
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.python_pack import project, runners
from engine.tools.code.python_dev import dev_tool
from engine.tools.code.python_dev.dev_tool import PythonDevTool
from engine.tools.framework.base import ToolResult

PYTHON = "/opt/agent/bin/python"


class Run(SimpleNamespace):
    def note(self):
        return getattr(self, "extra", "")


class Programs:
    """The fake _execute: `answers[name]` = (code, output) or a callable(argv) -> (code, output)."""

    def __init__(self):
        self.answers, self.calls, self.refuse = {}, [], set()
        self.refuse_if = lambda argv: False

    async def __call__(self, tool, arguments, context, argv, cwd, **kwargs):
        name = Path(argv[0]).name
        key = argv[2] if name == "python" and argv[1] == "-m" else (argv[1] if name == "python" else name)
        self.calls.append({"argv": argv, "cwd": cwd, **kwargs})
        if key in self.refuse or name in self.refuse or self.refuse_if(argv):
            return None, ToolResult.failure("refused by the user")
        answer = self.answers.get(key, self.answers.get(name, (0, "")))
        code, output = answer(argv) if callable(answer) else answer
        return Run(code=code, output=output), None


def driver(payload: dict) -> str:
    return "noise\n" + runners.RESULT_PREFIX + json.dumps(payload)


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "calc.py").write_text("def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n",
                                          encoding="utf-8")
    statuses = []

    async def status(text):
        statuses.append(text)

    settings = SimpleNamespace(agent=SimpleNamespace(python_executable=PYTHON), python=None)
    context = SimpleNamespace(services=SimpleNamespace(settings=settings), project_root=root, code_root=root,
                              workspace=tmp_path / "ws", status=status)
    context.workspace.mkdir()
    installed: set[str] = set()
    monkeypatch.setattr(project, "find_program",
                        lambda target, *a: f"/usr/bin/{target.split('|')[0]}" if target.split("|")[0] in installed
                        or target in installed else None)
    monkeypatch.setattr(dev_tool, "_inside", lambda raw, context: (root / raw).resolve())
    fake = Programs()
    monkeypatch.setattr(PythonDevTool, "_execute", lambda self, *a, **k: fake(self, *a, **k))
    return SimpleNamespace(root=root, context=context, installed=installed, programs=fake, statuses=statuses)


def run(env, **arguments) -> ToolResult:
    return asyncio.run(PythonDevTool().run(arguments, env.context))


def argvs(env):
    return [c["argv"] for c in env.programs.calls]


# --------------------------------------------------------------------------- #
# env
# --------------------------------------------------------------------------- #

def test_env_status_pip_check_and_refusal(env):
    (env.root / "requirements.txt").write_text("requests\n", encoding="utf-8")
    status = run(env, action="env")
    assert "Manager: pip" in status.output and "(no project environment: the agent's interpreter)" in status.output
    assert "Dependency conflicts (pip check): none" in status.output
    env.programs.refuse.add("pip")
    assert run(env, action="env").output == "ERROR: refused by the user"


def test_env_changes_per_manager(env):
    (env.root / "requirements.txt").write_text("requests\n", encoding="utf-8")
    env.programs.answers["pip"] = (0, "Successfully installed requests")
    synced = run(env, action="env", operation="sync")
    assert synced.ok and argvs(env)[-1] == [PYTHON, "-m", "pip", "install", "-r", "requirements.txt"]
    assert env.programs.calls[-1]["host"] is True and "Exit code: 0" in synced.output
    assert env.statuses and env.statuses[-1].startswith("Python environment:")
    added = run(env, action="env", operation="add", packages=["-e", "rich"])
    assert added.ok and argvs(env)[-1] == [PYTHON, "-m", "pip", "install", "rich"]      # '-e' is not a package
    locked = run(env, action="env", operation="lock")
    assert not locked.ok and "pip has no lockfile" in locked.output
    assert not run(env, action="env", operation="explode").ok
    (env.root / "uv.lock").write_text("", encoding="utf-8")
    env.installed.add("uv")
    env.programs.answers["uv"] = (1, "error: lock out of date")
    status = run(env, action="env")
    assert "Manager: uv (/usr/bin/uv)" in status.output
    failed = run(env, action="env", operation="sync")
    assert not failed.ok and argvs(env)[-1] == ["/usr/bin/uv", "sync"] and "lock out of date" in failed.output
    env.programs.refuse.add("uv")
    assert not run(env, action="env", operation="lock").ok


def test_env_create_without_a_manager(env, monkeypatch):
    monkeypatch.setattr(dev_tool.shutil, "which", lambda name: "/usr/bin/python3")
    nothing = run(env, action="env", operation="sync")
    assert not nothing.ok and "nothing to install from" in nothing.output
    assert run(env, action="env", operation="create").ok
    assert argvs(env)[-1] == ["/usr/bin/python3", "-m", "venv", ".venv"]


# --------------------------------------------------------------------------- #
# types
# --------------------------------------------------------------------------- #

def test_types_with_mypy(env):
    env.installed.add("mypy")
    calc = env.root / "pkg" / "calc.py"
    env.programs.answers["mypy"] = (1, f'{calc}:2: error: Unsupported operand  [operator]\n'
                                       'note: hint: "pip install types-requests"\nFound 1 error\n')
    result = run(env, action="types", strict=True)
    assert "mypy --strict: 1 problems (exit 1)" in result.output and "types-requests" in result.output
    assert "--strict" in argvs(env)[-1] and "Public functions missing annotations" in result.output
    env.programs.answers["mypy"] = (2, "mypy: crashed hard")
    assert "crashed hard" in run(env, action="types").output
    env.programs.refuse.add("mypy")
    assert not run(env, action="types").ok


def test_types_with_pyright(env):
    env.installed.add("pyright")
    report = {"generalDiagnostics": [{"file": str(env.root / "pkg" / "calc.py"), "severity": "error",
                                      "rule": "reportX", "message": "bad\nmore", "range": {"start": {"line": 0}}}],
              "summary": {"errorCount": 1, "warningCount": 0, "filesAnalyzed": 1}}
    env.programs.answers["pyright"] = (1, json.dumps(report))
    result = run(env, action="types", operation="pyright")
    assert result.output.startswith("pyright: 1 errors, 0 warnings in 1 files")
    assert "pkg/calc.py:1 error [reportX]: bad" in result.output
    assert not [p for p in env.context.workspace.iterdir() if p.name.startswith("pyright-")]   # temp config removed
    env.programs.answers["pyright"] = (3, "node not found")               # no JSON at all: not "0 errors"
    failed = run(env, action="types", operation="pyright")
    assert not failed.ok and "pyright did not run: node not found" in failed.output
    env.programs.refuse.add("pyright")
    assert not run(env, action="types", operation="pyright").ok


# --------------------------------------------------------------------------- #
# profile / memory / debug
# --------------------------------------------------------------------------- #

ROW = {"cumtime": 0.5, "tottime": 0.25, "calls": 3, "function": "add", "file": "pkg/calc.py", "line": 1}


def test_profile_cprofile(env):
    env.programs.answers["-c"] = (0, driver({"exit": 0, "total": 0.5, "rows": [ROW], "by_self": [ROW]}))
    result = run(env, action="profile", target="pkg/calc.py --n 3")
    assert result.ok and "cProfile of pkg/calc.py (exit 0): total 0.5000 s" in result.output
    assert "add (pkg/calc.py:1)" in result.output and result.files == []
    argv = argvs(env)[-1]
    assert argv[3:5] == ["script", "pkg/calc.py"] and json.loads(argv[-1]) == ["--n", "3"]
    env.programs.answers["-c"] = (1, "Traceback: boom")
    assert "did not finish (exit 1)" in run(env, action="profile", target="pkg/calc.py").output
    env.programs.refuse.add("-c")
    assert not run(env, action="profile", target="pkg/calc.py").ok


def test_profile_py_spy_and_scalene(env):
    assert "cProfile (built in) works now" in run(env, action="profile", operation="py-spy", target="a.py").output
    env.installed.update({"py-spy", "scalene"})

    def writes(argv):
        Path(argv[argv.index("-o") + 1]).write_text("{}", encoding="utf-8")
        return 0, "sampled"

    env.programs.answers["py-spy"] = writes
    spied = run(env, action="profile", operation="py-spy", target="-m pkg.calc")
    assert spied.ok and spied.files[0].name.endswith(".speedscope.json")
    assert argvs(env)[-1][-3:] == [PYTHON, "-m", "pkg.calc"]
    scaled = run(env, action="profile", operation="scalene", target="-m pkg.calc --x 1")
    assert not scaled.ok and "profile: not written" in scaled.output
    assert argvs(env)[-1][-5:] == ["-m", "pkg.calc", "---", "--x", "1"]
    env.programs.refuse.add("scalene")
    assert not run(env, action="profile", operation="scalene", target="a.py").ok


def test_memory_and_debug(env):
    env.programs.answers["-c"] = (0, driver({"exit": 0, "peak_kib": 12.5, "current_kib": 1.0,
                                             "rows": [{"kib": 4.0, "blocks": 9, "where": "pkg/calc.py:2"}]}))
    memory = run(env, action="memory", target="pkg/calc.py")
    assert "peak 12.5 KiB" in memory.output and "9 blocks  pkg/calc.py:2" in memory.output
    assert not run(env, action="debug", target="pkg/calc.py").ok                     # no breakpoint
    env.programs.answers["-c"] = (0, driver({"transcript": "  > calc.py(2)add()\n"}))
    debugged = run(env, action="debug", target="pkg/calc.py", breakpoints=["pkg/calc.py:2"], commands=["p a"])
    assert debugged.output.startswith("pdb on pkg/calc.py (commands: break pkg/calc.py:2;")
    assert debugged.output.endswith("> calc.py(2)add()")
    env.programs.answers["-c"] = (1, "")
    assert "did not finish" in run(env, action="memory", target="pkg/calc.py").output
    assert "debugger did not finish" in run(env, action="debug", target="a.py", breakpoints=["a.py:1"]).output
    env.programs.refuse.add("-c")
    assert not run(env, action="memory", target="a.py").ok
    assert not run(env, action="debug", target="a.py", breakpoints=["a.py:1"]).ok
    assert run(env, action="memory", target="  ").output == "ERROR: empty target"


# --------------------------------------------------------------------------- #
# quality / audit / upgrade
# --------------------------------------------------------------------------- #

def test_quality_with_radon_and_vulture(env):
    env.installed.update({"radon", "vulture"})
    calc = str(env.root / "pkg" / "calc.py")
    env.programs.answers["radon"] = lambda argv: (0, json.dumps(
        {calc: [{"name": "add", "lineno": 1, "complexity": 9, "rank": "B"},
                {"name": "sub", "lineno": 5, "complexity": 1, "rank": "A"}]}) if argv[1] == "cc" else
        json.dumps({calc: {"mi": 55.0, "rank": "A"}}))
    env.programs.answers["vulture"] = (3, f"{calc}:5: unused function 'sub' (60% confidence)\n")
    result = run(env, action="quality")
    assert "pkg/calc.py:1 add (B)" in result.output and "sub (A)" not in result.output
    assert "pkg/calc.py: MI 55.0 (A)" in result.output
    assert "unused function 'sub' (60% confidence)" in result.output and "1 files analysed" in result.output
    env.programs.refuse.add("vulture")
    assert not run(env, action="quality").ok
    env.programs.refuse = {"radon"}
    assert not run(env, action="quality").ok
    assert run(env, action="quality", paths="nowhere").output == "ERROR: no Python files to analyse"


def test_audit(env):
    assert not run(env, action="audit").ok                                        # pip-audit missing
    env.installed.add("pip-audit")
    assert "nothing to audit" in run(env, action="audit").output
    (env.root / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    found = {"dependencies": [{"name": "jinja2", "version": "2.0", "vulns": [
        {"id": "GHSA-1", "fix_versions": ["3.1"], "severity": "high"}]}]}
    env.programs.answers["pip-audit"] = (1, json.dumps(found))
    result = run(env, action="audit")
    assert "pip-audit ." in result.output and "jinja2 2.0: GHSA-1" in result.output and "fixed in 3.1" in result.output
    assert env.programs.calls[-1]["network"] is True and "PyPI" in env.statuses[-1]
    (env.root / "requirements.txt").write_text("jinja2\n", encoding="utf-8")
    env.programs.answers["pip-audit"] = (2, "no json here")
    assert "did not answer (exit 2)" in run(env, action="audit").output
    assert argvs(env)[-1][-2:] == ["-r", "requirements.txt"]
    env.programs.refuse.add("pip-audit")
    assert not run(env, action="audit").ok


def test_upgrade_with_pyupgrade_on_copies(env, monkeypatch):
    from engine.coding.workspace import environment

    env.installed.add("pyupgrade")
    monkeypatch.setattr(environment, "collect_facts", lambda root, python: SimpleNamespace(versions={"python": (3, 11)}))

    def rewrite(argv):
        for name in argv[2:]:
            text = Path(name).read_text(encoding="utf-8")
            Path(name).write_text(text.replace("return a + b", "return b + a"), encoding="utf-8")
        return 1, ""

    env.programs.answers["pyupgrade"] = rewrite
    result = run(env, action="upgrade")
    assert "pyupgrade --py311-plus" in result.output and "-    return a + b\n+    return b + a" in result.output
    assert (env.root / "pkg" / "calc.py").read_text(encoding="utf-8").count("a + b") == 1      # the original stays
    monkeypatch.setattr(environment, "collect_facts", lambda root, python: SimpleNamespace(versions={}))
    env.programs.answers["pyupgrade"] = (0, "")
    plain = run(env, action="upgrade")
    assert "--py38-plus" in plain.output and plain.output.endswith("no change")
    env.programs.refuse.add("pyupgrade")
    assert not run(env, action="upgrade").ok


# --------------------------------------------------------------------------- #
# package / notebook / docs / coverage
# --------------------------------------------------------------------------- #

def _wheel(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("calc/__init__.py", "")
        archive.writestr("calc-1.0.dist-info/METADATA", "Name: calc\nVersion: 1.0\nRequires-Python: >=3.9\n")
    return path


def test_package_check_inspect_and_build(env):
    assert "no pyproject.toml" in run(env, action="package").output
    assert run(env, action="package", operation="inspect").output.startswith("ERROR: inspect needs the path")
    _wheel(env.root / "calc-1.0-py3-none-any.whl")
    inspected = run(env, action="package", operation="inspect", path="calc-1.0-py3-none-any.whl")
    assert inspected.ok and "calc" in inspected.output
    assert not run(env, action="package", operation="build").ok                     # build missing
    env.installed.add("build")

    def builds(argv):
        (env.root / "dist").mkdir(exist_ok=True)
        _wheel(env.root / "dist" / "calc-1.0-py3-none-any.whl")
        return 0, "Successfully built"

    env.programs.answers["build"] = builds
    built = run(env, action="package", operation="build")
    assert built.ok and "python -m build: exit 0" in built.output and "twine upload only after" in built.output
    assert env.programs.calls[-1]["network"] is True
    env.programs.answers["build"] = (1, "backend failed")
    assert not run(env, action="package", operation="build").ok
    env.programs.refuse.add("build")
    assert not run(env, action="package", operation="build").ok


def test_notebook_lint(env):
    (env.root / "nb.ipynb").write_text(json.dumps({"cells": [], "metadata": {}}), encoding="utf-8")
    assert run(env, action="notebook", path="nb.txt").output == "ERROR: path must be an .ipynb notebook"
    assert not run(env, action="notebook", path="nb.ipynb", operation="lint").ok   # nbqa missing
    env.installed.add("nbqa")
    env.programs.answers["nbqa"] = (1, "nb.ipynb:cell_1:1:1: F401 unused import")
    assert "nbqa ruff: exit 1" in run(env, action="notebook", path="nb.ipynb", operation="lint").output
    env.programs.refuse.add("nbqa")
    assert not run(env, action="notebook", path="nb.ipynb", operation="lint").ok


def test_docs_build_mkdocs_and_sphinx(env):
    assert "no docs configuration" in run(env, action="docs", operation="build").output
    (env.root / "docs").mkdir()
    (env.root / "docs" / "conf.py").write_text("project = 'x'\n", encoding="utf-8")
    assert "sphinx" in run(env, action="docs", operation="build").output.lower()        # sphinx-build missing
    env.installed.add("sphinx-build")
    sphinx = run(env, action="docs", operation="build")
    assert sphinx.ok and sphinx.output.startswith("sphinx-build: exit 0")
    assert argvs(env)[-1][1:4] == ["-b", "html", "-q"]
    (env.root / "mkdocs.yml").write_text("site_name: x\n", encoding="utf-8")
    env.installed.add("mkdocs")
    env.programs.answers["mkdocs"] = (1, "Config error")
    mkdocs = run(env, action="docs", operation="build")
    assert not mkdocs.ok and "mkdocs: exit 1" in mkdocs.output
    env.programs.refuse.add("mkdocs")
    assert not run(env, action="docs", operation="build").ok


def test_coverage(env, monkeypatch):
    monkeypatch.setattr(project, "importable", lambda python, modules: frozenset({"pytest"}))
    assert not run(env, action="coverage").ok
    monkeypatch.setattr(project, "importable", lambda python, modules: frozenset({"pytest", "coverage"}))
    calc = str(env.root / "pkg" / "calc.py")
    report = {"totals": {"percent_covered": 75.0}, "files": {
        calc: {"summary": {"percent_covered": 50.0}, "missing_lines": [5, 6]},
        str(env.root / "pkg" / "full.py"): {"summary": {"percent_covered": 100.0}, "missing_lines": []}}}

    def coverage(argv):
        if argv[3] == "json":
            Path(argv[-1]).write_text(json.dumps(report), encoding="utf-8")
            return 0, ""
        return 0, "....\n4 passed in 0.1s"

    env.programs.answers["coverage"] = coverage
    result = run(env, action="coverage")
    assert result.output.startswith("Coverage: 75.0% (tests: 4 passed in 0.1s)")
    assert "50.0%  pkg/calc.py  missing: 5-6" in result.output and "full.py" not in result.output
    assert not [p for p in env.context.workspace.iterdir() if p.name.startswith("coverage-")]
    env.programs.answers["coverage"] = (5, "")
    assert "no coverage data" in run(env, action="coverage").output
    env.programs.refuse.add("coverage")
    assert not run(env, action="coverage").ok


def test_coverage_json_step_refused(env, monkeypatch):
    monkeypatch.setattr(project, "importable", lambda python, modules: frozenset({"pytest", "coverage"}))
    env.programs.refuse_if = lambda argv: "json" in argv
    assert run(env, action="coverage").output == "ERROR: refused by the user"


# --------------------------------------------------------------------------- #
# The run itself and the permission texts
# --------------------------------------------------------------------------- #

def test_execute_plans_the_sandbox_and_settles_the_net(tmp_path, monkeypatch):
    from engine.sandbox import core as sandbox
    from engine.security.guards import deletion_runtime

    plans, settled = [], []

    class Net:
        async def settle(self):                                         # idempotent, as the real one
            if not settled:
                settled.append(True)
            return "nothing deleted"

    async def open_net(tool, arguments, context, plan):
        return (Net() if plan.get("network") else None), None

    async def run_sandboxed(plan, argv, cwd, timeout, workspace=None, label=""):
        return Run(code=0, output=f"ran {label}")

    monkeypatch.setattr(sandbox.plan, "plan_for", lambda context, **kw: plans.append(kw) or kw)
    monkeypatch.setattr(sandbox.runner, "run_sandboxed", run_sandboxed)
    monkeypatch.setattr(deletion_runtime, "open_net", open_net)
    context = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(python=SimpleNamespace(timeout_s=5))),
                              workspace=tmp_path)
    tool = PythonDevTool()
    script, refusal = asyncio.run(tool._execute({}, context, ["python", "a.py"], tmp_path, network=False))
    assert refusal is None and script.output == "ran python_dev" and not hasattr(script, "deletion_note")
    assert plans[0]["purpose"] == sandbox.PURPOSE_SCRIPT and plans[0]["timeout_s"] == 5.0
    host, _ = asyncio.run(tool._execute({}, context, ["uv", "sync"], tmp_path, host=True, label="uv sync"))
    assert plans[1]["purpose"] == sandbox.PURPOSE_INSTALL and plans[1]["isolate"] is False
    assert host.deletion_note == "nothing deleted" and settled == [True]
    asyncio.run(tool._execute({}, context, ["pip-audit"], tmp_path, network=True, network_reason="advisories"))
    assert plans[2]["network"] is True and plans[2]["network_reason"] == "advisories"

    async def refuse(*args):
        return None, ToolResult.failure("network refused")

    monkeypatch.setattr(deletion_runtime, "open_net", refuse)
    none, refused = asyncio.run(tool._execute({}, context, ["x"], tmp_path))
    assert none is None and refused.output == "ERROR: network refused"


def test_static_actions_without_optional_programs(env):
    (env.root / "pkg" / "svc.py").write_text("import time\n\n\nasync def f():\n    time.sleep(1)\n",
                                             encoding="utf-8")
    quality = run(env, action="quality")
    assert "radon not installed" in quality.output and "vulture is not installed" in quality.output
    assert "blocking time.sleep()" in run(env, action="async").output
    assert run(env, action="docs").output.startswith("Docstring coverage: 0/5")
    assert "pyupgrade is not installed" in run(env, action="upgrade").output
    assert "No type checker installed here" in run(env, action="types").output
    assert run(env, action="nope").output.startswith("ERROR: unknown action 'nope'")
    (env.root / "Pipfile").write_text("", encoding="utf-8")
    assert "pipenv" in run(env, action="env").output and not run(env, action="env", operation="sync").ok


def test_notebook_to_script(env, tmp_path):
    (env.root / "nb.ipynb").write_text(json.dumps({"metadata": {}, "cells": [
        {"cell_type": "code", "source": "x = 1"}]}), encoding="utf-8")
    made = run(env, action="notebook", path="nb.ipynb")
    assert made.ok and (env.root / "nb.py").read_text(encoding="utf-8").strip().endswith("x = 1")
    assert "nothing is overwritten" in run(env, action="notebook", path="nb.ipynb").output
    outside = run(env, action="notebook", path="nb.ipynb", output="../../elsewhere.py")
    assert not outside.ok and "inside the project" in outside.output


def test_tail_outputs_and_texts(env):
    tool = PythonDevTool()
    tail = tool._tail(Run(code=0, output="\n".join(str(i) for i in range(50)), extra="sandbox note"), 3)
    assert tail == "47\n48\n49\nsandbox note"
    assert tool._tail(Run(code=0, output=None)) == ""
    assert tool.permission_plan({"action": "package", "operation": "build"}, env.context) is None
    assert tool.requires_confirmation({"action": "env", "operation": "add"}, env.context)
    assert not tool.requires_confirmation({"action": "env"}, env.context)
    assert tool.permission_plan({"action": "docs", "operation": "coverage"}, env.context).skip
    assert tool.permission_summary({"action": "env", "operation": "add", "packages": ["rich", "httpx"]}) == \
        "Python env: add rich, httpx"
    assert tool.permission_summary({"action": "types"}) == "Python types: -"
    big = "x" * (dev_tool.MAX_OUTPUT_CHARS * 2)
    env.programs.answers["pip"] = (1, big)
    assert len(run(env, action="env").output) <= dev_tool.MAX_OUTPUT_CHARS + 200
