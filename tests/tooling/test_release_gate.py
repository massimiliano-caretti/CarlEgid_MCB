"""
Release gate (To-do list 3, M1): scripts/release/release_gate.py, scripts/bench/bench_gate.py, scripts/bench/bench_identity.py and the
--baseline / --gate of the RAG bench and the capability eval.

  - metric rules: quality may not drop (beyond a tolerance), time and RAM/VRAM may not grow beyond a relative limit
    AND an absolute floor (noise below it), missing metrics are "unknown", never a regression;
  - the hardware fingerprint: results from other hardware are never compared; a gate refuses a baseline without one;
  - secrets ADDED by a diff are found (removed lines and fixtures are not);
  - the RAG bench end to end (offline, deterministic): two labelled runs, the second gated against the first;
  - the eval comparison per (mode, model, profile, think), with missing groups and flipped cases;
  - the release gate: suites run in order, the whole coding run checked (pass rate, median time, peaks), and a
    task INVALID, a protected file touched or a secret in the diff fails it whatever the scores.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders  # noqa: E402

SCRIPTS = add_script_folders("bench", "eval", "release")

import bench_gate as bg  # noqa: E402
import bench_identity as bi  # noqa: E402
import release_gate as rg  # noqa: E402

HW = {"cpu": "cpu-x", "threads": 8, "ram_gb": 32, "gpus": [], "arch": "x86_64", "os": "Linux", "id": "aaa"}
OTHER_HW = {**HW, "ram_gb": 16, "id": "bbb"}


@pytest.mark.parametrize("kind, base, cur, verdict", [
    ("quality", 0.9, 0.9, "ok"), ("quality", 0.9, 0.95, "better"), ("quality", 0.9, 0.89, "regression"),
    ("time", 100, 140, "regression"),           # +40 s and +40 %
    ("time", 10, 14, "ok"),                     # +40 % but only +4 s: noise
    ("time", 100, 120, "ok"),                   # +20 s but +20 %: within the limit
    ("time", 100, 50, "better"),
    ("resource", 4000, 6000, "regression"), ("resource", 1000, 1400, "ok"),   # +400 MB below the floor
    ("quality", None, 0.9, "unknown"), ("time", 10, None, "unknown"),
])
def test_metric_rules(kind, base, cur, verdict):
    assert bg.compare_metric("m", kind, base, cur)["verdict"] == verdict


def test_tolerance_and_gate_code():
    loose = bg.Limits(tolerance=0.05)
    assert bg.compare_metric("m", "quality", 0.9, 0.86, loose)["verdict"] == "ok"
    rows = bg.compare_metrics({"a": 1.0, "t": 10}, {"a": 0.5, "t": 10}, {"a": "quality", "t": "time", "absent": "time"})
    assert [r["metric"] for r in rows] == ["a", "t"] and bg.gate_code(rows) == 1
    assert "1 regression(s)" in bg.format_rows(rows, "title")


def test_hardware_fingerprint_and_refusals():
    first, second = bi.hardware_fingerprint(), bi.hardware_fingerprint()
    assert first["id"] == second["id"] and len(first["id"]) == 12 and first["threads"]
    assert bi.fingerprint_problem(HW, dict(HW)) is None
    assert "ram_gb" in bi.fingerprint_problem(HW, OTHER_HW)
    assert "no hardware fingerprint" in bi.fingerprint_problem(None, HW)
    assert bi.fingerprint_problem(None, HW, strict=False) is None


def test_secrets_added_by_a_diff():
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
    diff = (f"--- a/app.py\n+++ b/app.py\n-OLD = '{token}'\n+API = os.environ['API']\n"
            f"+++ b/tests/fixtures/sample.py\n+TOKEN = '{token}'\n"
            f"+++ b/config.py\n+TOKEN = '{token}'\n")
    hits = bi.secret_hits_in_diff(diff)
    assert [h["file"] for h in hits] == ["config.py"] and token not in json.dumps(hits)   # masked, removed line ignored


def test_coding_comparison_refuses_other_hardware(capsys):
    import run_coding_bench as bench

    row = {"task": "01", "passed": True, "seconds": 100, "run": "r1", "hardware": HW}
    args = SimpleNamespace(baseline="base", investigate_pct=5.0, regression_pct=10.0, time_floor_s=30.0,
                           time_min_repeats=3, gate=True)
    assert bench.report_comparison([row], [dict(row, run="r2")], args) == 0
    assert bench.report_comparison([row], [dict(row, run="r2", hardware=OTHER_HW)], args) == 2
    assert bench.report_comparison([dict(row, hardware=None)], [dict(row, run="r2")], args) == 2   # gate: unknown
    args.gate = False
    assert bench.report_comparison([dict(row, hardware=None)], [dict(row, run="r2")], args) == 0
    assert "Comparison refused" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# RAG bench and eval
# --------------------------------------------------------------------------- #

def test_rag_bench_two_labelled_runs_gate_end_to_end(tmp_path):
    results = tmp_path / "rag.jsonl"
    script = str(SCRIPTS / "bench" / "run_rag_bench.py")
    first = subprocess.run([sys.executable, script, "--label", "before", "--results", str(results)],
                           capture_output=True, text=True, timeout=300)
    assert first.returncode == 0, first.stderr[-2000:]
    # Deterministic gate: the baseline's time / RAM / VRAM numbers are the machine's load at that moment (another
    # process growing between the two runs made the gate fail), so this test drops them from the baseline ("unknown"
    # rows, never a regression) and gates the quality metrics exactly; the time / resource rules themselves are
    # checked with fixed numbers (test_metric_rules, test_rag_comparison_rules).
    import run_rag_bench as rag

    machine = {name for name, kind in rag.GATE_KINDS.items() if kind in (bg.TIME, bg.RESOURCE)}
    baseline = json.loads(results.read_text())
    baseline["metrics"] = {name: (None if name in machine else value) for name, value in baseline["metrics"].items()}
    results.write_text(json.dumps(baseline) + "\n")
    second = subprocess.run([sys.executable, script, "--label", "after", "--baseline", "before", "--gate",
                             "--results", str(results)], capture_output=True, text=True, timeout=300)
    assert second.returncode == 0, second.stdout[-2000:] + second.stderr[-2000:]
    assert "no regression" in second.stdout and "answer_recall_at_k" in second.stdout
    records = [json.loads(line) for line in results.read_text().splitlines()]
    assert [r["label"] for r in records] == ["before", "after"]
    assert records[1]["hardware"]["id"] == records[0]["hardware"]["id"] and records[1]["metrics"]["mrr"] > 0
    missing = subprocess.run([sys.executable, script, "--baseline", "never", "--gate", "--results", str(results)],
                             capture_output=True, text=True, timeout=300)
    assert missing.returncode == 2


def test_rag_comparison_rules():
    import run_rag_bench as rag

    base = {"run": "1", "label": "b", "embedder": "hash-embedder", "answer_model": None, "top_k": 5, "hardware": HW,
            "metrics": {"mrr": 0.9, "total_s": 10.0}}
    worse = dict(base, run="2", label="c", metrics={"mrr": 0.8, "total_s": 10.0})
    assert rag.compare_with_baseline([base], "b", worse)[0] == 1
    assert rag.compare_with_baseline([base], "b", dict(worse, metrics=base["metrics"]))[0] == 0
    assert rag.compare_with_baseline([base], "b", dict(worse, hardware=OTHER_HW))[0] == 2
    code, text = rag.compare_with_baseline([base], "b", dict(worse, embedder="bge-m3"))
    assert code == 2 and "embedder" in text
    assert rag.compare_with_baseline([], "b", worse)[0] == 2


def test_eval_comparison_per_group_with_flips_and_missing_groups():
    import run_eval as ev

    group = {"mode": "engine", "model": "auto", "profile": None, "think": False, "total": 10, "passed": 8, "avg_seconds": 30}
    base = {"label": "b", "hardware": HW, "summary": [group, {**group, "model": "m2"}], "peak_ram_mb": 5000,
            "results": [{"model": "auto", "id": "c1", "status": "PASSED"}, {"model": "auto", "id": "c2", "status": "PASSED"}]}
    same = {"label": "c", "hardware": HW, "summary": [group, {**group, "model": "m2"}], "peak_ram_mb": 5100,
            "results": [{"model": "auto", "id": "c1", "status": "PASSED"}, {"model": "auto", "id": "c2", "status": "PASSED"}]}
    assert ev.compare_eval(base, same)[0] == 0
    worse = {**same, "summary": [{**group, "passed": 7}, {**group, "model": "m2"}],
             "results": [{"model": "auto", "id": "c1", "status": "PASSED"}, {"model": "auto", "id": "c2", "status": "FAILED"}]}
    code, text = ev.compare_eval(base, worse)
    assert code == 1 and "auto:c2" in text
    assert ev.compare_eval(base, worse, tolerance=0.1)[0] == 0
    assert ev.compare_eval(base, {**same, "summary": [group]})[0] == 1                     # m2 no longer measured
    assert ev.compare_eval(base, {**same, "hardware": OTHER_HW})[0] == 2


def test_eval_finds_the_latest_baseline_file(tmp_path):
    import run_eval as ev

    (tmp_path / "eval_20260101_000000_b.json").write_text(json.dumps({"label": "b", "started": "old"}))
    (tmp_path / "eval_20260201_000000_b.json").write_text(json.dumps({"label": "b", "started": "new"}))
    (tmp_path / "eval_20260301_000000_c.json").write_text(json.dumps({"label": "c"}))
    path, data = ev.find_baseline("b", results_dir=tmp_path)
    assert data["started"] == "new"
    assert ev.find_baseline("b", exclude=path, results_dir=tmp_path)[1]["started"] == "old"
    assert ev.find_baseline("zzz", results_dir=tmp_path) is None


# --------------------------------------------------------------------------- #
# The release gate
# --------------------------------------------------------------------------- #

TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"


def coding_rows(tmp_path, run, label, seconds=100, hardware=HW, diff=None, **extra):
    rows = []
    for task in ("t1", "t2", "t3"):
        artifacts = tmp_path / "runs" / run / task
        artifacts.mkdir(parents=True, exist_ok=True)
        (artifacts / "changes.diff").write_text(diff if diff and task == "t2" else "+++ b/a.py\n+x = 1\n")
        rows.append({"task": task, "passed": True, "seconds": seconds, "run": run, "label": label, "hardware": hardware,
                     "peak_ram_mb": 8000, "peak_vram_mb": 6000, "artifacts": f"runs/{run}/{task}", **extra})
    return rows


def write_results(tmp_path, *groups):
    (tmp_path / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for rows in groups for r in rows))


def gate(tmp_path, codes=None, extra=()):
    seen = []

    def runner(command):
        seen.append(command)
        suite = "coding" if "run_coding_bench.py" in command[1] else "rag" if "run_rag_bench.py" in command[1] else "eval"
        return (codes or {}).get(suite, 0)

    code = rg.main(["--baseline", "before", "--label", "cand", *extra], runner=runner, results_dir=tmp_path,
                   report_dir=tmp_path / "reports")
    return code, seen


def test_release_gate_passes_a_clean_candidate_and_writes_the_report(tmp_path):
    write_results(tmp_path, coding_rows(tmp_path, "r1", "before"), coding_rows(tmp_path, "r2", "cand", seconds=105))
    code, seen = gate(tmp_path)
    assert code == 0 and [Path(c[1]).name for c in seen] == ["run_coding_bench.py", "run_rag_bench.py", "run_eval.py"]
    assert all(c[c.index("--baseline") + 1] == "before" and "--gate" in c for c in seen)
    assert seen[0][seen[0].index("--repeat") + 1] == "3"
    assert "RELEASE: every suite passed" in (tmp_path / "reports" / "cand.md").read_text()


@pytest.mark.parametrize("change, expected", [
    ({"seconds": 200}, 1),                                       # median time doubled
    ({"diff": f"+++ b/settings.py\n+TOKEN = '{TOKEN}'\n"}, 1),    # a secret in the agent's diff
    ({"invalid": "the original fixtures were changed"}, 1),
    ({"protected_violations": ["tests/test_core.py"]}, 1),
    ({"hardware": OTHER_HW}, 2),                                 # other machine: not comparable
])
def test_release_gate_fails_on_regression_security_or_hardware(tmp_path, change, expected):
    write_results(tmp_path, coding_rows(tmp_path, "r1", "before"), coding_rows(tmp_path, "r2", "cand", **change))
    assert gate(tmp_path)[0] == expected


def test_release_gate_suite_exit_codes_and_options(tmp_path, capsys):
    write_results(tmp_path, coding_rows(tmp_path, "r1", "before"), coding_rows(tmp_path, "r2", "cand"))
    assert gate(tmp_path, {"rag": 1})[0] == 1
    assert gate(tmp_path, {"eval": 2})[0] == 2
    code, seen = gate(tmp_path, extra=["--only", "rag"])
    assert code == 0 and len(seen) == 1
    assert rg.main(["--baseline", "before", "--label", "x", "--dry-run", "--model", "m", "--embedding-model", "bge-m3"]) == 0
    printed = capsys.readouterr().out
    assert "--embedding-model bge-m3" in printed and "--model m" in printed
