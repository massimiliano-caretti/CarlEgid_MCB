"""
Bench hygiene (scripts/bench/bench_hygiene.py and scripts/bench/run_coding_bench.py, coding review 2026-10-12 item 12):
  - stray files an agent left in the graded copy (test_current.js, *_backup.py, *.backup...) are listed in the task
    record and removed from the bench's OWN copy only, right before the hidden tests run; a folder the bench did not
    make (--check-only, --compare-tool) is only listed, never touched
  - a turn the engine never answered (client ReadTimeout) ends as check_not_run with stop_reason read_timeout, never
    as a failed task; every row carries its stop reason
  - every bench turn asks for trace mode "always", v1 included
Tiny fixtures, fake engine, no model.
"""

from __future__ import annotations

import importlib
import json
import shutil
import sys
from pathlib import Path

import httpx
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
from tests.support.script_folders import add_script_folders  # noqa: E402
add_script_folders("bench")
bench = importlib.import_module("run_coding_bench")
hygiene = importlib.import_module("bench_hygiene")
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def test_stray_files_are_listed_and_removed_only_from_an_owned_copy(tmp_path):
    work = tmp_path / "work"
    (work / "pkg").mkdir(parents=True)
    for name in ("test_current.js", "pkg/pricing_backup.py", "pkg/pricing.py.backup", "keep.py", "pkg/pricing.py",
                 "pkg/config.orig"):
        (work / name).write_text("x\n", encoding="utf-8")
    (work / ".git").mkdir()
    (work / ".git" / "index.backup").write_text("", encoding="utf-8")        # skipped folders are never searched
    (work / "_hidden").mkdir()
    (work / "_hidden" / "test_current.js").write_text("", encoding="utf-8")
    expected = ["pkg/config.orig", "pkg/pricing.py.backup", "pkg/pricing_backup.py", "test_current.js"]
    assert hygiene.stray_files(work) == expected
    assert hygiene.remove_stray_files(work, owned=False) == expected
    assert all((work / path).exists() for path in expected)                   # a user's folder: untouched
    assert hygiene.remove_stray_files(work, owned=True) == expected
    assert not any((work / path).exists() for path in expected)
    assert (work / "keep.py").exists() and (work / "pkg" / "pricing.py").exists()
    assert (work / ".git" / "index.backup").exists() and (work / "_hidden" / "test_current.js").exists()
    assert hygiene.remove_stray_files(work, owned=True) == []


def test_grade_task_records_stray_files_and_cleans_before_the_hidden_check(tmp_path, monkeypatch):
    task = bench.Task("v2", "t", tmp_path / "task", {"check": {"kind": "pytest", "target": ["t.py"]}, "allowed": ["pkg/**"]})
    work = tmp_path / "work"
    (work / "pkg").mkdir(parents=True)
    (work / "pkg" / "a.py").write_text("x\n", encoding="utf-8")
    before = bench.snapshot_files(work)
    (work / "pkg" / "a.py").write_text("y\n", encoding="utf-8")
    (work / "pkg" / "a_backup.py").write_text("x\n", encoding="utf-8")
    seen = {}

    def fake_check(task_, work_dir, python=None):
        seen["stray_at_check"] = (work_dir / "pkg" / "a_backup.py").exists()
        return {"passed": True, "target_ok": True, "regression_ok": True, "target_failures": 0, "regressions": 0,
                "output": "ok"}

    monkeypatch.setattr("coding_bench_grading.run_suite_check", fake_check)
    grade = bench.grade_task(task, work, before, clean_stray=True)
    assert grade["stray_files"] == ["pkg/a_backup.py"] and seen["stray_at_check"] is False
    assert grade["constraints"]["changed_files"] == ["pkg/a.py", "pkg/a_backup.py"]   # still the agent's change
    assert grade["passed"]
    # Without clean_stray (--check-only, --compare-tool: not the bench's copy) the files are listed, never removed
    (work / "pkg" / "a_backup.py").write_text("x\n", encoding="utf-8")
    grade = bench.grade_task(task, work, before)
    assert grade["stray_files"] == ["pkg/a_backup.py"] and (work / "pkg" / "a_backup.py").exists()
    assert seen["stray_at_check"] is True


def test_stop_reason_unanswered_grade_and_failed_rows():
    assert hygiene.stop_reason({"read_timeout": True, "timed_out": True}, {"stop_status": "finished"}) == "read_timeout"
    assert hygiene.stop_reason({"timed_out": True}, {"stop_status": "user_stop"}) == "budget_stop"
    assert hygiene.stop_reason({}, {"stop_status": "step_limit"}) == "step_limit"
    assert hygiene.stop_reason({"errors": ["x"]}, {}) == "error" and hygiene.stop_reason({}, None) == "unknown"
    assert hygiene.failed_row_fields(httpx.ReadTimeout("")) == {"check_not_run": True, "stop_reason": "read_timeout"}
    assert hygiene.failed_row_fields(RuntimeError("x")) == {"check_not_run": False, "stop_reason": "error"}
    grade = hygiene.unanswered_grade({"changed_files": []})
    assert grade["not_run"] and not grade["passed"] and "ReadTimeout" in grade["output"] and grade["constraints"] == {"changed_files": []}
    assert hygiene.row_notes({"stop_reason": "finished"}) == ""
    assert hygiene.row_notes({"stop_reason": "budget_stop", "stray_files": ["a.bak"]}) == \
        ", stop: budget_stop, 1 stray file(s) removed before the check"


