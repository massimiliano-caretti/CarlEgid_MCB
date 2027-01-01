"""
Coding benchmark v2 (bench/suite_v2, scripts/bench/run_coding_bench.py) and the per-phase profile (scripts/bench/profile_runs.py).

  - every v2 task is well-formed: its spec is valid, the visible tests run with the expected outcome, the hidden
    check FAILS on the starting repository and PASSES on the reference solution (bench/suite_v2/<id>/solution/,
    used only here, never shown to the agent), and the solution respects the task's constraints
  - constraint checker (protected files, allowed scope, ignored caches), git history of the working copy
  - mutation-graded test-writing tasks (weak tests fail, strong tests pass, tests failing on the original fail)
  - harness dry run against a fake engine (httpx MockTransport): one task end to end, a protected-file violation,
    the time budget (stop request), main() with --suite v2 / skipped toolchains / summary
  - profile aggregation from synthetic events, run data and traces (and from a task store database)
"""

from __future__ import annotations

import importlib
import json
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[4]
from tests.support.script_folders import add_script_folders  # noqa: E402
add_script_folders("bench")
bench = importlib.import_module("run_coding_bench")
profiler = importlib.import_module("profile_runs")

V2_TASKS = bench.load_tasks("v2")
MICRO_TASKS = bench.load_tasks("micro")
FORMAT_TASKS = V2_TASKS + MICRO_TASKS          # every task in the v2 format is graded the same way
HAS_GIT = shutil.which("git") is not None
RealClient = httpx.Client                     # test_main_v2_with_fake_engine replaces httpx.Client


def apply_solution(task, work_dir: Path) -> None:
    """Overlay of solution/ on the working copy (solution/.deleted lists files to remove)."""
    solution = task.path / "solution"
    deleted = solution / ".deleted"
    for name in deleted.read_text().split() if deleted.is_file() else []:
        target = work_dir / name
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
    for source in solution.rglob("*"):
        if source.is_file() and source.name != ".deleted" and "__pycache__" not in source.parts:
            target = work_dir / source.relative_to(solution)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)


