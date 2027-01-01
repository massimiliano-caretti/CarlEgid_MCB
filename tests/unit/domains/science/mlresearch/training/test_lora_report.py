"""
I213 E2, scripts/training/lora_report.py: a plan's backend, memory, speed, disk and energy, each with its basis:
measured on this machine (same hardware fingerprint, base and step shape), scaled from another measured run, or a
labelled estimate; energy only from a measured power; warnings when the estimate passes the caps.
"""

from __future__ import annotations

import importlib
import json
import os

from tests.support.script_folders import add_script_folders

add_script_folders("training")
report = importlib.import_module("lora_report")

PLAN = {"ok": True, "method": "lora", "backend": "carlegid", "backend_reason": "default", "chunked_loss": True,
        "packing": False, "recompute": "all", "seq_len": 1024, "batch_size": 2, "grad_accum": 8, "device": "cuda",
        "dtype": "bf16", "epochs": 2, "estimated_mb": 6000, "budget_mb": 7000, "estimated_disk_mb": 9000}
MODEL = {"params_b": 1.5}
DATA = {"train": 160, "validation": 16}
LIMITS = {"max_wall_s": 3 * 3600, "max_energy_wh": 500, "disk_margin_mb": 10240}


def measured(root, name, fingerprint="fp", plan=None, base="/m/base", wall=600.0, steps=20, energy=30.0, mtime=0):
    run_dir = root / name
    (run_dir / "metrics").mkdir(parents=True)
    (run_dir / "metrics" / "run_metrics.json").write_text(json.dumps(
        {"train_wall_s": wall, "steps": steps, "tokens_per_s": 900.0, "peak_vram_allocated_mb": 5500.0,
         "energy_wh": energy}))
    (run_dir / "reproducibility.json").write_text(json.dumps({"hardware_fingerprint": fingerprint}))
    (run_dir / "plan.json").write_text(json.dumps({"plan": plan or PLAN, "base_model": base, "model": MODEL}))
    if mtime:
        os.utime(run_dir, (mtime, mtime))
    return run_dir


def test_without_a_measured_run_every_number_is_a_labelled_estimate():
    row = report.plan_report(PLAN, MODEL, DATA, "cuda", LIMITS, [], "/m/base", 50_000)
    assert row["backend"]["backend"] == "carlegid" and row["backend"]["chunked_loss"] is True
    assert row["memory"]["vram_mb"] == 6000 and row["memory"]["basis"].startswith("estimate")
    assert row["speed"]["total_steps"] == 20 and "ASSUMED 25 effective TFLOPS" in row["speed"]["basis"]
    per_token = 6 * 1.5e9 / 25e12
    assert row["speed"]["seconds_per_step"] == round(per_token * 1024 * 16, 3)
    assert row["energy"]["wh"] is None and "no run with a measured power" in row["energy"]["basis"]
    assert row["disk"]["run_mb"] == 9000 and row["disk"]["free_mb"] == 50_000 and row["warnings"] == []
    assert any(line.startswith("Energy: unknown") for line in report.format_report(row))


def test_a_measured_run_of_this_machine_is_used_and_others_are_ignored(tmp_path):
    measured(tmp_path, "same", mtime=2_000_000_000)
    measured(tmp_path, "elsewhere", fingerprint="other")
    (tmp_path / "unfinished").mkdir()
    runs = report.measured_runs(tmp_path, "fp")
    assert [run["handle"] for run in runs] == ["same"] and runs[0]["power_w"] == 30.0 * 3600 / 600
    row = report.plan_report(PLAN, MODEL, DATA, "cuda", LIMITS, runs, "/m/base")
    assert row["speed"]["seconds_per_step"] == 30.0 and row["speed"]["basis"].startswith("measured: run same")
    assert row["speed"]["hours"] == round(30.0 * 20 / 3600, 2) and row["speed"]["tokens_per_s"] == 900.0
    assert row["memory"]["measured_peak_vram_mb"] == 5500.0
    assert row["energy"]["wh"] == round(180.0 * 600 / 3600, 1) and row["energy"]["average_w"] == 180.0


def test_another_shape_is_scaled_and_the_caps_warn(tmp_path):
    measured(tmp_path, "small", plan={**PLAN, "seq_len": 512}, base="/m/other")
    runs = report.measured_runs(tmp_path, "fp")
    big = {**MODEL, "params_b": 15.0}
    row = report.plan_report(PLAN, big, {"train": 16000}, "cuda", LIMITS, runs, "/m/base", 1000)
    assert row["speed"]["basis"].startswith("scaled from measured run small") and "x20.00" in row["speed"]["basis"]
    assert row["speed"]["seconds_per_step"] == 600.0
    assert "memory" in row and "measured_peak_vram_mb" not in row["memory"]
    assert len(row["warnings"]) == 3                       # time cap, energy cap, disk
    assert any("over the 3.0 h cap" in text for text in row["warnings"])


def test_a_plan_that_cannot_run_reports_no_speed():
    row = report.plan_report({"ok": False}, MODEL, DATA, "", LIMITS, [], "")
    assert row["speed"]["basis"] == "no plan" and row["speed"]["hours"] is None
