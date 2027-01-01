"""
D10 metrics conventions:
  - a test run killed by the time budget is reported "not run", never "failed" (verification evidence and card,
    claim check, intent command checks, recipe checks, coding benchmark rows / comparison / gate, external suites)
  - cargo-audit advisories: severity from the CVSS v3 base score of their vector (computed locally); v4 / v2 /
    unparseable vectors are "unknown" (no longer all "high")
"""

from __future__ import annotations

import asyncio
import importlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.review.claims import CONTRADICTED, UNSUPPORTED, Claim, judge
from engine.agents.review.evidence_port import TurnEvidence, merge_verification
from engine.coding.verification.evidence import NO_TESTS_REASON, TIMED_OUT_REASON, EvidenceLog, RunRecord
from engine.coding.verification.security.vulnerabilities import cvss3_base_score, cvss_severity, parse_cargo_audit

PROJECT_ROOT = Path(__file__).resolve().parents[4]
from tests.support.script_folders import add_script_folders  # noqa: E402
add_script_folders("bench")
bench = importlib.import_module("run_coding_bench")
ext = importlib.import_module("bench_external")


# --------------------------------------------------------------------------- #
# CVSS v3 base score
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("vector, score, severity", [
    ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", 9.8, "critical"),
    ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H", 10.0, "critical"),
    ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N", 7.5, "high"),
    ("CVSS:3.0/AV:N/AC:L/PR:N/UI:R/S:C/C:L/I:L/A:N", 6.1, "medium"),
    ("CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:N/I:N/A:H", 5.9, "medium"),
    ("CVSS:3.1/AV:L/AC:H/PR:H/UI:R/S:U/C:L/I:N/A:N", 1.8, "low"),
    ("CVSS:3.1/AV:N/AC:L/PR:L/UI:N/S:U/C:N/I:N/A:N", 0.0, "low"),
    ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H/E:P/RL:O", 9.8, "critical"),   # temporal metrics ignored
])
def test_cvss3_base_score(vector, score, severity):
    assert cvss3_base_score(vector) == score
    assert cvss_severity(vector) == severity


@pytest.mark.parametrize("vector", [
    "CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N",      # v4: not computed
    "AV:N/AC:L/Au:N/C:P/I:P/A:P",                                            # v2
    "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/C:H/I:H/A:H",                              # scope missing
    "CVSS:3.1/AV:X/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H",                          # bad value
    "garbage", "", None,
])
def test_unparseable_vectors_are_unknown(vector):
    assert cvss3_base_score(vector) is None and cvss_severity(vector) == "unknown"


def test_cargo_audit_severity_from_the_vector():
    def advisory(identifier, cvss):
        return {"advisory": {"id": identifier, "title": "t", "cvss": cvss}, "package": {"name": identifier, "version": "1"}}
    output = json.dumps({"vulnerabilities": {"list": [
        advisory("a", "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"),
        advisory("b", "CVSS:3.1/AV:L/AC:H/PR:H/UI:R/S:U/C:L/I:N/A:N"),
        advisory("c", "CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N"),
        advisory("d", None)]}})
    assert {v.package: v.severity for v in parse_cargo_audit(output)} == {"a": "critical", "b": "low", "c": "unknown",
                                                                          "d": "unknown"}


# --------------------------------------------------------------------------- #
# Verification evidence: a timed-out run is "not run"
# --------------------------------------------------------------------------- #

def _timed_out(**extra) -> RunRecord:
    return RunRecord(kind="test", source="final", command="pytest", framework="pytest", full_suite=True,
                     exit_code=-1, timed_out=True, errored=["[run]::pytest"], **extra)


def test_timed_out_run_is_not_run_not_failed():
    log = EvidenceLog()
    log.record(_timed_out())
    summary = log.summary()
    assert summary["tests_status"] == "not_run" and summary["failing"] == []
    assert summary["not_run_reason"] == TIMED_OUT_REASON and summary["not_run_reason"].key == TIMED_OUT_REASON
    assert not summary["full_suite_after_last_edit"] and summary["last_full_run"] is None
    assert "did not finish in time" in log.summary_text()
    log.record(RunRecord(kind="build", source="shell", command="make", exit_code=-1, timed_out=True))
    assert log.summary()["build_status"] == "not_run"


def test_a_completed_run_still_counts():
    log = EvidenceLog()
    log.record(_timed_out())
    log.record(RunRecord(kind="test", source="final", command="pytest", framework="pytest", passed=["t::a"],
                         failed=["t::b"], exit_code=1))
    summary = log.summary()
    assert summary["tests_status"] == "failed" and summary["failing"] == ["t::b"]
    log2 = EvidenceLog()
    log2.record(RunRecord(kind="test", source="final", command="pytest", framework="pytest", exit_code=5))
    assert log2.summary()["not_run_reason"] == NO_TESTS_REASON           # the no-tests reason is unchanged


