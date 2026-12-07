"""
Tooling of the variance, profile and raw-baseline long runs (TODO_LIST T2 / T3 / T4): the repeat spread and its margins
(scripts/bench/paired_stats.py spread), the per-category comparison of two coding-bench runs, the layer-cost
comparison of two profiles (scripts/bench/profile_compare.py) and the per-suite comparison of two eval results
(scripts/eval/run_eval.py --compare, --results-dir). The live chats' priority over these runs is
scripts/bench/live_chat_guard.py (tests/tooling/test_live_chat_guard.py).
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench", "eval")
ps = importlib.import_module("paired_stats")
results_mod = importlib.import_module("coding_bench_results")
profile_compare = importlib.import_module("profile_compare")
bench = importlib.import_module("run_coding_bench")
run_eval = importlib.import_module("run_eval")


def _row(task: str, passed: bool, seconds: float, repeat: int = 0, **extra) -> dict:
    row = {"task": task, "passed": passed, "seconds": seconds, "suite": "v2", "category": "bugfix_single", **extra}
    if repeat:
        row["repeat"] = repeat
    return row


# --------------------------------------------------------------------------- T2: repeat spread and margins

def test_repeat_spread_and_noise_margins():
    rows = [_row("a", True, s, r) for r, s in enumerate((100, 110, 120), 1)]
    rows += [_row("b", p, s, r) for r, (p, s) in enumerate(((True, 200), (False, 200), (True, 260)), 1)]
    rows += [_row("c", False, 50, r) for r in (1, 2, 3)]
    rows.append(_row("c", True, 10, 4, gpu_busy=True))                 # infrastructure: never counted
    rows.append(_row("a", False, 5, 2, live_yielded=True,              # a run a live chat overlapped (live_chat_guard)
                     skipped="yielded to a live chat (its staging turn was stopped): run again"))
    rows.append(_row("d", False, 0, skipped="missing toolchain: go"))
    spread = ps.repeat_spread(rows)
    assert spread["task_count"] == 3 and spread["repeated_tasks"] == 3 and spread["attempts"] == 9
    assert spread["flaky_tasks"] == ["b"]
    assert spread["repeat_pass_rates"] == {1: pytest.approx(0.667, abs=1e-3), 2: pytest.approx(0.333, abs=1e-3),
                                           3: pytest.approx(0.667, abs=1e-3)}
    assert spread["repeat_pass_range"] == pytest.approx(0.333, abs=1e-3)
    assert spread["pass_variance_sum"] == pytest.approx(1 / 3, abs=1e-4)      # b: 2/3 x 1/3 x 3/2
    assert spread["tasks"]["a"]["median_s"] == 110 and spread["tasks"]["a"]["half_range"] == pytest.approx(0.091, abs=1e-3)
    assert spread["median_range_s"] == 20                                    # ranges 20, 60, 0
    one, three = ps.noise_margins(spread, 1), ps.noise_margins(spread, 3)
    assert one["pass_points"] == pytest.approx(ps.Z95 * (2 / 3) ** 0.5 / 3, abs=1e-3)
    assert three["pass_points"] < one["pass_points"]
    assert one["task_regression_pct"] > one["task_investigate_pct"] > 0
    assert three["run_time_ratio"] > 1 and one["time_floor_s"] == 20


def test_spread_command_reads_the_latest_run_of_each_label(tmp_path):
    results = tmp_path / "results.jsonl"
    old = [dict(_row("v2/01", False, 999, r), label="ca0", run="20261201_010000") for r in (1, 2, 3)]
    v2 = [dict(_row("v2/01", True, 100 + r, r), label="ca0", run="20261202_010000") for r in (1, 2, 3)]
    v1 = [dict(_row("02_feature_median", r != 2, 40, r, suite="v1", category=None), label="t2", run="20261203_010000")
          for r in (1, 2, 3)]
    results.write_text("".join(json.dumps(r) + "\n" for r in old + v2 + v1))
    out, numbers = tmp_path / "spread.md", tmp_path / "spread.json"
    assert ps.main(["spread", "--results", str(results), "--label", "ca0", "--label", "t2", "--out", str(out),
                    "--json", str(numbers)]) == 0
    data = json.loads(numbers.read_text())
    assert set(data["blocks"]) == {"suite v1", "suite v2", "ALL"}
    assert data["blocks"]["suite v2"]["tasks"]["v2/01"]["passes"] == 3            # the latest run only
    assert data["blocks"]["suite v1"]["flaky_tasks"] == ["02_feature_median"]
    assert [m["attempts_per_arm"] for m in data["margins"]["ALL"]] == [1, 3]
    assert "| attempts per arm | pass margin (points)" in out.read_text()
    assert ps.main(["spread", "--results", str(results), "--label", "nothing"]) == 2


# --------------------------------------------------------------------------- T4: per category

def test_category_comparison_uses_attempts_when_the_repeats_differ(capsys):
    base = [_row("a", True, 10, category="x"), _row("b", False, 20, category="x"), _row("c", True, 30, category="y"),
            _row("d", False, 0, category="y", skipped="missing toolchain")]
    cur = [_row("a", True, 100, r, category="x") for r in (1, 2, 3)]
    cur += [_row("b", r == 1, 200, r, category="x") for r in (1, 2, 3)]
    cur += [_row("c", False, 300, r, category="y") for r in (1, 2, 3)] + [_row("e", True, 1, category="y")]
    table = {row["category"]: row for row in results_mod.compare_categories(base, cur)}
    assert table["ALL"]["tasks"] == 3                                        # d skipped, e only in the current run
    assert table["ALL"]["base"]["attempt_rate"] == pytest.approx(0.667, abs=1e-3)
    assert table["ALL"]["cur"]["attempt_rate"] == pytest.approx(0.444, abs=1e-3)
    assert table["ALL"]["attempt_rate_delta"] == pytest.approx(-0.222, abs=1e-3)
    assert table["x"]["cur"]["task_rate"] == 0.5 and table["y"]["cur"]["median_s"] == 300
    args = SimpleNamespace(baseline="raw", investigate_pct=5.0, regression_pct=10.0, gate=False)
    hardware = {"gpu": "test"}
    results_mod.report_comparison([dict(r, run="r1", hardware=hardware) for r in base],
                                  [dict(r, run="r2", label="ca0", hardware=hardware) for r in cur], args)
    out = capsys.readouterr().out
    assert "Per category: ca0 (r2) vs raw (r1)" in out and "| ALL | 3 | 67% (3) | 44% (9) | -22 |" in out
    assert bench.report_comparison is results_mod.report_comparison          # still importable from the entry point


def test_eval_compare_per_suite_and_results_dir(tmp_path, capsys):
    def result(mode: str, statuses: dict[str, str]) -> dict:
        return {"mode": mode, "label": mode, "started": "2026-12-01T10:00:00",
                "results": [{"id": i, "suite": i.split("-")[0], "status": s, "seconds": 2.0 if mode == "raw" else 8.0}
                            for i, s in statuses.items()]}

    raw = result("raw", {"code-1": "PASSED", "code-2": "FAILED", "sec-1": "FAILED"})
    engine = result("engine", {"code-1": "PASSED", "code-2": "PASSED", "sec-1": "INCOMPLETE"})
    text = run_eval.compare_suites(raw, engine)
    assert "| code | 1/2 (50%) | 2/2 (100%) | +50 | 2.0 | 8.0 |" in text
    assert "| ALL | 1/3 (33%) | 2/3 (67%) | +33 |" in text
    assert "Passed only in current: code-2" in text and "Passed only in base: none" in text
    files = [tmp_path / "raw.json", tmp_path / "engine.json"]
    for path, data in zip(files, (raw, engine)):
        path.write_text(json.dumps(data))
    assert run_eval.main(["--compare", str(files[0]), str(files[1])]) == 0
    assert "Per suite: engine engine" in capsys.readouterr().out
    assert run_eval.parse_args(["--results-dir", str(tmp_path)]).results_dir == str(tmp_path)


def test_eval_reads_the_staging_settings(tmp_path, monkeypatch):
    staging = tmp_path / "settings.yaml"
    staging.write_text("ollama:\n  base_url: http://127.0.0.1:9\n", encoding="utf-8")
    monkeypatch.setenv("CARLEGID_CONFIG", str(staging))
    assert run_eval._settings()["ollama"]["base_url"] == "http://127.0.0.1:9"     # never the versioned file's Ollama
    monkeypatch.delenv("CARLEGID_CONFIG")
    assert run_eval._settings()["ollama"]["base_url"] != "http://127.0.0.1:9"


# --------------------------------------------------------------------------- T3: the cost of a layer

def _task_dir(root: Path, name: str, verify_s: float, total_s: float) -> str:
    folder = root / name
    folder.mkdir(parents=True)
    events = [{"t": 0, "type": "activity", "phase": "thinking"},
              {"t": total_s - verify_s, "type": "activity", "phase": "verifying"},
              {"t": total_s, "type": "activity", "phase": "done"}]
    (folder / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    return str(folder.relative_to(root.parents[1]))


def test_profile_compare_on_the_tasks_both_runs_have(tmp_path, capsys):
    results = tmp_path / "bench"
    rows = []
    for repeat, verify in ((1, 30), (2, 50)):
        rows.append({"task": "v2/01", "label": "std", "run": "20261201_1", "passed": True, "seconds": 100, "steps": 10,
                     "repeat": repeat, "artifacts": _task_dir(results / "runs" / "20261201_1", f"01_r{repeat}", verify, 100)})
    rows.append({"task": "v2/02", "label": "std", "run": "20261201_1", "passed": False, "seconds": 90, "steps": 9,
                 "artifacts": _task_dir(results / "runs" / "20261201_1", "02", 20, 90)})
    rows.append({"task": "v2/01", "label": "off", "run": "20261202_1", "passed": True, "seconds": 60, "steps": 6,
                 "artifacts": _task_dir(results / "runs" / "20261202_1", "01", 0, 60)})
    rows.append({"task": "v2/01", "label": "off", "run": "20261202_1", "passed": False, "seconds": 5, "steps": 1,
                 "repeat": 2, "stop_reason": "error",                     # an engine error: not graded, left out
                 "artifacts": _task_dir(results / "runs" / "20261202_1", "01_err", 0, 5)})
    (results / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    numbers = tmp_path / "cost.json"
    assert profile_compare.main(["--label", "off", "--baseline", "std", "--results-dir", str(results),
                                 "--json", str(numbers)]) == 0
    data = json.loads(numbers.read_text())
    assert data["tasks"] == ["v2/01"] and data["only_baseline"] == ["v2/02"]
    assert data["baseline"]["verification_s"] == 40 and data["current"]["verification_s"] == 0
    assert data["baseline"]["steps"] == 10 and data["current"]["steps"] == 6 and data["baseline"]["turns"] == 2
    assert data["current"]["turns"] == 1
    out = capsys.readouterr().out
    assert "off: 1 turn(s) left out" in out
    assert "| steps | 10.0 | 6.0 | -4.0 | 0.60 |" in out and "Not run in off: 1 task(s)" in out
    assert profile_compare.main(["--label", "none", "--baseline", "std", "--results-dir", str(results)]) == 2
