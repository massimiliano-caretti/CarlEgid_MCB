"""
CA-7 (B16): runs side by side (training/run_compare.py) from the files a run records: run_config.yaml (written as
train_lora.py writes it, lora_fit.record_config), plan.json, reproducibility.json, run.json, metrics/run_metrics.json and
metrics/eval.json. Two runs that differ only in the learning rate show exactly that one difference; "repeat with one
change" writes a new configuration identical to the run's own byte for byte except that field, refuses an unknown field,
a refused value or no change, and never replaces a file.
"""

from __future__ import annotations

import copy
import difflib
import importlib
from pathlib import Path

import pytest

from engine.domains.science.mlresearch.training import run_compare, run_config
from engine.domains.science.mlresearch.training import run_files as files
from tests.support.script_folders import add_script_folders

add_script_folders("training")
lora_fit = importlib.import_module("lora_fit")

JOB = {"base_model": "/models/qwen3-1.7b", "data_dir": "/data/set", "seed": 42, "kind": "lora",
       "plan": {"ok": True, "method": "qlora", "device": "cuda", "dtype": "bf16", "seq_len": 1024, "batch_size": 2,
                "grad_accum": 8, "lora_rank": 16, "lora_alpha": 32, "epochs": 2, "learning_rate": 2e-4, "seed": 42,
                "backend": "carlegid", "packing": True, "chunked_loss": True, "optim": "", "estimated_mb": 5200}}
MEASURES = {"segments": 1, "steps": 40, "tokens_trained": 81920, "tokens_per_s": 1530.5, "train_wall_s": 53.5,
            "run_wall_s": 61.0, "peak_vram_allocated_mb": 4870.2, "peak_device_used_mb": 6120.0, "peak_rss_mb": 3011.4,
            "energy_wh": 1.42, "device": "cuda", "versions": {"torch": "2.5.1"}}
EVALUATED = {"eval_loss": 1.234, "eval_mean_token_accuracy": 0.71, "eval_runtime": 3.2, "epoch": 2.0}


def make_run(root: Path, name: str, change: dict | None = None, hyper: dict | None = None,
             measures: dict | None = None) -> Path:
    """A finished run's folder as train_lora.py, the worker and the supervisor leave it."""
    run_dir = root / name
    run_dir.mkdir(parents=True)
    job = copy.deepcopy(JOB)
    job["plan"].update(change or {})
    if hyper:
        job["hyper"] = hyper
    files.write_json(run_dir / files.PLAN, job)
    lora_fit.record_config(run_dir, job, 0)
    files.write_json(run_dir / files.REPRODUCIBILITY, {"seed": job["plan"]["seed"], "hardware_fingerprint": "abc123",
                                                       "dataset": {"version": "d" * 64, "files": {}}})
    files.write_json(run_dir / files.RUN, {"status": files.FINISHED})
    files.write_json(run_dir / files.METRICS / files.RUN_METRICS, measures or MEASURES)
    files.write_json(run_dir / files.METRICS / "eval.json", EVALUATED)
    return run_dir


def changed_lines(before: str, after: str) -> list[str]:
    return [line for line in difflib.ndiff(before.splitlines(keepends=True), after.splitlines(keepends=True))
            if line[:1] in "+-"]


# --------------------------------------------------------------------------- #
# Side by side
# --------------------------------------------------------------------------- #

def test_two_runs_that_differ_only_in_the_learning_rate_show_that_one_difference(tmp_path):
    first = make_run(tmp_path, "qwen-a")
    second = make_run(tmp_path, "qwen-b", {"learning_rate": 1e-4})
    result = run_compare.compare([first, second])
    assert result["differing"] == ["params.learning_rate"]
    by_run = {row["handle"]: row["fields"] for row in result["runs"]}
    assert by_run["qwen-a"]["params.learning_rate"] == 2e-4 and by_run["qwen-b"]["params.learning_rate"] == 1e-4
    fields = by_run["qwen-a"]
    assert fields["data_hash"] == "d" * 64 and fields["seed"] == 42 and fields["hardware"] == "abc123"
    assert fields["peak_vram_mb"] == 4870.2 and fields["tokens_per_s"] == 1530.5 and fields["energy_wh"] == 1.42
    assert fields["train_wall_s"] == 53.5 and fields["run_wall_s"] == 61.0
    assert fields["eval.loss"] == 1.234 and fields["eval.mean_token_accuracy"] == 0.71
    assert "eval.runtime" not in fields and "eval.epoch" not in fields            # timings, not quality
    assert fields["plan.batch_size"] == 2 and fields["params.rank"] == 16 and "params.seed" not in fields
    groups = [field["group"] for field in result["fields"]]
    assert groups == sorted(groups, key=run_compare.GROUPS.index)                  # inputs first, quality last
    assert "params.learning_rate" in result["repeatable"] and "seed" in result["repeatable"]
    assert "data_hash" not in result["repeatable"] and "tokens_per_s" not in result["repeatable"]


