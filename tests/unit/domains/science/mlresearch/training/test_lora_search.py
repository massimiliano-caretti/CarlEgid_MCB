"""
The small budgeted hyperparameter search (scripts/training/lora_search.py, I213 E3) with a fake trial runner: the
grid around the plan, no search without validation examples, the per-epoch early stop, the caps shared by the
trials, the winner by the last validation loss, a paused trial ending the search, the trials in the ML registry.
"""

from __future__ import annotations

import importlib
import json

from tests.support.script_folders import add_script_folders

add_script_folders("training")
search = importlib.import_module("lora_search")
worker = importlib.import_module("lora_worker")


def test_grid_starts_from_the_plan_and_is_capped():
    grid = search.trial_grid(16, 2e-4, 4)
    assert [(t.rank, t.learning_rate) for t in grid] == [(16, 2e-4), (16, 1e-4), (16, 4e-4), (8, 2e-4)]
    assert len(search.trial_grid(16, 2e-4, 50)) == search.MAX_TRIALS
    assert all(t.rank >= search.MIN_RANK for t in search.trial_grid(4, 1e-4, 6))
    assert len({t.name for t in search.trial_grid(4, 1e-4, 6)}) == 6


def test_no_search_without_validation_or_with_one_trial():
    assert "no validation" in search.search_refusal(0, 4)
    assert "at least 2" in search.search_refusal(10, 1)
    assert search.search_refusal(10, 3) == ""


def test_prune_against_the_best_curve_at_the_same_epoch():
    best = [2.0, 1.5, 1.2]
    assert not search.should_prune([2.01], best)                    # inside the margin
    assert search.should_prune([2.2], best)
    assert search.should_prune([1.9, 1.6], best)
    assert not search.should_prune([1.9, 1.4, 1.3, 1.0], best)      # longer than the reference: never pruned
    assert not search.should_prune([5.0], [])


def fake_start(curves, pruned_names=(), codes=None):
    seen = []

    def start(run_dir, job):
        seen.append(job)
        name = job["search"]["trial"]
        curve = curves[name.split("-")[1]]
        best = job["search"]["best_curve"]
        written, reason = [], ""
        for value in curve:                                         # as the worker's on_evaluate would
            written.append(value)
            if search.should_prune(written, best):
                reason = search.PRUNED
                break
        (run_dir / "metrics").mkdir(parents=True, exist_ok=True)
        (run_dir / "metrics" / search.CURVE_FILE).write_text("".join(json.dumps({"eval_loss": v}) + "\n"
                                                                     for v in written))
        (run_dir / "progress.json").write_text(json.dumps({"exit": {"reason": reason}}))
        return (codes or {}).get(name.split("-")[1], 3 if reason else 0)
    return start, seen


def test_the_search_keeps_the_best_prunes_the_worse_and_logs_every_trial(tmp_path):
    job = {"plan": {"lora_rank": 16, "lora_alpha": 32, "learning_rate": 2e-4}, "seed": 7,
           "limits": {"max_wall_s": 3600.0, "max_energy_wh": 300.0}}
    curves = {"1": [2.0, 1.6], "2": [2.5, 2.4], "3": [1.9, 1.4]}
    start, seen = fake_start(curves)
    store = tmp_path / "mlruns"
    result = search.run_search(tmp_path / "s", job, search.trial_grid(16, 2e-4, 3), start, store=store, log=lambda _: None)
    assert result["winner"].startswith("trial-3")
    rows = {row["name"].split("-")[1]: row for row in result["trials"]}
    assert rows["2"]["pruned"] and rows["2"]["curve"] == [2.5] and rows["2"]["final_eval_loss"] is None
    assert seen[0]["limits"]["max_wall_s"] == 1200.0 and seen[0]["limits"]["max_energy_wh"] == 100.0
    assert seen[1]["plan"]["learning_rate"] == 1e-4 and seen[2]["plan"]["lora_rank"] == 16
    assert seen[1]["search"]["best_curve"] == [2.0, 1.6] and job["limits"]["max_wall_s"] == 3600.0   # job untouched
    assert json.loads((tmp_path / "s" / "search.json").read_text())["winner"] == result["winner"]
    from engine.domains.science.mlresearch import registry
    logged = registry.runs(store, search.EXPERIMENT)
    assert len(logged) == 3


def test_a_paused_trial_ends_the_search(tmp_path):
    job = {"plan": {"lora_rank": 8, "lora_alpha": 16, "learning_rate": 1e-4}, "seed": 1, "limits": {}}
    start, seen = fake_start({"1": [2.0], "2": [1.0], "3": [0.5]}, codes={"2": 75})
    result = search.run_search(tmp_path / "s", job, search.trial_grid(8, 1e-4, 3), start, log=lambda _: None)
    assert len(seen) == 2 and "exit code 75" in result["stopped"] and result["winner"].startswith("trial-1")


def test_the_worker_writes_the_curve_and_prunes(tmp_path):
    assert not worker.curve_step(tmp_path, None, 2.0)
    assert worker.curve_step(tmp_path, {"best_curve": [2.5, 1.0], "margin": 0.02}, 1.5)
    assert search.read_curve(tmp_path) == [2.0, 1.5]
