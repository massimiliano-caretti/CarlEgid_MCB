"""
The per-machine tuning.json of the fine-tuning backends (scripts/training/lora_tuning.py, I213 A6) with fake
facts: equal-loss marking against the peft reference, the cache keyed by hardware and versions (stale when either
changes), the pick of `training_backend: auto` (fastest at an equal loss in THIS Python; a faster one in another
Python only named in a note), and the planner reading it; then the backend choice of carlegid_triton (TRK-1).
"""

from __future__ import annotations

import importlib

from tests.support.script_folders import add_script_folders

add_script_folders("training")
tuning = importlib.import_module("lora_tuning")
backends = importlib.import_module("lora_backends")
trainer = importlib.import_module("train_lora")

PYTHON = "/env/bin/python"
VERSIONS = {"torch": "2.11.0", "transformers": "5.15.0", "peft": "0.21.2", "bitsandbytes": "0.50.2",
            "triton": "3.6.0", "liger_kernel": "0.8.5", "unsloth": None, "unsloth_zoo": None}
PACKAGES = {**VERSIONS, "accelerate": "1.15.0"}
KEPT = importlib.import_module("carlegid_kernels.registry").kept()


def hardware(name="RTX 3070 Laptop", driver="580.1"):
    gpu = trainer.GpuFacts(name, 8192, 7000, 8.6, True, driver)
    return trainer.HardwareFacts(vendor="nvidia", gpus=[gpu], ram_mb=32000, backend="cuda")


def row(backend, speed, losses, python=PYTHON, versions=None):
    return {"backend": backend, "python": python, "tokens_per_s": speed, "step_s": 1.0, "peak_mb": 3000,
            "losses": losses, "versions": dict(versions or VERSIONS)}


def measured(**changes):
    rows = [row("peft", 800.0, [4.0, 3.5]), row("carlegid", 500.0, [4.001, 3.502]),
            row("liger", 900.0, [4.2, 3.9]),                                       # faster, but not the same loss
            row("unsloth", 1200.0, [4.003, 3.498], "/unsloth/bin/python", {**VERSIONS, "unsloth": "2026.11"}),
            {**row("carlegid_triton", 850.0, [4.002, 3.5]), "kernels": KEPT}]
    data = tuning.build(hardware(), rows, {"model": "m"}, clock=lambda: 0)
    data.update(changes)
    return data


def test_equal_loss_is_marked_against_the_peft_reference():
    rows = {r["backend"]: r for r in measured()["rows"]}
    assert rows["peft"]["loss_max_diff"] == 0.0 and rows["peft"]["loss_ok"]
    assert rows["carlegid"]["loss_ok"] and rows["carlegid"]["loss_max_diff"] == 0.002
    assert not rows["liger"]["loss_ok"] and rows["liger"]["loss_max_diff"] == 0.4
    assert not tuning.mark_equal_loss([row("carlegid", 1.0, [1.0])])[0]["loss_ok"]     # no reference: never ok


def test_auto_picks_the_fastest_at_an_equal_loss_in_this_python_and_names_a_faster_one_elsewhere():
    pick = tuning.pick(measured(), hardware(), PYTHON, PACKAGES)
    assert pick.backend == "carlegid_triton" and "850 tokens/s" in pick.reason
    assert any("unsloth measured faster" in note and "--python /unsloth/bin/python" in note for note in pick.notes)
    assert not any(note.startswith("liger") for note in pick.notes)                     # its loss differs
    other_kernels = measured()
    other_kernels["rows"][-1]["kernels"] = ["not", "these"]
    assert tuning.pick(other_kernels, hardware(), PYTHON, PACKAGES).backend == "peft"


def test_the_cache_is_stale_on_other_hardware_or_other_versions(tmp_path):
    path = tuning.write(tmp_path / "training" / tuning.FILE_NAME, measured())
    data = tuning.read(path)
    assert data and data["hardware"]["gpu"] == "RTX 3070 Laptop"
    other = tuning.pick(data, hardware(driver="590.0"), PYTHON, PACKAGES)
    assert other.backend == "" and "driver 580.1 -> 590.0" in other.reason
    upgraded = tuning.pick(data, hardware(), PYTHON, {**PACKAGES, "torch": "2.12.0"})
    assert upgraded.backend == "" and any("torch 2.11.0 -> 2.12.0" in note for note in upgraded.notes)
    assert any("another setup" in note for note in upgraded.notes)
    assert tuning.read(tmp_path / "missing.json") is None
    (tmp_path / "bad.json").write_text("{not json")
    assert tuning.read(tmp_path / "bad.json") is None
    assert tuning.pick(None, hardware(), PYTHON, PACKAGES).reason.startswith("no measured comparison")


def test_choose_reads_the_measurement_and_falls_back_to_carlegid_without_one():
    env = trainer.EnvFacts(PYTHON, PACKAGES)
    chosen = backends.choose(backends.TrainingOptions(measured=measured()), env, hardware())
    assert chosen.backend == "carlegid_triton" and chosen.reason.startswith("auto: measured fastest")
    assert chosen.chunked_loss and any("unsloth" in note for note in chosen.notes)
    stale = backends.choose(backends.TrainingOptions(measured=measured()), env, hardware("another GPU"))
    assert stale.backend == "carlegid" and "stale" in stale.reason
    asked = backends.choose(backends.TrainingOptions(backend="peft", measured=measured()), env, hardware())
    assert asked.backend == "peft" and asked.reason == "asked for peft"


def test_carlegid_triton_takes_the_kept_kernels_and_falls_back_without_triton():
    kept = importlib.import_module("carlegid_kernels.registry").kept()
    with_triton = backends.choose(backends.TrainingOptions(backend="carlegid_triton"),
                                  trainer.EnvFacts(PYTHON, PACKAGES), hardware())
    # an 8 GB card: the dequantisation cache is off by default there (PC-1.D, owner 2026-12-10)
    assert with_triton.kernels == [k for k in kept if k != "dequant_cache"]
    assert not with_triton.refusal and with_triton.chunked_loss
    assert not any("fallback" in note for note in with_triton.notes)
    without = backends.choose(backends.TrainingOptions(backend="carlegid_triton"),
                              trainer.EnvFacts(PYTHON, {**PACKAGES, "triton": None}), hardware())
    assert not without.refusal and any("PyTorch fallback" in note for note in without.notes)
    assert backends.estimate_chunked(without)


def test_the_measurement_is_not_a_setting():
    from types import SimpleNamespace
    options = backends.options_of(SimpleNamespace(mlresearch=SimpleNamespace(training_measured={"rows": []})))
    assert options.measured is None