def test_measures_a_seed_and_a_missing_record_are_differences_too(tmp_path):
    first = make_run(tmp_path, "a")
    second = make_run(tmp_path, "b", {"seed": 7}, measures={**MEASURES, "tokens_per_s": 1700.0})
    (second / files.METRICS / "eval.json").unlink()
    result = run_compare.compare([first, second])
    assert result["differing"] == ["seed", "tokens_per_s", "eval.loss", "eval.mean_token_accuracy"]
    assert result["runs"][1]["fields"]["eval.loss"] is None


def test_a_run_without_its_configuration_record_uses_its_plan(tmp_path):
    run_dir = make_run(tmp_path, "old")
    (run_dir / run_config.RECORD).unlink()
    fields = run_compare.compare([run_dir])["runs"][0]["fields"]
    assert fields["params.learning_rate"] == 2e-4 and fields["params.rank"] == 16 and fields["params.data"] == "/data/set"
    with pytest.raises(ValueError, match="no run_config.yaml"):
        run_compare.clone_with_change(run_dir, "learning_rate", 1e-4, tmp_path / "configs")


def test_the_number_of_runs_is_bounded(tmp_path):
    with pytest.raises(ValueError):
        run_compare.compare([])
    with pytest.raises(ValueError, match="at most"):
        run_compare.compare([tmp_path / str(n) for n in range(run_compare.MAX_RUNS + 1)])


# --------------------------------------------------------------------------- #
# Repeat with one change
# --------------------------------------------------------------------------- #

def test_the_clone_keeps_everything_else_byte_for_byte(tmp_path):
    run_dir = make_run(tmp_path, "qwen-a")
    configs = tmp_path / "configs"
    source = (run_dir / run_config.RECORD).read_text(encoding="utf-8")
    made = run_compare.clone_with_change(run_dir, "params.learning_rate", "0.0003", configs)
    clone = Path(made["path"]).read_text(encoding="utf-8")
    assert made["name"] == "qwen-a-learning_rate" and made["field"] == "learning_rate" and made["value"] == 3e-4
    assert changed_lines(source, clone) == ["-   learning_rate: 0.0002\n", "+   learning_rate: 0.0003\n"]
    before, after = run_config.parse(source), run_config.parse(clone)
    assert after == {**before, "learning_rate": 3e-4} and made["args"] == after
    second = run_compare.clone_with_change(run_dir, "learning_rate", 1e-4, configs)
    assert second["name"] == "qwen-a-learning_rate-2"                             # never replaces the first
    assert Path(made["path"]).read_text(encoding="utf-8") == clone


def test_a_run_setting_a_block_list_and_an_absent_key_change_only_their_lines(tmp_path):
    run_dir = make_run(tmp_path, "r", hyper={"target_modules": ["q_proj", "v_proj"]})
    configs = tmp_path / "configs"
    source = (run_dir / run_config.RECORD).read_text(encoding="utf-8")
    assert "  - q_proj\n" in source                                              # a block list under the key
    seed = Path(run_compare.clone_with_change(run_dir, "seed", "7", configs)["path"]).read_text(encoding="utf-8")
    assert changed_lines(source, seed) == ["- seed: 42\n", "+ seed: 7\n"]
    modules = run_compare.clone_with_change(run_dir, "target_modules", "q_proj,k_proj,v_proj", configs)
    text = Path(modules["path"]).read_text(encoding="utf-8")
    assert changed_lines(source, text) == ["+   - k_proj\n"]
    assert run_config.parse(text)["target_modules"] == ["q_proj", "k_proj", "v_proj"]
    layers = Path(run_compare.clone_with_change(run_dir, "layers", "20-21", configs)["path"]).read_text(encoding="utf-8")
    assert changed_lines(source, layers) == ["+   layers:\n", "+   - 20\n", "+   - 21\n"]
    dora = Path(run_compare.clone_with_change(run_dir, "use_dora", "true", configs)["path"]).read_text(encoding="utf-8")
    assert changed_lines(source, dora) == ["-   use_dora: false\n", "+   use_dora: true\n"]
    named = Path(run_compare.clone_with_change(run_dir, "name", "again", configs)["path"]).read_text(encoding="utf-8")
    assert changed_lines(source, named) == ["+ name: again\n"] and named.index("name: again") < named.index("hyperparameters:")