def test_card_evidence_and_claims_say_not_verified_not_failing():
    log = EvidenceLog()
    log.record(_timed_out())
    evidence = TurnEvidence(edits=1)
    merge_verification(evidence, SimpleNamespace(evidence=log))
    assert evidence.test_runs == [] and evidence.full_suite_status == ""
    assert any(item.get("key") == TIMED_OUT_REASON for item in evidence.skipped)
    claim = judge(Claim(kind="tests_pass", sentence="All tests pass."), evidence)
    assert claim.status == UNSUPPORTED and claim.status != CONTRADICTED


# --------------------------------------------------------------------------- #
# Recipe checks
# --------------------------------------------------------------------------- #

def test_recipe_check_killed_by_the_budget_is_not_run(monkeypatch, tmp_path):
    from engine.agents.recipes import runner as recipes
    from engine.coding.verification import intent_checks

    monkeypatch.setattr(intent_checks, "screen_command", lambda command, context, root: "")
    context = SimpleNamespace(code_root=tmp_path, restricted=False, computer_access=True)

    async def timing_out(command, root, timeout):
        return -1, "Timed out after 30 seconds: process terminated.", "timeout"

    async def failing(command, root, timeout):
        return 1, "boom", ""

    result = asyncio.run(recipes.run_command("pytest", context, 30, timing_out))
    assert result["status"] == recipes.NOT_RUN and "did not finish" in str(result["detail"])
    assert asyncio.run(recipes.run_command("pytest", context, 30, failing))["status"] == recipes.FAILED


# --------------------------------------------------------------------------- #
# Coding benchmark and external suites
# --------------------------------------------------------------------------- #

def _command_task(root: Path):
    task_dir = root / "task"
    (task_dir / "hidden").mkdir(parents=True)
    spec = {"id": "task", "check": {"kind": "command", "target_command": ["{python}", "-c", "pass"],
                                    "regression_command": ["{python}", "-c", "pass"]}}
    return bench.Task("v2", "task", task_dir, spec)


def test_bench_hidden_tests_killed_by_the_budget(monkeypatch, tmp_path):
    task = _command_task(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr("coding_bench_grading._run", lambda command, work_dir, env, timeout=300: (124, "partial\n[timed out after 300 s]"))
    result = bench.run_suite_check(task, work, Path(sys.executable))
    assert result["not_run"] and not result["passed"] and result["target_failures"] == 0 and result["regressions"] == 0
    assert "NOT RUN" in result["output"]
    monkeypatch.setattr("coding_bench_grading._run", lambda command, work_dir, env, timeout=300: (1, "1 failed"))
    result = bench.run_suite_check(task, work, Path(sys.executable))
    assert not result["not_run"] and not result["passed"]


def test_bench_comparison_summary_and_gate():
    base = [{"task": "a", "passed": True, "seconds": 10}, {"task": "b", "passed": True, "seconds": 10}]
    cur = [{"task": "a", "passed": False, "check_not_run": True, "seconds": 10},
           {"task": "b", "passed": False, "seconds": 10}]
    verdicts = {row["task"]: row for row in bench.compare_runs(base, cur)}
    assert verdicts["a"]["verdict"] == "not_run" and verdicts["b"]["verdict"] == "regression"
    assert bench.gate_fails(verdicts["a"])                 # unconfirmed: never released silently
    assert "1 not_run" in bench.format_comparison(list(verdicts.values()))
    table = bench.summarize(cur)
    assert table[-1]["checks_not_run"] == 1 and table[-1]["passed"] == 0
    assert "| checks not run |" in bench.format_summary(table)


def test_external_suites_report_not_run(monkeypatch, tmp_path):
    exercise = SimpleNamespace(tests=[], language="python", path=tmp_path)
    monkeypatch.setattr(ext, "polyglot_command", lambda *args: ["true"])
    monkeypatch.setattr(ext, "run_command", lambda *args, **kwargs: (124, "[timed out after 1800 s]"))
    result = ext.grade_polyglot(exercise, tmp_path, sys.executable)
    assert result["not_run"] and not result["passed"] and result["target_failures"] == 0
    monkeypatch.setattr(ext, "run_command", lambda *args, **kwargs: (1, "FAILED"))
    result = ext.grade_polyglot(exercise, tmp_path, sys.executable)
    assert not result.get("not_run") and result["target_failures"] == 1
