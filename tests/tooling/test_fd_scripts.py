"""
Wave 2 (F-D): benchmark / smoke / evaluation scripts.

  - run_coding_bench: a missed --gate-pass-rate exited before summary.md was written and before the baseline
    comparison was printed (exactly what explains the failure); "--gate" was accepted as an abbreviation;
  - smoke_live / run_comprehension_eval: the sweep of leftovers deleted every chat with the test title or a
    test-like folder name (a user's chat could match); now only the chats the script itself created, by id.
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
from tests.support.script_folders import add_script_folders  # noqa: E402
add_script_folders("bench", "release", "eval")
bench = importlib.import_module("run_coding_bench")
smoke_live = importlib.import_module("smoke_live")
comprehension = importlib.import_module("run_comprehension_eval")

HARDWARE = {"id": "hw1", "cpu": "c", "threads": 1, "ram_gb": 1, "gpus": [], "arch": "x", "os": "linux"}


def _bench_run(tmp_path, monkeypatch, extra: list[str]) -> tuple[int, Path]:
    results = tmp_path / "results"
    results.mkdir()
    suite = tmp_path / "suite"
    for name in ("01_a", "02_b", "03_c"):
        (suite / name).mkdir(parents=True)
        (suite / name / "task.yaml").write_text(yaml.safe_dump({"id": name, "title": name, "category": "bugfix_single",
                                                                 "prompt": "x"}), encoding="utf-8")
    baseline = [{"task": f"v2/{name}", "suite": "v2", "category": "bugfix_single", "passed": True, "seconds": 1,
                 "label": "base", "run": "20000101_000000", "hardware": HARDWARE} for name in ("01_a", "02_b", "03_c")]
    (results / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in baseline), encoding="utf-8")
    monkeypatch.setattr(bench, "RESULTS_DIR", results)
    monkeypatch.setattr("coding_bench_tasks.SUITE_V2_DIR", suite)
    monkeypatch.setattr(bench, "environment_facts", lambda **k: {"gpu_busy": False, "other_gpu_processes": []})
    monkeypatch.setattr(bench, "fixture_state", lambda *a, **k: None)
    monkeypatch.setattr(bench, "ollama_facts", lambda *a, **k: {})
    monkeypatch.setattr(bench, "_ollama_url", lambda: None)
    monkeypatch.setattr(bench, "learning_counts", lambda *a, **k: None)
    monkeypatch.setattr(bench, "hardware_fingerprint", lambda: HARDWARE)

    class Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(bench.httpx, "Client", Client)

    def fake_task(client, base, task, work_dir, artifacts, options, python=None):
        return {"task": task.key, "suite": task.suite, "category": task.category, "passed": task.id != "03_c",
                "seconds": 1, "steps": 1}

    monkeypatch.setattr(bench, "run_suite_task", fake_task)
    monkeypatch.setattr(sys, "argv", ["run_coding_bench.py", "--suite", "v2", "--engine", "http://engine",
                                      "--work-root", str(tmp_path / "work"), *extra])
    with pytest.raises(SystemExit) as exit_info:
        bench.main()
    return exit_info.value.code, results


def test_missed_pass_rate_still_writes_the_summary_and_the_comparison(tmp_path, monkeypatch, capsys):
    code, results = _bench_run(tmp_path, monkeypatch, ["--gate-pass-rate", "0.9", "--baseline", "base"])
    out = capsys.readouterr().out
    assert code == 1
    assert "below 90%" in out
    assert "Comparison:" in out                                   # the baseline comparison was printed
    summaries = list((results / "runs").glob("*/summary.md"))
    assert len(summaries) == 1 and summaries[0].read_text(encoding="utf-8").strip()


def test_met_pass_rate_with_a_regression_gate_keeps_the_gate_code(tmp_path, monkeypatch, capsys):
    # 03_c passed in the baseline and fails now: --gate reports the regression even if the rate is met
    code, _ = _bench_run(tmp_path, monkeypatch, ["--gate-pass-rate", "0.5", "--baseline", "base", "--gate"])
    assert code == 1
    assert "meets 50%" in capsys.readouterr().out


def test_bench_options_are_never_abbreviated():
    parser = bench.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--gate-pass", "0.5"])
    assert parser.parse_args(["--gate-pass-rate", "0.5"]).gate_pass_rate == 0.5


class FakeTransport:
    def __init__(self, rows):
        self.rows = rows
        self.deleted = []
        self.counter = 0

    def call(self, method, path, body=None):
        if method == "GET" and path == "/api/conversations":
            return 200, self.rows
        if method == "POST" and path == "/api/conversations":
            self.counter += 1
            row = {"id": f"new{self.counter}", "title": (body or {}).get("title"), "code_folder": None}
            self.rows.append(row)
            return 200, row
        if method == "DELETE":
            chat_id = path.rsplit("/", 1)[-1]
            if not any(r["id"] == chat_id for r in self.rows):
                return 404, {}
            self.deleted.append(chat_id)
            self.rows = [r for r in self.rows if r["id"] != chat_id]
            return 200, {"ok": True}
        return 404, {}


def test_smoke_sweep_deletes_only_the_chats_it_created(tmp_path):
    ledger = tmp_path / "smoke.json"
    rows = [{"id": "user1", "title": smoke_live.SMOKE_TITLE, "code_folder": None},          # the user's, same title
            {"id": "user2", "title": "x", "code_folder": "/tmp/carlegid-smoke-mine"}]
    transport = FakeTransport(rows)
    first = smoke_live.Smoke(transport, smoke_live.SmokeOptions(model="m"), smoke_live.LogWatch(None), smoke_live.ChatLedger(ledger))
    result = smoke_live.ScenarioResult(1, "x")
    created = first.new_chat(result)                     # then the run is killed: no cleanup
    second = smoke_live.Smoke(transport, smoke_live.SmokeOptions(model="m"), smoke_live.LogWatch(None), smoke_live.ChatLedger(ledger))
    assert second.sweep_leftovers() == 1
    assert transport.deleted == [created]
    assert json.loads(ledger.read_text(encoding="utf-8")) == []
    # a normal cleanup also forgets the ids it deleted
    third = smoke_live.Smoke(transport, smoke_live.SmokeOptions(model="m"), smoke_live.LogWatch(None), smoke_live.ChatLedger(ledger))
    third.new_chat(result)
    assert third.cleanup() == []
    assert json.loads(ledger.read_text(encoding="utf-8")) == []
    assert {r["id"] for r in transport.rows} == {"user1", "user2"}


def test_comprehension_sweep_deletes_only_the_chats_it_created(tmp_path):
    ledger = tmp_path / "eval.json"
    rows = [{"id": "user1", "title": comprehension.EVAL_TITLE, "code_folder": None},
            {"id": "user2", "title": "x", "code_folder": "/tmp/carlegid-comprehension-mine"}]
    transport = FakeTransport(rows)
    ledger.write_text(json.dumps(["old1"]), encoding="utf-8")
    transport.rows.append({"id": "old1", "title": comprehension.EVAL_TITLE, "code_folder": None})
    runner = comprehension.Runner(transport, ledger=smoke_live.ChatLedger(ledger))
    assert runner.sweep_leftovers() == 1
    assert transport.deleted == ["old1"]
    assert {r["id"] for r in transport.rows} == {"user1", "user2"}


def test_runners_built_without_a_ledger_never_touch_the_real_one(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    transport = FakeTransport([])
    smoke = smoke_live.Smoke(transport, smoke_live.SmokeOptions(model="m"), smoke_live.LogWatch(None))
    smoke.new_chat(smoke_live.ScenarioResult(1, "x"))
    assert smoke.ledger.path is None and smoke.ledger.ids() == ["new1"]
    assert comprehension.Runner(transport).ledger.path is None