def test_refusals_write_nothing(tmp_path):
    run_dir = make_run(tmp_path, "r")
    configs = tmp_path / "configs"
    for field, value, why in (("data_hash", "x", "not a setting"), ("tokens_per_s", 1, "not a setting"),
                              ("plan.batch_size", 4, "not a setting"), ("learning_rate", 5, "between"),
                              ("learning_rate", 2e-4, "nothing would change"), ("rank", "many", "a whole number"),
                              ("use_dora", "maybe", "true or false"), ("optimizer", "lion", "one of"),
                              ("learning_rate", None, "give its new value"), ("epochs", "  ", "give its new value")):
        with pytest.raises(ValueError, match=why):
            run_compare.clone_with_change(run_dir, field, value, configs)
    assert not configs.exists() or not list(configs.iterdir())
    run_compare.clone_with_change(run_dir, "epochs", 3, configs, name="mine")
    with pytest.raises(FileExistsError):
        run_compare.clone_with_change(run_dir, "epochs", 4, configs, name="mine")
    assert run_config.load_file(configs / "mine.yaml")["epochs"] == 3


def test_an_owners_comment_is_kept_and_an_unknown_layout_falls_back_to_the_plain_dump(tmp_path):
    run_dir = make_run(tmp_path, "r")
    args = run_config.load_file(run_dir / run_config.RECORD)
    commented = run_config.dump(args).replace("hyperparameters:\n", "hyperparameters:\n  # a comment the owner added\n")
    (run_dir / run_config.RECORD).write_text(commented, encoding="utf-8")
    made = run_compare.clone_with_change(run_dir, "lora_alpha", 64, tmp_path / "configs")
    text = Path(made["path"]).read_text(encoding="utf-8")
    assert changed_lines(commented, text) == ["-   lora_alpha: 32\n", "+   lora_alpha: 64\n"]
    import yaml

    flow = {"format": run_config.FORMAT, "base_model": args["base_model"], "data": args["data"],
            "hyperparameters": {"learning_rate": 2e-4, "lora_alpha": 32}}
    (run_dir / run_config.RECORD).write_text(yaml.safe_dump(flow, default_flow_style=True), encoding="utf-8")
    made = run_compare.clone_with_change(run_dir, "lora_alpha", 64, tmp_path / "configs")
    assert run_config.load_file(Path(made["path"])) == {"base_model": args["base_model"], "data": args["data"],
                                                         "learning_rate": 2e-4, "lora_alpha": 64}


def test_the_precision_of_the_last_evaluation_is_a_field(tmp_path):
    """INF-9: a bf16 and an NF4 evaluation side by side show their precision, not only a lower loss."""
    first = make_run(tmp_path, "nf4")
    files.write_json(first / files.METRICS / "eval.json", {**EVALUATED, "eval_precision": "nf4",
                                                           "eval_bf16": "not run: a vision model"})
    second = make_run(tmp_path, "bf16")
    files.write_json(second / files.METRICS / "eval.json", {**EVALUATED, "eval_loss": 1.2, "eval_precision": "bf16",
                                                            "quantised_eval_loss": 1.234})
    result = run_compare.compare([first, second])
    by_run = {row["handle"]: row["fields"] for row in result["runs"]}
    assert by_run["nf4"]["eval.precision"] == "nf4" and by_run["bf16"]["eval.precision"] == "bf16"
    assert by_run["bf16"]["eval.quantised_eval_loss"] == 1.234 and "eval.bf16" not in by_run["nf4"]
    assert "eval.precision" in result["differing"] and "eval.precision" not in result["repeatable"]