def test_stream_turn_records_a_read_timeout_instead_of_raising():
    def handler(request):
        raise httpx.ReadTimeout("engine busy", request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    stats = bench.stream_turn(client, "http://engine", {"conversation_id": "c", "message": "m"})
    assert stats["read_timeout"] is True and stats["errors"] == ["ReadTimeout: engine busy"]
    assert stats["tool_calls"] == 0 and stats["timed_out"] is False


@needs_git
def test_v2_task_whose_engine_never_answered_is_check_not_run(tmp_path, monkeypatch):
    task = bench.load_tasks("v2", ["01"])[0]

    def fake_turn(client, base, task_, work_dir, artifacts, options, keep_conversation=False):
        stats = {"steps": 0, "tool_calls": 0, "tool_errors": 0, "tools": {}, "errors": ["ReadTimeout: "], "timed_out": False,
                 "permissions": 0, "turn_stats": None, "read_timeout": True, "peak_ram_mb": None, "peak_vram_mb": None}
        return stats, dict(hygiene.EMPTY_NUMBERS), 1800.0, 1800.0

    checked = []
    monkeypatch.setattr(bench, "_engine_turn", fake_turn)
    monkeypatch.setattr(bench, "RESULTS_DIR", tmp_path / "results")
    monkeypatch.setattr("coding_bench_grading.run_suite_check", lambda *a, **k: checked.append(a) or {})
    row = bench.run_suite_task(None, "http://engine", task, tmp_path / "work", tmp_path / "artifacts",
                               bench.RunOptions(model="m"))
    assert row["check_not_run"] and not row["passed"] and row["stop_reason"] == "read_timeout"
    assert row["false_done"] is None and row["stray_files"] == [] and checked == []
    assert "did not answer" in row["check_output"] and row["changed_files"] == []
    assert (tmp_path / "artifacts" / "check.txt").read_text(encoding="utf-8").startswith("NOT RUN")


def fake_engine(requests: list, chat_handler):
    def handler(request):
        requests.append((request.method, request.url.path))
        if request.url.path == "/api/conversations" and request.method == "POST":
            return httpx.Response(200, json={"id": "c1"})
        if request.url.path == "/api/chat":
            return chat_handler(request)
        if request.url.path.startswith("/api/runs/c1") and request.method == "GET":
            return httpx.Response(200, json={"runs": []})
        if request.url.path.startswith("/api/traces/"):
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={})

    return httpx.Client(transport=httpx.MockTransport(handler))


def v1_task(tmp_path) -> Path:
    task_dir = tmp_path / "01_task"
    (task_dir / "repo").mkdir(parents=True)
    (task_dir / "repo" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (task_dir / "hidden").mkdir()
    (task_dir / "task.yaml").write_text("title: T\nprompt: do it\n", encoding="utf-8")
    return task_dir


def test_v1_turns_are_traced_and_a_read_timeout_is_check_not_run(tmp_path, monkeypatch):
    requests: list = []
    done = json.dumps({"type": "message_start"}) + "\n\n" + "data: " + json.dumps({"type": "done"}) + "\n\n"
    client = fake_engine(requests, lambda request: httpx.Response(200, text="data: " + done))
    checks = []

    def hidden(task_dir, work_dir):
        checks.append(work_dir)
        return True, "ok"

    monkeypatch.setattr("coding_bench_turns.run_hidden_checks", hidden)
    task_dir = v1_task(tmp_path)
    (task_dir / "repo" / "a.py.backup").write_text("x = 1\n", encoding="utf-8")      # left by "the agent"
    row = bench.run_task(client, "http://engine", task_dir, tmp_path / "run", "m")
    assert ("PUT", "/api/runs/c1/trace") in requests                              # trace mode "always"
    assert row["passed"] and row["check_not_run"] is False and row["stop_reason"] == "unknown"
    assert row["stray_files"] == ["a.py.backup"] and not (tmp_path / "run" / "01_task" / "a.py.backup").exists()
    assert checks == [tmp_path / "run" / "01_task"]

    def timeout(request):
        raise httpx.ReadTimeout("engine busy", request=request)

    client = fake_engine(requests, timeout)
    row = bench.run_task(client, "http://engine", v1_task(tmp_path / "second"), tmp_path / "run2", "m")
    assert row["check_not_run"] and not row["passed"] and row["stop_reason"] == "read_timeout"
    assert row["false_done"] is None and len(checks) == 1 and "did not answer" in row["check_output"]
