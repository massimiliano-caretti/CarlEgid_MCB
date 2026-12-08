"""
The coding model proposal (engine/api/coding_model_proposal.py): today's measurement (tests/fixtures/coding_bench, the
two v2 runs of 2026-12-07/08 on this computer, trimmed of their environment) proposes qwen3.6-35b-a3b over qwen3.5:9b
with the measured numbers; the rule needs a clear gain (+5 passed, no more false "done", the one-sided McNemar test,
not twice as slow); only complete, comparable runs of this machine count; the owner's answers are kept in a versioned
file that a newer CarlEgid's copy never loses.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from engine.api import coding_model_proposal as proposals

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "coding_bench" / "results.jsonl"
MEASURED_HERE = {"cpu": "12th Gen Intel(R) Core(TM) i7-12700H", "threads": 20, "ram_gb": 62, "arch": "x86_64",
                 "os": "Linux"}
HERE = {"cpu": "Test CPU", "threads": 8, "ram_gb": 32, "arch": "x86_64", "os": "Linux"}
HARDWARE = {**HERE, "gpus": [{"name": "Test GPU", "memory_mb": 8192}], "id": "0123456789ab", "accelerator": "nvidia"}
SUITE = frozenset(f"v2/{index:02d}_task" for index in range(1, 25))
TASKS = sorted(SUITE)


def rows(run: str, model: str, passed: int, false_done: int = 0, seconds: float = 300, skipped: int = 0,
         **extra) -> list[dict]:
    """A run over SUITE: the first `passed` tasks pass, the next `false_done` claim done and fail, the last `skipped`
    are skipped (a missing toolchain)."""
    found = []
    for index, task in enumerate(TASKS):
        if index >= len(TASKS) - skipped:
            found.append({"run": run, "label": run, "suite": "v2", "task": task, "passed": False, "seconds": 0,
                          "skipped": "missing toolchain: go"})
            continue
        found.append({"run": run, "label": run, "suite": "v2", "task": task, "mode": "carlegid", "model": model,
                      "resolved_model": model, "passed": index < passed,
                      "false_done": passed <= index < passed + false_done, "seconds": seconds, "time_budget_s": 900,
                      "effort": "normal", "hardware": HARDWARE, "stop_reason": "finished", **extra})
    return found


def runs_of(tmp_path, *groups: list[dict]) -> dict[str, proposals.Run]:
    path = tmp_path / "results.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for group in groups for row in group), encoding="utf-8")
    return proposals.read_runs(path)


def best(tmp_path, *groups, current="small:9b", installed=("small:9b", "big:35b"), here=HERE, suite=SUITE):
    found = proposals.candidates(runs_of(tmp_path, *groups), current, set(installed), suite, here)
    return found[0][2] if found else None


BASE = ("20261201_100000", "small:9b")
NEXT = ("20261202_100000", "big:35b")


# --------------------------------------------------------------------------- #
# Today's measurement
# --------------------------------------------------------------------------- #

def test_todays_measurement_proposes_the_35b_with_its_numbers():
    runs = proposals.read_runs(FIXTURE)
    assert {run.label for run in runs.values()} == {"baseline-0621m", "moe35b-gm"}
    suite = proposals.suite_tasks()                                    # bench/suite_v2 as the repository ships it
    assert len(suite) == 32 and all(suite <= set(run.tasks) for run in runs.values())
    found = proposals.candidates(runs, "qwen3.5:9b", {"qwen3.5:9b", "qwen3.6-35b-a3b"}, suite, MEASURED_HERE)
    assert len(found) == 1
    current, candidate, compared = found[0]
    assert (current.model, candidate.model) == ("qwen3.5:9b", "qwen3.6-35b-a3b")
    assert compared["tasks"] == 28 and compared["only_candidate"] == 14 and compared["only_current"] == 0
    assert compared["p_value"] < 0.001
    assert {key: compared["current"][key] for key in ("passed", "false_done", "median_s", "measured_at")} == \
        {"passed": 11, "false_done": 7, "median_s": 549.5, "measured_at": "2026-12-07"}
    assert {key: compared["candidate"][key] for key in ("passed", "false_done", "median_s", "peak_vram_mb")} == \
        {"passed": 25, "false_done": 2, "median_s": 294.0, "peak_vram_mb": 7718}
    assert proposals.proposal_id(current, candidate) == proposals.proposal_id(current, candidate)   # stable
    other = proposals.candidates(runs, "qwen3.6-35b-a3b", {"qwen3.5:9b", "qwen3.6-35b-a3b"}, suite, MEASURED_HERE)
    assert other == []                                                  # the weaker model is never proposed back
    assert proposals.candidates(runs, "qwen3.5:9b", {"qwen3.5:9b"}, suite, MEASURED_HERE) == []   # not installed
    assert proposals.candidates(runs, "qwen3.5:9b", {"qwen3.5:9b", "qwen3.6-35b-a3b"}, suite, HERE) == []  # elsewhere


# --------------------------------------------------------------------------- #
# The rule
# --------------------------------------------------------------------------- #

def test_the_sign_test():
    assert proposals.sign_test(0, 0) == 1.0
    assert proposals.sign_test(5, 0) == pytest.approx(0.03125)
    assert proposals.sign_test(6, 1) == pytest.approx(0.0625)
    assert proposals.sign_test(14, 0) == pytest.approx(2 ** -14)
    assert proposals.sign_test(0, 5) == 1.0


def test_a_clear_gain_is_needed(tmp_path):
    current = rows(*BASE, passed=10, false_done=2)
    assert best(tmp_path, current, rows(*NEXT, passed=14)) is None                     # +4: not enough
    assert best(tmp_path, current, rows(*NEXT, passed=15))["candidate"]["passed"] == 15  # +5, 5 to 0: p 0.031
    assert best(tmp_path, current, rows(*NEXT, passed=15, false_done=3)) is None          # more false "done"
    assert best(tmp_path, current, rows(*NEXT, passed=15, seconds=601)) is None           # over twice as slow
    assert best(tmp_path, current, rows(*NEXT, passed=15, seconds=600)) is not None
    # +5 overall, but 6 tasks to 1 between the two: p 0.0625, the noise of one run can explain it
    worse = rows(*BASE, passed=10)
    worse[20]["passed"] = True
    assert best(tmp_path, worse, rows(*NEXT, passed=16)) is None
    assert best(tmp_path, worse, rows(*NEXT, passed=17)) is not None                     # 7 to 1: p 0.035


def test_only_complete_comparable_runs_of_this_machine_count(tmp_path):
    current = rows(*BASE, passed=10)
    good = rows(*NEXT, passed=20)
    assert best(tmp_path, current, good) is not None
    assert best(tmp_path, current, good[:-1]) is None                                  # a task of the suite missing
    assert best(tmp_path, current, rows(*NEXT, passed=20, mode="raw")) is None          # not CarlEgid's harness
    assert best(tmp_path, current, rows(*NEXT, passed=20, plan={"id": "p", "arm": "a", "seed": 1})) is None
    assert best(tmp_path, current, rows(*NEXT, passed=20, effort="deep")) is None       # another setup
    assert best(tmp_path, current, rows(*NEXT, passed=20, time_budget_s=1800)) is None  # another time budget
    elsewhere = {**HARDWARE, "cpu": "Other CPU", "id": "ffffffffffff"}
    assert best(tmp_path, current, rows(*NEXT, passed=20, hardware=elsewhere)) is None
    assert best(tmp_path, current, rows("20270115_100000", "big:35b", passed=20)) is None   # 45 days apart
    assert best(tmp_path, current, rows(*NEXT, passed=20, skipped=5)) is None         # 19 paired tasks < 20
    assert best(tmp_path, current, rows(*NEXT, passed=20, skipped=4)) is not None
    assert best(tmp_path, current, good, suite=frozenset()) is None                    # no suite folder: none
    assert best(tmp_path, rows(*BASE, passed=10, hardware=None), good) is None         # an older row: no fingerprint
    mixed = good[:12] + rows(NEXT[0], "other:7b", passed=20)[12:]
    assert best(tmp_path, current, mixed) is None                                       # two models in one run


def test_the_latest_run_of_each_model_and_repeats_pass_only_when_all_do(tmp_path):
    current = rows(*BASE, passed=10)
    old = rows(*NEXT, passed=20)
    newer = rows("20261203_100000", "big:35b", passed=12)
    assert best(tmp_path, current, old, newer) is None                    # the latest run of big:35b decides
    repeated = rows(*NEXT, passed=20, repeat=1) + rows(*NEXT, passed=15, repeat=2)
    found = best(tmp_path, current, repeated)
    assert found["candidate"]["passed"] == 15                             # pass^k: both attempts had to pass
    infra = rows(*NEXT, passed=20)
    for row in infra[20:]:
        row["stop_reason"] = "error"                                      # an engine error is not the model's fault
    assert best(tmp_path, current, infra)["tasks"] == 20
    infra[19]["check_not_run"] = True                                     # 19 graded tasks left: too few
    assert best(tmp_path, current, infra) is None


def test_a_busy_gpu_flag_does_not_drop_a_task(tmp_path):
    found = best(tmp_path, rows(*BASE, passed=10), rows(*NEXT, passed=20, gpu_busy=True))
    assert found["tasks"] == 24


def test_the_gpu_is_compared_only_when_the_planner_sees_one():
    class Gpu:
        available, total_mb = True, 8192

    assert proposals.same_gpu(HARDWARE, Gpu())
    assert not proposals.same_gpu({**HARDWARE, "gpus": [{"memory_mb": 16384}]}, Gpu())
    assert not proposals.same_gpu({**HARDWARE, "gpus": []}, Gpu())
    assert proposals.same_gpu({**HARDWARE, "gpus": []}, None)


# --------------------------------------------------------------------------- #
# Reading the results
# --------------------------------------------------------------------------- #

def test_the_results_are_parsed_again_only_when_the_file_changes(tmp_path):
    path = tmp_path / "results.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows(*BASE, passed=10)) + '{"suite": "v2", broken\n'
                    + json.dumps({"run": "x", "suite": "v1", "task": "01", "passed": True}) + "\n", encoding="utf-8")
    first = proposals.read_runs(path)
    assert list(first) == [BASE[0]] and proposals.read_runs(path) is first
    kept = first[BASE[0]].tasks[TASKS[0]][0]
    assert "hardware" not in kept and kept["passed"] is True                  # a row keeps only what the rule reads
    time.sleep(0.01)
    with path.open("a", encoding="utf-8") as handle:
        handle.write("".join(json.dumps(row) + "\n" for row in rows(*NEXT, passed=20)))
    assert set(proposals.read_runs(path)) == {BASE[0], NEXT[0]}
    assert proposals.read_runs(tmp_path / "missing.jsonl") == {}


# --------------------------------------------------------------------------- #
# The owner's answers
# --------------------------------------------------------------------------- #

FOUND = {"id": "abc", "model": "big:35b", "current": {"model": "small:9b", "run": BASE[0]},
         "candidate": {"model": "big:35b", "run": NEXT[0]}}


def test_answers_are_kept_and_a_newer_file_is_never_rewritten(tmp_path):
    assert proposals.decisions(tmp_path) == set()
    assert proposals.decide(tmp_path, FOUND, proposals.DISMISSED, "owner")
    saved = json.loads((tmp_path / proposals.FILE_NAME).read_text(encoding="utf-8"))
    assert saved["version"] == 1 and saved["decisions"]["abc"]["status"] == "dismissed"
    assert saved["decisions"]["abc"]["runs"] == [BASE[0], NEXT[0]] and proposals.decisions(tmp_path) == {"abc"}
    assert not proposals.decide(tmp_path, {**FOUND, "id": "x"}, "maybe", "owner")
    (tmp_path / proposals.FILE_NAME).write_text("{broken", encoding="utf-8")
    assert proposals.decisions(tmp_path) == set()                           # unreadable: no decision, rewritten later
    assert proposals.decide(tmp_path, FOUND, proposals.ACCEPTED, "owner") and proposals.decisions(tmp_path) == {"abc"}
    newer = {"version": 2, "decisions": {"abc": {"status": "dismissed"}}, "more": True}
    (tmp_path / proposals.FILE_NAME).write_text(json.dumps(newer), encoding="utf-8")
    assert proposals.decisions(tmp_path) == set()
    assert not proposals.decide(tmp_path, FOUND, proposals.DISMISSED, "owner")
    assert json.loads((tmp_path / proposals.FILE_NAME).read_text(encoding="utf-8")) == newer


def test_only_the_newest_answers_are_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(proposals, "KEEP_DECISIONS", 3)
    for index in range(5):
        assert proposals.decide(tmp_path, {**FOUND, "id": f"p{index}"}, proposals.DISMISSED, "owner")
        time.sleep(0.002)
    assert proposals.decisions(tmp_path) == {"p2", "p3", "p4"}
