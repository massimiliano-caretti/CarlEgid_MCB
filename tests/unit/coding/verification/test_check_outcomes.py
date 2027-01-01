"""
F111: every deterministic check (static checks, security gate, mutation testing, SBOM) tells apart a pass, findings,
a missing / not applicable tool ("not_run", never "passed") and a timeout, on a tiny sample project in tmp_path.
Real installed tools where present (ruff, bash, pytest), stub programs on a fake bin folder otherwise. No model, no
GPU, no network.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.verification import check_status as S
from engine.coding.verification.mutation import MutationTester
from engine.coding.verification.mutation import tester as tester_module
from engine.coding.verification.security import gate as gate_module
from engine.coding.verification.security_gate import SecurityGate, build_sbom, project_dependencies
from engine.coding.verification.static_checks import StaticChecker
from engine.coding.verification.static_checks import checker as checker_module

CLEAN = "def add(a, b):\n    return a + b\n"
UNDEFINED = "def add(a, b):\n    return a + c\n"
EVAL_INPUT = "def run():\n    return eval(input())\n"


def run(coro):
    return asyncio.run(coro)


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


@pytest.fixture()
def fakebin(tmp_path):
    """A bin folder with a `python` that is the real interpreter: tools found next to it are the stubs."""
    folder = tmp_path / "fakebin"
    folder.mkdir()
    (folder / "python").symlink_to(sys.executable)
    return folder


def stub(folder: Path, name: str, body: str) -> Path:
    """A fake program: a small Python script (prints JSON, sleeps, fails...)."""
    path = folder / name
    path.write_text(f"#!{sys.executable}\nimport sys, time, json\n{body}\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_status_merge_and_reasons():
    statuses: dict[str, str] = {}
    S.record(statuses, "ruff", S.PASSED)
    S.record(statuses, "ruff", S.NOT_RUN)                 # one file without a verdict: no longer a pass
    assert statuses["ruff"] == S.NOT_RUN
    S.record(statuses, "ruff", S.status_of_reason("did not finish in 30 s"))
    assert statuses["ruff"] == S.TIMEOUT
    S.record(statuses, "ruff", S.FINDINGS)
    S.record(statuses, "ruff", S.PASSED)
    assert statuses["ruff"] == S.FINDINGS
    assert S.status_of_reason("exit code 2 with no readable result") == S.NOT_RUN
    assert S.timed_out(-1, "Timed out after 3 seconds: process terminated.") and not S.timed_out(1, "Timed out")


# --------------------------------------------------------------------------- #
# Static checks (real ruff and bash; stubs for the timeout)
# --------------------------------------------------------------------------- #

def _static(root: Path, python: str = "", allowance: float = 60.0, files=("app.py",)):
    checker = StaticChecker(root, level="standard", python=python, work_dir=root.parent / "work")
    return run(checker.check(list(files), {f: None for f in files}, allowance=lambda: allowance))


@pytest.mark.skipif(not checker_module.ruff_executable(sys.executable), reason="ruff not installed")
@pytest.mark.parametrize("text, expected", [(CLEAN, S.PASSED), (UNDEFINED, S.FINDINGS)])
def test_static_ruff_pass_and_findings(tmp_path, text, expected):
    root = write(tmp_path / "proj", {"app.py": text})
    outcome = _static(root, sys.executable)
    assert outcome.statuses["ruff"] == expected and "ruff" in outcome.checked
    assert outcome.to_dict()["statuses"]["ruff"] == expected
    assert bool(outcome.errors) == (expected == S.FINDINGS)


def test_static_missing_linter_is_not_run(tmp_path, fakebin, monkeypatch):
    monkeypatch.setattr(checker_module, "ruff_executable", lambda *a: None)
    monkeypatch.setattr(checker_module, "_sibling_or_path", lambda *a: None)
    monkeypatch.setattr(checker_module.shutil, "which", lambda *a, **k: None)
    root = write(tmp_path / "proj", {"app.py": UNDEFINED, "run.sh": "echo hi\n"})
    outcome = _static(root, str(fakebin / "python"), files=("app.py", "run.sh"))
    assert outcome.statuses["ruff or pyflakes"] == S.NOT_RUN and "ruff or pyflakes" in outcome.missing
    assert outcome.statuses["bash"] == S.NOT_RUN and "shellcheck" in outcome.missing
    assert "ruff" not in outcome.checked and "pyflakes" not in outcome.checked     # never listed as run
    assert S.PASSED not in {outcome.statuses[m] for m in outcome.missing}


def test_static_configured_but_missing_type_checker_is_not_run(tmp_path):
    root = write(tmp_path / "proj", {"app.py": CLEAN, "mypy.ini": "[mypy]\n"})
    checker = StaticChecker(root, level="standard", python=str(tmp_path / "nowhere" / "python"),
                            work_dir=tmp_path / "work")
    if checker_module.shutil.which("mypy"):
        pytest.skip("mypy installed")
    outcome = run(checker.check(["app.py"], {"app.py": None}, allowance=lambda: 60.0))
    assert outcome.statuses.get("mypy") == S.NOT_RUN and "mypy" in outcome.missing


def test_static_timeout_is_timeout(tmp_path, fakebin, monkeypatch):
    stub(fakebin, "ruff", "time.sleep(30)")
    monkeypatch.setattr(checker_module, "MIN_CHECK_S", 0.1)
    root = write(tmp_path / "proj", {"app.py": CLEAN})
    outcome = _static(root, str(fakebin / "python"), allowance=1.0)
    assert outcome.statuses["ruff"] == S.TIMEOUT
    assert any("did not finish" in reason for reason in outcome.skipped)


def test_static_unreadable_output_is_not_run(tmp_path, fakebin):
    stub(fakebin, "ruff", "print('Traceback: boom'); sys.exit(2)")
    root = write(tmp_path / "proj", {"app.py": CLEAN})
    outcome = _static(root, str(fakebin / "python"))
    assert outcome.statuses["ruff"] == S.NOT_RUN and "ruff" not in outcome.checked


# --------------------------------------------------------------------------- #
# Security gate: SAST (built-in + bandit) and dependency audit (pip-audit)
# --------------------------------------------------------------------------- #

BANDIT_CLEAN = "print(json.dumps({'results': []}))"
BANDIT_HIGH = ("print(json.dumps({'results': [{'test_id': 'B307', 'issue_severity': 'HIGH', 'issue_confidence': "
               "'HIGH', 'filename': sys.argv[-1], 'line_number': 2, 'code': '2     return eval(x)', "
               "'issue_text': 'Use of eval'}]}))")


def _gate(root: Path, python: str, allowance: float = 60.0, **changes):
    gate = SecurityGate(root, level="standard", python=python, work_dir=root.parent / "work",
                        external_secret_tools=False)
    return run(gate.check(changes or {"app.py": None}, allowance=lambda: allowance))


@pytest.mark.parametrize("script, expected", [(BANDIT_CLEAN, S.PASSED), (BANDIT_HIGH, S.FINDINGS)])
def test_sast_bandit_pass_and_findings(tmp_path, fakebin, script, expected):
    stub(fakebin, "bandit", script)
    root = write(tmp_path / "proj", {"app.py": "def run(x):\n    return x\n"})
    outcome = _gate(root, str(fakebin / "python"))
    assert outcome.statuses["bandit"] == expected and outcome.statuses["built-in rules"] == S.PASSED
    assert outcome.to_dict()["statuses"]["bandit"] == expected


def test_sast_builtin_findings_and_missing_bandit(tmp_path):
    if SecurityGate(tmp_path, python=sys.executable).tool("bandit"):
        pytest.skip("bandit installed")
    root = write(tmp_path / "proj", {"app.py": EVAL_INPUT})
    outcome = _gate(root, sys.executable)
    assert outcome.statuses["built-in rules"] == S.FINDINGS and outcome.findings()
    assert outcome.statuses["bandit"] == S.NOT_RUN and "bandit" in outcome.missing
    assert "bandit" not in outcome.checked                      # a missing tool is never listed as run


def test_sast_timeout_and_unreadable(tmp_path, fakebin, monkeypatch):
    monkeypatch.setattr(gate_module, "MIN_TOOL_S", 0.1)
    stub(fakebin, "bandit", "time.sleep(30)")
    root = write(tmp_path / "proj", {"app.py": CLEAN})
    outcome = _gate(root, str(fakebin / "python"), allowance=1.0)
    assert outcome.statuses["bandit"] == S.TIMEOUT
    assert any(item["what"] == "sast: bandit" and "did not finish" in item["why"] for item in outcome.not_run)
    stub(fakebin, "bandit", "print('crash'); sys.exit(2)")
    outcome = _gate(root, str(fakebin / "python"))
    assert outcome.statuses["bandit"] == S.NOT_RUN and "bandit" not in outcome.checked


PIP_AUDIT_CLEAN = "print(json.dumps({'dependencies': [{'name': 'requests', 'version': '2.0', 'vulns': []}]}))"
PIP_AUDIT_VULN = ("print(json.dumps({'dependencies': [{'name': 'requests', 'version': '2.0', 'vulns': [{'id': "
                  "'PYSEC-1', 'fix_versions': ['2.31'], 'description': 'leak'}]}]}))")


@pytest.mark.parametrize("script, expected", [(PIP_AUDIT_CLEAN, S.PASSED), (PIP_AUDIT_VULN, S.FINDINGS),
                                              ("time.sleep(30)", S.TIMEOUT)])
def test_dependency_audit_outcomes(tmp_path, fakebin, monkeypatch, script, expected):
    monkeypatch.setattr(gate_module, "MIN_TOOL_S", 0.1)
    stub(fakebin, "pip-audit", script)
    root = write(tmp_path / "proj", {"requirements.txt": "requests==2.0\n"})
    outcome = _gate(root, str(fakebin / "python"), allowance=1.5 if expected == S.TIMEOUT else 60.0,
                    **{"requirements.txt": None})
    assert outcome.statuses["pip-audit"] == expected
    assert bool(outcome.vulnerabilities) == (expected == S.FINDINGS)


def test_dependency_audit_missing_is_not_run(tmp_path, monkeypatch):
    monkeypatch.setattr(SecurityGate, "tool", lambda self, name: None)
    root = write(tmp_path / "proj", {"requirements.txt": "requests==2.0\n"})
    outcome = _gate(root, sys.executable, **{"requirements.txt": None})
    assert outcome.statuses["dependency audit"] == S.NOT_RUN
    assert any(item["what"] == "dependency audit" for item in outcome.not_run)


# --------------------------------------------------------------------------- #
# Mutation testing (real pytest on the sample; executor stubs for the edge cases)
# --------------------------------------------------------------------------- #

CALC = "def is_adult(age):\n    return age >= 18\n"
WEAK = "from calc import is_adult\n\n\ndef test_adult():\n    assert is_adult(30)\n"
STRONG = ("from calc import is_adult\n\n\ndef test_adult():\n    assert is_adult(18) is True\n"
          "    assert is_adult(17) is False\n")


def _tester(root: Path, tmp_path: Path, executor=None) -> MutationTester:
    from engine.coding.verification.frameworks import detect_framework

    framework = detect_framework(root, sys.executable, "")
    assert framework is not None and framework.name == "pytest"
    return MutationTester(root, framework, executor=executor, work_dir=tmp_path / "work")


@pytest.mark.parametrize("tests, expected", [(STRONG, S.PASSED), (WEAK, S.FINDINGS)])
def test_mutation_pass_and_findings(tmp_path, tests, expected):
    root = write(tmp_path / "proj", {"calc.py": CALC, "tests/test_calc.py": tests})
    report = run(_tester(root, tmp_path).run({"calc.py": None}, max_mutants=8, budget_s=120))
    assert report.status == expected and report.to_dict()["status"] == expected, report.text_for_model()


def test_mutation_missing_runner_and_not_applicable(tmp_path):
    root = write(tmp_path / "proj", {"calc.py": CALC, "tests/test_calc.py": STRONG, "notes.md": "x\n"})

    async def missing(command, cwd, timeout, env):
        raise FileNotFoundError(command[0])

    report = run(_tester(root, tmp_path, missing).run({"calc.py": None}, budget_s=60))
    assert report.status == S.NOT_RUN and report.not_run == "the related tests could not be run"
    report = run(_tester(root, tmp_path).run({"notes.md": None}, budget_s=60))
    assert report.status == S.NOT_RUN and report.not_run.startswith("no mutable code")


def test_mutation_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(tester_module, "MIN_RUN_S", 0.2)
    slow = STRONG.replace("def test_adult():\n", "def test_adult():\n    import time\n    time.sleep(30)\n")
    root = write(tmp_path / "proj", {"calc.py": CALC, "tests/test_calc.py": slow})
    report = run(_tester(root, tmp_path).run({"calc.py": None}, budget_s=2.0))
    assert report.status == S.TIMEOUT and report.timed_out
    assert report.not_run == "the related tests did not finish in time"


def test_mutation_without_verdict_is_never_every_mutant_caught(tmp_path):
    root = write(tmp_path / "proj", {"calc.py": CALC, "tests/test_calc.py": STRONG})

    async def real_then_empty(command, cwd, timeout, env):
        from engine.sandbox.core.process import run_process

        if (Path(cwd) / "calc.py").read_text() == CALC:      # the unmutated copy: the real tests
            return await run_process(command, cwd, timeout, extra_env=env)
        return 0, ""                                          # a mutant: nothing ran, no verdict

    report = run(_tester(root, tmp_path, real_then_empty).run({"calc.py": None}, max_mutants=3, budget_s=60))
    assert report.mutants and report.score is None and report.status == S.NOT_RUN
    assert "Every mutant was caught" not in report.text_for_model() and "no mutant gave a verdict" in report.no_verdict()


# --------------------------------------------------------------------------- #
# SBOM (pure Python, no external program)
# --------------------------------------------------------------------------- #

def test_sbom_success_and_not_applicable(tmp_path):
    from engine.tools.code.quality_gate import GenerateSbomTool

    root = write(tmp_path / "proj", {"requirements.txt": "requests==2.31.0\nflask>=3\n"})
    sbom = build_sbom(root, project_dependencies(root))
    names = {c["name"] for c in sbom["components"]}
    assert sbom["bomFormat"] == "CycloneDX" and {"requests", "flask"} <= names
    assert any(c["purl"] == "pkg:pypi/requests@2.31.0" for c in sbom["components"])
    empty = write(tmp_path / "empty", {"main.py": CLEAN})
    context = SimpleNamespace(code_root=None, computer_access=False, restricted=True, workspace=tmp_path / "ws")
    result = run(GenerateSbomTool().run({"path": str(empty)}, context))
    assert not result.ok and "no dependency manifest" in result.output
    result = run(GenerateSbomTool().run({"path": str(root)}, context))
    assert result.ok and json.loads(Path(result.files[0]).read_text())["components"]
    assert os.path.dirname(result.files[0]) == str(tmp_path / "ws" / "outputs")


# --------------------------------------------------------------------------- #
# F111b: size of the standard-level mutation sample (agent.mutation_standard_mutants / mutation_standard_max_s)
# --------------------------------------------------------------------------- #

def _sample_sizes(tmp_path, monkeypatch, settings) -> list[tuple]:
    """The (max_mutants, budget_s) the final check of a standard turn that added tests asks the mutation run for."""
    from engine.coding.verification.loop_hooks import security_options
    from engine.coding.verification.session import VerificationSession
    from tests.unit.coding.verification.test_verification_core import (CALC_FIXED, TEST_CALC, edit, make_project,
                                                                        new_session)

    calls: list[tuple] = []

    async def record(self, report, framework, changes, max_mutants=None, budget_s=None):
        calls.append((max_mutants, budget_s))

    monkeypatch.setattr(VerificationSession, "_final_mutation", record)
    root = make_project(tmp_path / "proj")
    session = new_session(root, tmp_path, security=security_options(settings))
    edit(session, root, "calc.py", CALC_FIXED)
    edit(session, root, "tests/test_calc.py", TEST_CALC + "\n\ndef test_more():\n    assert True\n")
    run(session.finalize())
    session.cleanup()
    return calls


def test_standard_mutation_sample_defaults_keep_six_mutants_sixty_seconds(tmp_path, monkeypatch):
    from engine.core.settings.agent import AgentSettings

    agent = AgentSettings()
    assert (agent.mutation_standard_mutants, agent.mutation_standard_max_s) == (6, 60.0)
    assert _sample_sizes(tmp_path, monkeypatch, agent) == [(6, 60.0)]
    assert _sample_sizes(tmp_path / "bare", monkeypatch, SimpleNamespace()) == [(6, 60.0)]   # older settings objects


def test_standard_mutation_sample_override_is_honoured(tmp_path, monkeypatch):
    settings = SimpleNamespace(mutation_standard_mutants=20, mutation_standard_max_s=240)
    assert _sample_sizes(tmp_path, monkeypatch, settings) == [(20, 240.0)]
