"""
I213 E4, scripts/training/keep_gate.py: the keep / reject decision of a tuned model against its base, with fake
scores only (no model, no Ollama, no GPU). The frozen-set leg is a paired bootstrap of the loss difference, run_eval a
paired McNemar (a drop is caught sooner than a gain), the coding bench paired_stats' interval; a missing frozen set
gives 'not measured', never 'keep'; the gate is advisory (it writes keep_gate.json and deletes nothing) and
lora_report prints it.
"""

from __future__ import annotations

import importlib

from tests.support.script_folders import add_script_folders

add_script_folders("training", "bench")
gate = importlib.import_module("keep_gate")
report = importlib.import_module("lora_report")


def losses(base: list[float], tuned: list[float], tokens: int = 10) -> dict:
    return {"base": [{"loss": x, "tokens": tokens} for x in base], "tuned": [{"loss": x, "tokens": tokens} for x in tuned]}


def run_eval(passed: list[bool]) -> dict:
    return {"results": [{"id": f"c{i}", "status": "PASSED" if ok else "FAILED"} for i, ok in enumerate(passed)]}


BASE = [1.2, 1.0, 1.4, 0.9, 1.1, 1.3, 1.05, 0.95, 1.25, 1.15] * 3


def test_the_holdout_leg_needs_its_interval_to_exclude_zero():
    better = gate.holdout_leg(losses(BASE, [x - 0.1 for x in BASE]))
    assert better["status"] == gate.BETTER and better["diff_hi"] < 0 and better["examples"] == 30
    assert better["perplexity_tuned"] < better["perplexity_base"]
    worse = gate.holdout_leg(losses(BASE, [x + 0.05 for x in BASE]))
    assert worse["status"] == gate.WORSE and worse["diff_lo"] > 0
    noisy = [x + (0.3 if i % 2 else -0.3) for i, x in enumerate(BASE)]
    assert gate.holdout_leg(losses(BASE, noisy))["status"] == gate.SAME
    assert gate.holdout_leg(None)["status"] == gate.NOT_MEASURED
    assert gate.holdout_leg({"error": "CUDA out of memory"})["status"] == gate.NOT_MEASURED
    assert gate.holdout_leg(losses([1.0], [1.0, 2.0]))["status"] == gate.NOT_MEASURED
    assert gate.holdout_leg(losses(BASE, noisy)) == gate.holdout_leg(losses(BASE, noisy))     # seeded


def test_the_eval_leg_is_paired_and_catches_a_drop_sooner_than_a_gain():
    base = run_eval([True] * 4 + [False] * 6)
    assert gate.eval_leg(base, run_eval([True] * 4 + [False] * 6))["status"] == gate.SAME
    two_lost = gate.eval_leg(base, run_eval([True] * 2 + [False] * 8))
    assert two_lost["status"] == gate.WORSE and two_lost["lost"] == 2 and two_lost["mcnemar_p"] == 0.5
    two_won = gate.eval_leg(base, run_eval([True] * 6 + [False] * 4))
    assert two_won["status"] == gate.SAME                  # p = 0.5: not enough to call it better
    six_won = gate.eval_leg(run_eval([False] * 10), run_eval([True] * 6 + [False] * 4))
    assert six_won["status"] == gate.BETTER and six_won["mcnemar_p"] < gate.ALPHA
    assert gate.eval_leg(None, base)["status"] == gate.NOT_MEASURED
    other = {"results": [{"id": "x", "passed": True}]}
    assert gate.eval_leg(base, other)["status"] == gate.NOT_MEASURED


def test_the_bench_leg_pairs_tasks_and_is_optional():
    rows = lambda passes: [{"task": f"t{i}", "passed": ok, "seconds": 10} for i, ok in enumerate(passes)]  # noqa: E731
    assert gate.bench_leg(None, None)["status"] == gate.NOT_MEASURED
    better = gate.bench_leg(rows([False] * 12), rows([True] * 10 + [False] * 2))
    assert better["status"] == gate.BETTER and better["tasks"] == 12
    assert gate.bench_leg(rows([True] * 12), rows([False] * 10 + [True] * 2))["status"] == gate.WORSE
    assert gate.bench_units([{"task": "a", "passed": True}, {"task": "a", "passed": False},
                             {"task": "b", "skipped": True}]) == {("a", 0): {"passed": True, "seconds": 0.0},
                                                                  ("a", 1): {"passed": False, "seconds": 0.0}}


def test_the_rule_keep_reject_not_measured():
    good, flat = losses(BASE, [x - 0.1 for x in BASE]), losses(BASE, BASE)
    same = run_eval([True] * 4 + [False] * 6)
    kept = gate.gate(good, same, same)
    assert kept["verdict"] == "keep" and kept["advisory"] is True and "holdout" in kept["why"]
    assert gate.gate(flat, same, same)["verdict"] == "reject"            # nothing gained
    dropped = gate.gate(good, same, run_eval([True] * 1 + [False] * 9))
    assert dropped["verdict"] == "reject" and "run_eval" in dropped["why"]
    bench_drop = gate.gate(good, same, same, [{"task": f"t{i}", "passed": True} for i in range(12)],
                           [{"task": f"t{i}", "passed": False} for i in range(12)])
    assert bench_drop["verdict"] == "reject" and "coding_bench" in bench_drop["why"]


def test_a_missing_frozen_set_is_never_keep():
    six_won = gate.gate(None, run_eval([False] * 10), run_eval([True] * 6 + [False] * 4))
    assert six_won["legs"]["run_eval"]["status"] == gate.BETTER
    assert six_won["verdict"] == "not measured" and "holdout" in six_won["why"]
    assert gate.gate(losses(BASE, [x - 0.1 for x in BASE]), None, None)["verdict"] == "not measured"
    worse = gate.gate(None, run_eval([True] * 10), run_eval([False] * 10))
    assert worse["verdict"] == "reject"                   # a drop is reported even without the frozen set


def test_the_gate_is_written_and_reported_without_deleting_anything(tmp_path):
    adapter = tmp_path / "adapter"
    adapter.mkdir()
    (adapter / "adapter_model.safetensors").write_bytes(b"w")
    assert report.keep_gate_lines(tmp_path) == []
    result = gate.gate(None, None, None, facts={"run": tmp_path.name})
    path = gate.write_gate(tmp_path, result)
    assert path.name == gate.GATE_FILE and (adapter / "adapter_model.safetensors").read_bytes() == b"w"
    lines = report.keep_gate_lines(tmp_path)
    assert lines[0].startswith("Keep gate: NOT MEASURED") and "nothing is deleted" in lines[0]
    assert any(line.startswith("  holdout: not measured") for line in lines)
    assert not list(tmp_path.glob(".*.tmp"))