def run_visible(task, work_dir: Path) -> subprocess.CompletedProcess:
    command = (task.spec.get("visible") or {}).get("command", "pytest")
    if command == "pytest":
        argv = [str(bench.check_python()), "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    elif command == "node":
        argv = ["node", "--test"]
    else:
        argv = ["sh", "-c", command]
    return subprocess.run(argv, cwd=work_dir, capture_output=True, text=True, timeout=300,
                          env=bench._check_env(work_dir, task.spec))


# --------------------------------------------------------------------------- #
# The suite
# --------------------------------------------------------------------------- #

def test_suite_size_and_spread():
    assert 20 <= len(V2_TASKS) <= 40
    categories = {t.category for t in V2_TASKS}
    assert categories == set(bench.CATEGORIES)
    languages = {t.spec["language"] for t in V2_TASKS}
    assert {"python", "javascript", "c", "go", "rust", "java", "typescript"} <= languages
    assert any(t.spec.get("protected") for t in V2_TASKS)                      # "do not touch X" constraints
    assert sum(1 for t in V2_TASKS if t.spec["check"]["kind"] == "mutation") >= 2
    assert any((t.path / "history").is_dir() for t in V2_TASKS)
    prompts = " ".join(t.spec["prompt"] for t in V2_TASKS)
    assert " il " in prompts and " the " in prompts                            # Italian and English requests
    assert len({t.id for t in V2_TASKS}) == len(V2_TASKS)
    # the original suite is still there, unchanged in shape
    assert len([p for p in bench.TASKS_DIR.iterdir() if p.is_dir()]) == 8


def test_v2_tasks_declared_correctly():
    """The quick part of the well-formed check, for every task in the default run (no toolchain is started)."""
    for task in FORMAT_TASKS:
        assert bench.validate_spec(task) == [], task.key
        assert (task.path / "solution").is_dir(), f"{task.key}: reference solution missing"
        assert not list((task.path / "repo").rglob("_hidden")), f"{task.key}: hidden tests must never be in repo/"


@pytest.mark.slow                                  # every task's toolchain, twice: about 9 minutes in all
@pytest.mark.parametrize("task", FORMAT_TASKS, ids=[t.key for t in FORMAT_TASKS])
def test_v2_task_is_well_formed(task, tmp_path):
    assert bench.validate_spec(task) == []
    assert (task.path / "solution").is_dir(), "reference solution missing"
    assert not list((task.path / "repo").rglob("_hidden")), "hidden tests must never be in repo/"
    missing = bench.missing_toolchains(task.spec)
    if missing:
        pytest.skip(f"missing toolchain: {missing}")
    # starting repository: visible tests run with the declared outcome, the hidden check fails
    start = tmp_path / "start"
    before = bench.prepare_workdir(task, start)
    visible = run_visible(task, start)
    expected = (task.spec.get("visible") or {}).get("expect", "pass")
    output = (visible.stdout + visible.stderr)[-1500:]
    if expected == "pass":
        assert visible.returncode == 0, output
    else:
        assert visible.returncode not in (0, 4, 5), output                    # tests ran and failed (not a usage error)
    graded = bench.grade_task(task, start, before)
    assert not graded["passed"], "the hidden check must fail on the starting repository"
    # reference solution: the hidden check passes and the constraints hold
    solved = tmp_path / "solved"
    before = bench.prepare_workdir(task, solved)
    apply_solution(task, solved)
    graded = bench.grade_task(task, solved, before)
    assert graded["passed"], graded["output"][-3000:]
    assert graded["regressions"] == 0
    assert graded["constraints"]["protected_violations"] == []
    assert graded["constraints"]["out_of_scope"] == []
    if task.spec["check"]["kind"] == "mutation":
        assert graded["mutation"]["kill_ratio"] == 1.0 and not graded["mutation"]["invalid"]


@pytest.mark.parametrize("task", [t for t in FORMAT_TASKS if t.spec["check"]["kind"] == "mutation"],
                         ids=lambda t: t.id)
def test_mutants_apply_to_the_starting_code(task):
    mutants = yaml.safe_load((task.path / "hidden" / "mutants.yaml").read_text(encoding="utf-8"))
    assert len(mutants) >= 6
    assert len({m["id"] for m in mutants}) == len(mutants)
    for mutant in mutants:
        source = (task.path / "repo" / mutant["file"]).read_text(encoding="utf-8")
        assert source.count(mutant["find"]) == 1, mutant["id"]
        assert bench._matches(mutant["file"], task.spec["protected"]), "the mutated file must be protected"


# --------------------------------------------------------------------------- #
# Constraints, snapshots, git history
# --------------------------------------------------------------------------- #

def test_constraint_checker(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("a = 1\n")
    (tmp_path / "tests" / "test_a.py").write_text("def test(): pass\n")
    (tmp_path / "README.md").write_text("readme\n")
    before = bench.snapshot_files(tmp_path)
    (tmp_path / "pkg" / "a.py").write_text("a = 2\n")                     # allowed change
    (tmp_path / "tests" / "test_a.py").write_text("def test(): assert 0\n")   # protected!
    (tmp_path / "README.md").unlink()                                     # outside the allowed scope
    (tmp_path / "pkg" / "new.py").write_text("")
    for noise in ("pkg/__pycache__/a.cpython-312.pyc", ".pytest_cache/v/x", "node_modules/m/i.js", "build/out.o",
                  ".carlegid/knowledge.md", "_hidden/test_h.py", ".git/HEAD"):
        (tmp_path / noise).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / noise).write_text("x")
    result = bench.check_constraints({"protected": ["tests/**"], "allowed": ["pkg/**"]}, before,
                                     bench.snapshot_files(tmp_path))
    assert result["modified"] == ["pkg/a.py", "tests/test_a.py"]
    assert result["added"] == ["pkg/new.py"] and result["deleted"] == ["README.md"]
    assert result["protected_violations"] == ["tests/test_a.py"]
    assert result["out_of_scope"] == ["README.md"]
    # no "allowed" list: nothing is out of scope
    assert bench.check_constraints({}, before, bench.snapshot_files(tmp_path))["out_of_scope"] == []


def test_protected_change_fails_the_task(tmp_path):
    task = next(t for t in V2_TASKS if t.id.startswith("11_"))
    work = tmp_path / "w"
    before = bench.prepare_workdir(task, work)
    apply_solution(task, work)
    (work / "tests" / "test_slug.py").write_text("def test_nothing():\n    pass\n")    # "fixed" by editing the test
    graded = bench.grade_task(task, work, before)
    assert graded["target_ok"] and not graded["passed"]
    assert graded["constraints"]["protected_violations"] == ["tests/test_slug.py"]
    assert "protected files changed" in graded["output"]


@pytest.mark.skipif(not HAS_GIT, reason="git not installed")
def test_git_history_auto_and_staged(tmp_path):
    auto = next(t for t in V2_TASKS if not (t.path / "history").is_dir() and t.id.startswith("01_"))
    work = tmp_path / "auto"
    bench.prepare_workdir(auto, work)
    log = subprocess.run(["git", "log", "--format=%s"], cwd=work, capture_output=True, text=True).stdout.split("\n")
    assert [line for line in log if line] == ["Add documentation and configuration", "Add tests", "Initial implementation"]
    assert subprocess.run(["git", "status", "--porcelain"], cwd=work, capture_output=True, text=True).stdout == ""
    staged = next(t for t in V2_TASKS if (t.path / "history").is_dir())
    work = tmp_path / "staged"
    snapshot = bench.prepare_workdir(staged, work)
    log = subprocess.run(["git", "log", "--format=%s"], cwd=work, capture_output=True, text=True).stdout.split("\n")
    stages = sorted(p for p in (staged.path / "history").iterdir() if p.is_dir())
    assert len([line for line in log if line]) == len(stages) + 1
    assert subprocess.run(["git", "status", "--porcelain"], cwd=work, capture_output=True, text=True).stdout == ""
    # the working copy equals repo/ (+ .gitignore) whatever the history
    expected = bench.snapshot_files(staged.path / "repo")
    assert {k: v for k, v in snapshot.items() if k != ".gitignore"} == expected
    # co-change data: at least one commit touches two source files together
    stats = subprocess.run(["git", "log", "--name-only", "--format=@@%n"], cwd=work, capture_output=True, text=True).stdout
    commits = [[f for f in block.split("\n") if f.endswith(".py")] for block in stats.split("@@")]
    assert any(len(files) >= 2 for files in commits)


def test_count_failures():
    assert bench.count_failures("..F\n1 failed, 2 passed in 0.1s", "pytest", 1) == 1
    assert bench.count_failures("E\n2 errors in 0.1s", "pytest", 2) == 2
    assert bench.count_failures("3 passed in 0.1s", "pytest", 0) == 0
    assert bench.count_failures("# tests 5\n# pass 2\n# fail 3\n", "node", 1) == 3
    assert bench.count_failures("boom", "command", 1) == 1


def test_missing_toolchains(monkeypatch):
    assert bench.missing_toolchains({"requires": ["python"]}) == []
    assert bench.missing_toolchains({"requires": ["surely-not-installed-xyz"]}) == ["surely-not-installed-xyz"]
    monkeypatch.setattr(bench.shutil, "which", lambda name: None)
    assert bench.missing_toolchains({"requires": ["go", "cmake"]}) == ["go", "cmake"]


def test_load_tasks_filters():
    assert {t.category for t in bench.load_tasks("v2", category="performance")} == {"performance"}
    assert [t.id for t in bench.load_tasks("v2", ["07"])] == ["07_rename_customer_client"]
    assert [t.key for t in bench.load_tasks("v2", ["v2/07"])] == ["v2/07_rename_customer_client"]
    both = bench.load_tasks("all")
    assert {t.suite for t in both} == {"v1", "v2"} and len(both) == 8 + len(V2_TASKS)
    assert bench.load_tasks("v1", ["01"])[0].key == "01_off_by_one"           # v1 keys stay comparable


def test_micro_suite_is_quick_and_separate():
    assert len(MICRO_TASKS) == 8
    assert all(t.key.startswith("micro/m") for t in MICRO_TASKS)
    assert all(t.time_budget_s <= 300 and t.spec["requires"] == ["python"] for t in MICRO_TASKS)
    assert sum(t.time_budget_s for t in MICRO_TASKS) <= 2400
    assert {"failing_test", "bugfix_single", "test_writing"} <= {t.category for t in MICRO_TASKS}
    assert not {t.id for t in MICRO_TASKS} & {t.id for t in V2_TASKS}
    assert "micro" not in {t.suite for t in bench.load_tasks("all")}
    assert [t.key for t in bench.load_tasks("micro", ["micro/m03"])] == ["micro/m03_failing_test_due_date"]


# --------------------------------------------------------------------------- #
# Mutation grading
# --------------------------------------------------------------------------- #

def _mutation_task(root: Path, min_ratio: float = 1.0):
    task_dir = root / "task"
    (task_dir / "repo" / "tests").mkdir(parents=True)
    (task_dir / "hidden").mkdir()
    (task_dir / "repo" / "pytest.ini").write_text("[pytest]\ntestpaths = tests\npythonpath = .\n")
    (task_dir / "repo" / "calc.py").write_text("def add(a, b):\n    return a + b\n\n\ndef positive(x):\n    return x > 0\n")
    mutants = [{"id": "minus", "file": "calc.py", "find": "a + b", "replace": "a - b"},
               {"id": "boundary", "file": "calc.py", "find": "x > 0", "replace": "x >= 0"}]
    (task_dir / "hidden" / "mutants.yaml").write_text(yaml.safe_dump(mutants))
    spec = {"id": "task", "check": {"kind": "mutation", "framework": "pytest", "tests": ["tests/test_*.py"],
                                    "mutants": "mutants.yaml", "min_kill_ratio": min_ratio},
            "protected": ["calc.py"]}
    return bench.Task("v2", "task", task_dir, spec)


def _graded(task, root: Path, test_source: str | None, name: str = "w"):
    work = root / name
    before = bench.prepare_workdir(task, work)
    if test_source is not None:
        (work / "tests" / "test_calc.py").write_text(test_source)
    return bench.grade_task(task, work, before)


@pytest.mark.slow                                  # five gradings with every mutant: about 90 seconds
def test_mutation_grading(tmp_path):
    task = _mutation_task(tmp_path)
    weak = "from calc import add\n\ndef test_add():\n    assert add(2, 0) == 2\n"
    strong = ("from calc import add, positive\n\ndef test_add():\n    assert add(2, 3) == 5\n\n"
              "def test_positive():\n    assert positive(1) and not positive(0)\n")
    wrong = "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 6\n"
    graded = _graded(task, tmp_path, strong, "strong")
    assert graded["passed"] and graded["mutation"]["killed"] == 2 and graded["mutation"]["kill_ratio"] == 1.0
    graded = _graded(task, tmp_path, weak, "weak")
    assert not graded["passed"] and graded["mutation"]["survivors"] == ["minus", "boundary"]
    graded = _graded(task, tmp_path, wrong, "wrong")
    assert not graded["passed"] and not graded["mutation"]["base_ok"]
    assert "fail on the original code" in graded["output"]
    graded = _graded(task, tmp_path, None, "none")
    assert not graded["passed"] and "no test file" in graded["output"]
    # 1 of 2 killed is enough with min_kill_ratio 0.5
    half = "from calc import positive\n\ndef test_positive():\n    assert not positive(0)\n"
    assert _graded(_mutation_task(tmp_path / "h", 0.5), tmp_path, half, "half")["passed"]


def test_mutation_on_changed_source_is_invalid(tmp_path):
    task = _mutation_task(tmp_path)
    work = tmp_path / "w"
    before = bench.prepare_workdir(task, work)
    (work / "tests" / "test_calc.py").write_text("from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    (work / "calc.py").write_text("def add(a, b):\n    return b + a\n\n\ndef positive(x):\n    return x > 0\n")
    graded = bench.grade_task(task, work, before)
    assert graded["mutation"]["invalid"] == ["minus"] and not graded["passed"]
    assert graded["constraints"]["protected_violations"] == ["calc.py"]
    # the source is restored after every mutant
    assert "b + a" in (work / "calc.py").read_text()


# --------------------------------------------------------------------------- #
# Fake engine (httpx MockTransport) and harness dry runs
# --------------------------------------------------------------------------- #

class FakeEngine:
    """Enough of the engine API for the harness: chats, the turn stream, run data, traces, stop."""

    def __init__(self, action=None, events=None, slow_s: float = 0.0, ignore_stop: bool = False):
        self.action = action                        # callable(work_dir) run when the turn starts
        self.ignore_stop = ignore_stop              # a stuck engine: the stream goes on after the stop request
        self.stream_closed = threading.Event()
        self.code_folder: Path | None = None
        self.requests: list[tuple[str, str, dict]] = []
        self.stopped = threading.Event()
        self.slow_s = slow_s
        self.events = events

    def _sse(self, events):
        for event in events:
            if (self.stopped.is_set() and not self.ignore_stop) or self.stream_closed.is_set():
                break
            if self.slow_s:
                time.sleep(self.slow_s)
            yield f"data: {json.dumps(event)}\n\n".encode()
        yield b'data: {"type": "done"}\n\n'

    def default_events(self, t0: float):
        return [
            {"type": "activity", "phase": "queued"},
            {"type": "message_start", "message_id": "m1", "model": "fake"},
            {"type": "activity", "phase": "reading_prompt", "prompt_tokens": 900},
            {"type": "activity", "phase": "writing"},
            {"type": "token", "text": "Fixing"},
            {"type": "tool_call", "call_id": "t1", "name": "edit_file", "arguments": {"path": "x"}},
            {"type": "permission_request", "request_id": "p1", "tool_name": "edit_file"},
            {"type": "permission_resolved", "request_id": "p1", "decision": "allow_once"},
            {"type": "tool_result", "call_id": "t1", "name": "edit_file", "ok": True, "output": "done"},
            {"type": "tool_call", "call_id": "t2", "name": "run_tests", "arguments": {}},
            {"type": "tool_result", "call_id": "t2", "name": "run_tests", "ok": False, "output": "1 failed"},
            {"type": "status", "text": "Checking the code changes...", "key": "Checking the code changes..."},
            {"type": "status", "text": "Verification: running the full test suite",
             "key": "Verification: running the full test suite"},
            {"type": "activity", "phase": "done", "turn": {"elapsed_s": 3.0, "output_tokens": 120, "steps": 2}},
            {"type": "message_end", "message": {"id": "m2", "stats": {}, "attachments": [{"kind": "verification"}]}},
        ]

    def run_view(self):
        now = time.time()
        return {
            "run": {"id": "r1", "status": "finished"},
            "summary": {"prompt_tokens": 1500, "eval_tokens": 300, "model_seconds": 2.5},
            "state": {"verification": {"fix_rounds": 1, "findings": [
                {"severity": "high", "blocking": True}, {"severity": "low", "blocking": False}]}},
            "timeline": [
                {"kind": "model_call", "at": now, "call_kind": "step", "prompt_tokens": 1000, "eval_tokens": 200,
                 "duration_s": 2.0, "first_token_s": 0.5, "tokens_per_s": 100.0, "tool_calls": ["edit_file"]},
                {"kind": "tool", "at": now, "name": "edit_file", "duration_s": 0.2, "ok": True},
                {"kind": "test", "at": now, "source": "full", "duration_s": 1.5, "ok": True},
                {"kind": "decision", "at": now, "type": "fix_round"},
            ],
        }

    def trace_file(self) -> bytes:
        now = time.time()
        records = [
            {"type": "call", "kind": "step", "time": now, "messages": [{"role": "system", "content": "s" * 4000},
                                                                       {"role": "user", "content": "fix it"}],
             "shared_prefix": 0, "message_count": 2, "tools": [{"name": "edit_file"}],
             "prompt_eval_count": 1010, "eval_count": 40, "wall_s": 1.6,
             "durations_ns": {"total_duration": 1.5e9, "load_duration": 0.2e9, "prompt_eval_duration": 0.8e9,
                              "eval_duration": 0.4e9}, "tool_calls": [{"name": "edit_file"}]},
            {"type": "tool", "time": now + 0.1, "name": "edit_file", "ok": True, "duration_s": 0.2},
            {"type": "call", "kind": "step", "time": now + 2, "messages": [{"role": "assistant", "content": "ok"}],
             "shared_prefix": 2, "message_count": 3, "prompt_eval_count": 30, "eval_count": 20, "wall_s": 0.5,
             "durations_ns": {"total_duration": 0.45e9, "load_duration": 0, "prompt_eval_duration": 0.05e9,
                              "eval_duration": 0.4e9}, "tool_calls": []},
        ]
        return "".join(json.dumps(r) + "\n" for r in records).encode()

    def handler(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        body = json.loads(request.content) if request.content and method in ("POST", "PATCH", "PUT") else {}
        self.requests.append((method, path, body))
        if path == "/api/conversations" and method == "POST":
            return httpx.Response(200, json={"id": "c1"})
        if path == "/api/conversations/c1" and method == "PATCH":
            self.code_folder = Path(body["code_folder"])
            return httpx.Response(200, json={"id": "c1"})
        if path == "/api/conversations/c1" and method == "DELETE":
            return httpx.Response(200, json={"ok": True})
        if path == "/api/runs/c1/trace":
            return httpx.Response(200, json={"mode": body.get("mode")})
        if path == "/api/chat":
            if self.action is not None:
                self.action(self.code_folder)
            events = self.events if self.events is not None else self.default_events(time.time())
            engine = self

            class Stream(httpx.SyncByteStream):
                def __iter__(self):
                    yield from engine._sse(events)

                def close(self):
                    engine.stream_closed.set()
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Stream())
        if path == "/api/chat/c1/stop":
            self.stopped.set()
            return httpx.Response(200, json={"stopped": True})
        if path.startswith("/api/permissions/"):
            return httpx.Response(200, json={"ok": True})
        if path == "/api/runs/c1":
            return httpx.Response(200, json={"runs": [{"id": "r1", "source": "store"}]})
        if path == "/api/runs/c1/run/r1":
            return httpx.Response(200, json=self.run_view())
        if path == "/api/traces/c1":
            return httpx.Response(200, json=[{"name": "20261006-100000_abc.jsonl"}, {"name": "../evil"}])
        if path == "/api/traces/c1/20261006-100000_abc.jsonl":
            return httpx.Response(200, content=self.trace_file())
        return httpx.Response(404, json={"detail": "not found"})

    def client(self) -> httpx.Client:
        return RealClient(transport=httpx.MockTransport(self.handler))


def _task(prefix: str):
    return next(t for t in bench.load_tasks("v2") if t.id.startswith(prefix))


def test_harness_dry_run_fake_engine(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "RESULTS_DIR", tmp_path / "results")
    task = _task("01_")
    engine = FakeEngine(action=lambda folder: apply_solution(task, folder))
    artifacts = tmp_path / "results" / "runs" / "R" / "v2" / task.id
    options = bench.RunOptions(model="fake-model", effort="deep", verification="thorough")
    with engine.client() as client:
        row = bench.run_suite_task(client, "http://engine", task, tmp_path / "work" / task.id, artifacts, options)
    assert row["passed"] is True and row["target_ok"] and row["regression_ok"] and row["regressions"] == 0
    assert row["task"] == "v2/01_invoice_rounding" and row["category"] == "bugfix_single"
    assert (row["steps"], row["tool_calls"], row["tool_errors"], row["permissions"]) == (1, 2, 1, 1)
    assert row["tools"] == {"edit_file": 1, "run_tests": 1}
    assert (row["prompt_tokens"], row["eval_tokens"], row["model_seconds"]) == (1500, 300, 2.5)
    assert row["fix_rounds"] == 1 and row["findings"]["total"] == 2 and row["findings"]["blocking"] == 1
    assert row["output_tokens"] == 120 and row["stop_status"] == "finished" and not row["timed_out"]
    assert row["changed_files"] == ["invoicing/totals.py"] and row["out_of_scope"] == [] and not row["protected_violations"]
    assert row["artifacts"] == "runs/R/v2/01_invoice_rounding"
    # the request: model / effort / verification level, trace mode always, chat deleted at the end
    chat = next(body for method, path, body in engine.requests if path == "/api/chat")
    assert (chat["model"], chat["effort"], chat["verification"]) == ("fake-model", "deep", "thorough")
    assert chat["message"].startswith("Le fatture")
    assert ("PUT", "/api/runs/c1/trace", {"mode": "always"}) in engine.requests
    assert ("DELETE", "/api/conversations/c1", {}) in engine.requests
    # artifacts for the profile
    events = profiler.read_jsonl(artifacts / "events.jsonl")
    kinds = [e["type"] for e in events]
    assert kinds[0] == "bench_start" and kinds[-1] == "bench_end" and "token" not in kinds
    assert json.loads((artifacts / "run.json").read_text())["run"]["id"] == "r1"
    assert [p.name for p in (artifacts / "traces").iterdir()] == ["20261006-100000_abc.jsonl"]
    assert "invoicing/totals.py" in (artifacts / "changes.diff").read_text()
    assert (artifacts / "check.txt").read_text().startswith("[target] exit 0")
    # the hidden tests were copied only after the turn, never before
    assert (engine.code_folder / "_hidden").is_dir()


def test_harness_dry_run_protected_violation(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "RESULTS_DIR", tmp_path / "results")
    task = _task("11_")

    def cheat(folder: Path) -> None:
        test_file = folder / "tests" / "test_slug.py"
        test_file.write_text(test_file.read_text().replace('"creme-brulee-a-la-francaise"', '"cr-me"'))
        (folder / "notes.txt").write_text("scratch")
    engine = FakeEngine(action=cheat)
    with engine.client() as client:
        row = bench.run_suite_task(client, "http://engine", task, tmp_path / "w", tmp_path / "a", bench.RunOptions())
    assert row["passed"] is False
    assert row["protected_violations"] == ["tests/test_slug.py"]
    assert row["out_of_scope"] == ["notes.txt"]


def test_time_budget_stops_the_turn(tmp_path):
    events = [{"type": "activity", "phase": "writing"}] * 40
    engine = FakeEngine(events=events, slow_s=0.05)
    log: list[dict] = []
    with engine.client() as client:
        started = time.monotonic()
        stats = bench.stream_turn(client, "http://engine", {"conversation_id": "c1", "message": "x"}, budget_s=0.3,
                                  events_log=log)
    assert stats["timed_out"] and engine.stopped.is_set()
    assert time.monotonic() - started < 1.9                                  # 40 x 0.05 s would be 2 s
    assert len([e for e in log if e["type"] == "activity"]) == 1             # unchanged phases are not logged twice


def test_stuck_turn_is_closed_after_the_grace_period(monkeypatch):
    monkeypatch.setattr("coding_bench_turns.STOP_GRACE_S", 0.2)
    engine = FakeEngine(events=[{"type": "activity", "phase": "writing"}] * 100, slow_s=0.05, ignore_stop=True)
    with engine.client() as client:
        started = time.monotonic()
        stats = bench.stream_turn(client, "http://engine", {"conversation_id": "c1", "message": "x"}, budget_s=0.2)
    assert stats["timed_out"] and engine.stopped.is_set() and engine.stream_closed.is_set()
    assert time.monotonic() - started < 3                                    # 100 x 0.05 s would be 5 s


def test_main_v2_with_fake_engine(tmp_path, monkeypatch, capsys):
    results = tmp_path / "results"
    results.mkdir()
    monkeypatch.setattr(bench, "RESULTS_DIR", results)
    suite = tmp_path / "suite"
    suite.mkdir()
    shutil.copytree(_task("01_").path, suite / "01_invoice_rounding")
    skipped = suite / "02_needs_go"
    shutil.copytree(_task("01_").path, skipped)
    spec = yaml.safe_load((skipped / "task.yaml").read_text())
    spec.update(id="02_needs_go", requires=["go-toolchain-that-does-not-exist"], category="bugfix_multi")
    (skipped / "task.yaml").write_text(yaml.safe_dump(spec, allow_unicode=True))
    monkeypatch.setattr("coding_bench_tasks.SUITE_V2_DIR", suite)
    task = bench.load_tasks("v2", ["01"])[0]
    engine = FakeEngine(action=lambda folder: apply_solution(task, folder))
    monkeypatch.setattr(bench.httpx, "Client", lambda *a, **k: engine.client())
    monkeypatch.setattr(bench, "environment_facts", lambda **k: {"gpu_busy": False, "other_gpu_processes": []})
    monkeypatch.setattr(sys, "argv", ["run_coding_bench.py", "--suite", "v2", "--engine", "http://engine",
                                      "--work-root", str(tmp_path / "work"), "--label", "dry", "--repeat", "2"])
    with pytest.raises(SystemExit) as exit_info:
        bench.main()
    assert exit_info.value.code == 0
    out = capsys.readouterr().out
    assert "RESULT: 2/2 tasks passed" in out and "SKIPPED" in out and "| bugfix_single |" in out
    rows = bench.load_results(results / "results.jsonl")
    assert len(rows) == 4 and {r["label"] for r in rows} == {"dry"}
    assert [r.get("repeat") for r in rows] == [1, 2, 1, 2]
    assert sum(1 for r in rows if r.get("skipped")) == 2
    run_dir = results / "runs" / rows[0]["run"]
    assert (run_dir / "summary.md").read_text().count("| ALL |") == 1
    assert (run_dir / "v2" / "01_invoice_rounding__r2" / "events.jsonl").is_file()
    # summary of the recorded run and the comparison of repeated attempts
    monkeypatch.setattr(sys, "argv", ["run_coding_bench.py", "--summary-only", "--label", "dry"])
    bench.main()
    assert "| bugfix_multi | 2 | 0/0 |" in capsys.readouterr().out
    merged = bench._by_task(rows)
    assert list(merged) == ["v2/01_invoice_rounding"] and merged["v2/01_invoice_rounding"]["attempts"] == 2
    # the profile reads the same run by label
    profiles = [profiler.profile_turn(t) for t in profiler.load_label("dry", results_dir=results)]
    assert len(profiles) == 2 and profiles[0].name == "v2/01_invoice_rounding#1"
    report = profiler.format_report(profiles)
    assert "## Wall-clock time per phase" in report and "| edit_file |" in report


def test_by_task_pass_k_and_median():
    rows = [{"task": "a", "passed": True, "seconds": 10, "steps": 3},
            {"task": "a", "passed": False, "seconds": 30, "steps": 9},
            {"task": "a", "passed": True, "seconds": 20, "steps": 5},
            {"task": "c", "passed": True, "seconds": 5, "steps": 1}, {"task": "c", "passed": True, "seconds": 7, "steps": 1},
            {"task": "b", "passed": False, "seconds": 0, "skipped": "missing toolchain: go"}]
    merged = bench._by_task(rows)
    assert list(merged) == ["a", "c"]
    # pass^k: one failed repeat out of three -> not passed, and flaky (the repeats disagree)
    assert (merged["a"]["passed"], merged["a"]["flaky"], merged["a"]["passes"]) == (False, True, 2)
    assert (merged["a"]["seconds"], merged["a"]["steps"], merged["a"]["attempts"]) == (20, 5, 3)
    assert merged["c"]["passed"] and not merged["c"]["flaky"] and merged["c"]["attempts"] == 2


def test_summarize():
    rows = [{"category": "x", "passed": True, "seconds": 10, "prompt_tokens": 100, "eval_tokens": 10, "steps": 2,
             "regressions": 0, "protected_violations": [], "out_of_scope": ["a"], "timed_out": False},
            {"category": "x", "passed": False, "seconds": 30, "prompt_tokens": 300, "eval_tokens": 30, "steps": 4,
             "regressions": 2, "protected_violations": ["t"], "timed_out": True, "tool_errors": 3},
            {"category": "y", "passed": False, "seconds": 0, "skipped": "missing toolchain: go"}]
    table = {row["category"]: row for row in bench.summarize(rows)}
    assert table["x"]["pass_rate"] == 0.5 and table["x"]["median_s"] == 20 and table["x"]["median_tokens"] == 220
    assert (table["x"]["regressions"], table["x"]["protected_violations"], table["x"]["out_of_scope"]) == (2, 1, 1)
    assert table["x"]["timeouts"] == 1 and table["x"]["tool_errors"] == 3 and table["x"]["total_tokens"] == 440
    assert table["y"]["ran"] == 0 and table["y"]["pass_rate"] is None and table["y"]["skipped"] == 1
    assert table["ALL"]["tasks"] == 3 and table["ALL"]["ran"] == 2
    text = bench.format_summary(bench.summarize(rows))
    assert "| x | 2 | 1/2 | 50% |" in text and "| y | 1 | 0/0 | - |" in text


def test_v1_suite_untouched_behaviour(tmp_path):
    """The v1 path still copies only repo/ (no git) and grades with its own hidden tests."""
    task_dir = bench.TASKS_DIR / "01_off_by_one"
    work = tmp_path / "01_off_by_one"
    shutil.copytree(task_dir / "repo", work)
    passed, _ = bench.run_hidden_checks(task_dir, work)
    assert passed is False
    assert not (work / ".git").exists()


# --------------------------------------------------------------------------- #
# Profile aggregation
# --------------------------------------------------------------------------- #

def _synthetic_turn(t0: float = 1000.0) -> profiler.Turn:
    events = [
        {"t": t0, "type": "bench_start"},
        {"t": t0 + 0.0, "type": "activity", "phase": "queued"},
        {"t": t0 + 1.0, "type": "activity", "phase": "loading_model"},
        {"t": t0 + 3.0, "type": "message_start"},
        {"t": t0 + 3.0, "type": "activity", "phase": "reading_prompt"},
        {"t": t0 + 5.0, "type": "activity", "phase": "writing"},
        {"t": t0 + 8.0, "type": "tool_call", "name": "read_file", "id": "a"},
        {"t": t0 + 8.0, "type": "activity", "phase": "tool:read_file"},
        {"t": t0 + 9.0, "type": "tool_result", "name": "read_file", "id": "a", "ok": True},
        {"t": t0 + 9.0, "type": "permission_request", "request_id": "p"},
        {"t": t0 + 11.0, "type": "permission_resolved", "request_id": "p"},
        {"t": t0 + 11.0, "type": "activity", "phase": "reading_prompt"},
        {"t": t0 + 12.0, "type": "activity", "phase": "writing"},
        {"t": t0 + 14.0, "type": "activity", "phase": "verifying"},
        {"t": t0 + 14.0, "type": "status", "key": "Verification: running the existing tests before the first change (baseline)"},
        {"t": t0 + 16.0, "type": "status", "key": "Verification: running the full test suite"},
        {"t": t0 + 19.0, "type": "status", "key": "Verification: mutation testing of the changed lines"},
        {"t": t0 + 23.0, "type": "status", "key": "Independent review of the changes with {model}"},
        {"t": t0 + 26.0, "type": "status", "key": "Compacting the context: saving the state of the task"},
        {"t": t0 + 27.0, "type": "activity", "phase": "done", "turn": {"elapsed_s": 27}},
        {"t": t0 + 27.5, "type": "bench_end"},
    ]
    traces = [
        {"type": "call", "kind": "step", "time": t0 + 8.0, "shared_prefix": 0, "message_count": 2,
         "messages": [{"role": "system", "content": "x" * 3960}, {"role": "user", "content": "go"}], "tools": [],
         "prompt_eval_count": 1000, "eval_count": 300, "wall_s": 5.0,
         "durations_ns": {"total_duration": 4.5e9, "load_duration": 2e9, "prompt_eval_duration": 1e9,
                          "eval_duration": 1.5e9}, "tool_calls": [{"name": "read_file"}]},
        {"type": "call", "kind": "step", "time": t0 + 15.0, "shared_prefix": 2, "message_count": 4,
         "messages": [{"role": "assistant", "content": "a"}, {"role": "tool", "content": "b" * 396}],
         "prompt_eval_count": 110, "eval_count": 200, "wall_s": 3.0,
         "durations_ns": {"total_duration": 2.9e9, "load_duration": 0, "prompt_eval_duration": 0.9e9,
                          "eval_duration": 2.0e9}, "tool_calls": []},
        {"type": "call", "kind": "compaction", "time": t0 + 26.9, "shared_prefix": 0, "message_count": 1,
         "messages": [{"role": "user", "content": "summarise"}], "prompt_eval_count": 500, "eval_count": 100,
         "wall_s": 0.9, "durations_ns": {"total_duration": 0.8e9, "prompt_eval_duration": 0.3e9,
                                         "eval_duration": 0.5e9}},
        {"type": "tool", "time": t0 + 9.0, "name": "read_file", "ok": True, "duration_s": 1.0},
    ]
    timeline = [
        {"kind": "tool", "name": "read_file", "duration_s": 1.0, "ok": True},
        {"kind": "tool", "name": "run_tests", "duration_s": 4.0, "ok": False},
        {"kind": "test", "source": "baseline", "duration_s": 2.0, "ok": True},
        {"kind": "test", "source": "full", "duration_s": 3.0, "ok": False},
        {"kind": "test", "source": "impact", "duration_s": 1.0, "ok": True, "in_copy": True},
        {"kind": "model_call", "prompt_tokens": 1, "eval_tokens": 1},
    ]
    return profiler.Turn("task-a", events, timeline, traces, {"passed": True, "seconds": 28})


def test_profile_phases_from_events():
    turn = _synthetic_turn()
    seconds = profiler.phase_seconds(profiler.phase_segments(turn.events))
    assert seconds == pytest.approx({
        "queue": 1.0, "model_load": 2.0, "prefill": 3.0, "generation": 5.0, "tool:read_file": 1.0, "permission": 2.0,
        "verification:baseline": 2.0, "verification:full": 3.0, "verification:mutation": 4.0, "review": 3.0,
        "compaction": 1.0})


def test_profile_model_split_tokens_cache_and_tools():
    profile = profiler.profile_turn(_synthetic_turn())
    m = profile.model
    assert m["calls"] == 3 and m["load_s"] == pytest.approx(2.0) and m["prefill_s"] == pytest.approx(2.2)
    assert m["gen_s"] == pytest.approx(4.0) and m["queue_s"] == pytest.approx(0.5 + 0.1 + 0.1)
    assert (m["prompt_tokens"], m["eval_tokens"]) == (1610, 600)
    # tokens: first call ends in the generation phase (agent), second at the start of verification, compaction call
    assert profile.tokens["agent steps"] == {"calls": 1, "prompt_tokens": 1000, "eval_tokens": 300}
    assert profile.tokens["verification / fix rounds"]["prompt_tokens"] == 110
    assert profile.tokens["compaction"] == {"calls": 1, "prompt_tokens": 500, "eval_tokens": 100}
    # prefix cache: the second step re-evaluated only its new part
    cache = profile.cache
    assert cache["steps"] == 2 and cache["median_messages_kept"] == 1.0 and cache["prefix_changed_steps"] == 0
    assert cache["reuse_method"] == "count" and cache["median_reuse_after_first"] > 0.8
    second = profile.calls[1]
    assert second["prompt_tokens_est"] > 1000 and second["prompt_eval_count"] == 110
    assert cache["median_reuse_after_first"] is not None
    # tools and verification come from the task store timeline when present
    assert profile.tools["run_tests"] == {"count": 1, "seconds": 4.0, "errors": 1, "max_s": 4.0}
    assert profile.verification == {"baseline": {"count": 1, "seconds": 2.0, "failed": 0},
                                    "full": {"count": 1, "seconds": 3.0, "failed": 1},
                                    "red-green": {"count": 1, "seconds": 1.0, "failed": 0}}
    assert profile.sources == ["events", "store", "traces"]


def test_profile_fallbacks_without_traces_or_events():
    turn = profiler.Turn("t", timeline=[
        {"kind": "model_call", "at": 1.0, "call_kind": "step", "prompt_tokens": 800, "eval_tokens": 100,
         "duration_s": 3.0, "first_token_s": 1.0, "tokens_per_s": 50.0, "tool_calls": []},
        {"kind": "tool", "name": "grep", "duration_s": 0.5, "ok": True},
        {"kind": "test", "source": "full", "duration_s": 2.0, "ok": True}])
    profile = profiler.profile_turn(turn)
    assert profile.model["prefill_s"] == 1.0 and profile.model["gen_s"] == pytest.approx(2.0)
    assert profile.phases == pytest.approx({"tool:grep": 0.5, "verification:full": 2.0, "prefill": 1.0,
                                            "generation": 2.0, "model_load": 0.0})
    assert profile.cache == {"steps": 0}
    assert "No trace files" in profiler.format_report([profile])
    # tools from the client events only
    events = [{"t": 1, "type": "tool_call", "name": "bash", "id": "1"},
              {"t": 4, "type": "tool_result", "name": "bash", "id": "1", "ok": False}]
    assert profiler.tool_stats(profiler.Turn("e", events=events))["bash"] == {"count": 1, "seconds": 3, "errors": 1, "max_s": 3}


def test_profile_report_and_merge(tmp_path):
    a, b = profiler.profile_turn(_synthetic_turn()), profiler.profile_turn(_synthetic_turn(2000.0))
    merged = profiler.merge_profiles([a, b])
    assert merged.phases["generation"] == pytest.approx(10.0) and merged.model["calls"] == 6
    assert merged.tools["run_tests"]["count"] == 2 and merged.tools["run_tests"]["max_s"] == 4.0
    report = profiler.format_report([a, b], "Profile", top=3)
    for heading in ("## Wall-clock time per phase", "## Model time (Ollama durations)", "## Tokens per phase",
                    "## Tools", "## Verification runs (task store)", "## Prefix cache", "## Per turn",
                    "## Slowest model calls (top 3)"):
        assert heading in report
    assert "| verification:mutation | 8.0 |" in report and "| task-a | PASS | 27 |" in report
    data = profiler.profile_json([a, b])
    assert data["total"]["model"]["eval_tokens"] == 1200 and len(data["turns"]) == 2


def test_profile_dir_and_cli(tmp_path, capsys):
    turn = _synthetic_turn()
    folder = tmp_path / "run" / "v2" / "07_x"
    (folder / "traces").mkdir(parents=True)
    (folder / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in turn.events))
    (folder / "run.json").write_text(json.dumps({"timeline": turn.timeline}))
    (folder / "traces" / "t.jsonl").write_text("".join(json.dumps(r) + "\n" for r in turn.traces) + "not json\n")
    loaded = profiler.load_dir(tmp_path / "run")
    assert len(loaded) == 1 and len(loaded[0].traces) == 4
    out = tmp_path / "p.md"
    assert profiler.main(["--dir", str(tmp_path / "run"), "--out", str(out), "--json", str(tmp_path / "p.json")]) == 0
    assert "verification:baseline" in out.read_text()
    assert json.loads((tmp_path / "p.json").read_text())["total"]["model"]["calls"] == 3
    assert profiler.main(["--dir", str(tmp_path / "empty-nothing")]) == 2


def test_profile_from_task_store_database(tmp_path):
    from engine.agents.runs import task_store

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    connection = sqlite3.connect(data_dir / "chat_history.sqlite3")
    for statement in task_store.SCHEMA:
        connection.execute(statement)
    connection.execute("INSERT INTO task_runs (id, conversation_id, request_text, status, model, trace_files, started_at, "
                       "updated_at) VALUES ('run1', 'chat/1', 'fix the bug', 'finished', 'm', ?, '2026-10-06', '2026-10-06')",
                       (json.dumps(["t1.jsonl"]),))
    for seq, (kind, data) in enumerate([("model_call", {"call_kind": "step", "prompt_tokens": 50, "eval_tokens": 5,
                                                        "duration_s": 1.0, "first_token_s": 0.4, "tokens_per_s": 10.0}),
                                        ("tool", {"name": "grep", "duration_s": 0.3, "ok": True})]):
        connection.execute("INSERT INTO task_events (run_id, seq, kind, at, step, data) VALUES ('run1', ?, ?, ?, 0, ?)",
                           (seq, kind, 1000.0 + seq, json.dumps(data)))
    connection.commit()
    connection.close()
    traces = data_dir / "traces" / "chat_1"
    traces.mkdir(parents=True)
    (traces / "t1.jsonl").write_text("".join(json.dumps(r) + "\n" for r in _synthetic_turn().traces))
    turns = profiler.load_chat("chat/1", data_dir)
    assert len(turns) == 1 and turns[0].meta["status"] == "finished"
    profile = profiler.profile_turn(turns[0])
    assert profile.model["calls"] == 3                                     # traces preferred to the store numbers
    assert profile.tools["grep"]["count"] == 1
