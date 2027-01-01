"""
A LlamaFactory training recipe read as CarlEgid's configuration (scripts/training/lora_recipe_yaml.py, its data by
lora_recipe_data.py): the keys onto the arguments, hyperparameters and plan; every key it does not use listed with the
reason; the stages and methods it does not train refused with CarlEgid's own way; the command line's flags win; the
dataset imported through dataset_info.json with the rows of the held-out sets (the frozen evaluation set, the coding
bench's tasks and repositories) excluded by content hash and counted; provenance, split, template and transforms in the
run manifest (plan.json). CPU only, tiny fixtures, no model, nothing trains.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("training")
trainer = importlib.import_module("train_lora")
recipes = importlib.import_module("lora_recipe_yaml")
recipe_data = importlib.import_module("lora_recipe_data")

TASK_PROMPT = "Fix the off by one error in the range helper so that the last element is included in the output."
REPO_FILE = "def inclusive_range(first, last):\n    return list(range(first, last + 1))\n"
FROZEN_MESSAGES = [{"role": "user", "content": "Rename the variable total to subtotal everywhere."},
                   {"role": "assistant", "content": "Done: subtotal is used in all three files."}]

RECIPE = """\
### model
model_name_or_path: base
trust_remote_code: true

### method
stage: sft
do_train: true
finetuning_type: lora
lora_rank: 8
lora_alpha: 16
lora_dropout: 0.1
lora_target: all

### dataset
dataset: demo
dataset_dir: data
template: qwen
cutoff_len: 1024
max_samples: 1000
overwrite_cache: true
preprocessing_num_workers: 16

### output
output_dir: saves/qwen-0.5b/lora/sft
logging_steps: 10
plot_loss: true
report_to: none

### train
per_device_train_batch_size: 2
gradient_accumulation_steps: 4
learning_rate: 1e-4
num_train_epochs: 2.5
lr_scheduler_type: cosine
warmup_ratio: 0.1
bf16: true
val_size: 0.2
seed: 7
my_own_key: 3
"""


def _settings(root: Path) -> SimpleNamespace:
    from engine.core.settings import MlResearchSettings

    return SimpleNamespace(mlresearch=MlResearchSettings(), paths=SimpleNamespace(data_dir=root),
                           agent=SimpleNamespace(python_executable=""))


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A recipe folder (recipe, base model, LlamaFactory data), CarlEgid's data folder with a frozen evaluation set,
    and a coding bench with one task and its repository."""
    from export_trajectories import example_digest
    from frozen_holdout import write_frozen_set

    folder = tmp_path / "recipes"
    base = folder / "base"
    base.mkdir(parents=True)
    (base / "config.json").write_text(json.dumps({"model_type": "qwen2", "num_hidden_layers": 24, "hidden_size": 896,
                                                  "vocab_size": 151936, "max_position_embeddings": 32768,
                                                  "torch_dtype": "bfloat16"}))
    (base / "tokenizer_config.json").write_text(json.dumps({"chat_template": "{% if tools %}x{% endif %}"}))
    with (base / "model.safetensors").open("wb") as handle:
        handle.truncate(1_000_000_000)                    # sparse: 0.5B parameters, no bytes on the disk
    rows = [{"instruction": f"Add {i} and 1", "input": "", "output": str(i + 1)} for i in range(12)]
    rows += [{"instruction": TASK_PROMPT, "input": "", "output": "Fixed."},
             {"instruction": "Write the helper", "input": "", "output": f"Here it is:\n```python\n{REPO_FILE}```\n"},
             {"instruction": FROZEN_MESSAGES[0]["content"], "input": "", "output": FROZEN_MESSAGES[1]["content"]}]
    data = folder / "data"
    data.mkdir()
    (data / "demo.json").write_text(json.dumps(rows))
    (data / "dataset_info.json").write_text(json.dumps({"demo": {"file_name": "demo.json"},
                                                        "pairs": {"file_name": "demo.json", "ranking": True}}))
    (folder / "recipe.yaml").write_text(RECIPE)
    home = tmp_path / "carlegid"
    write_frozen_set(home / "training" / "frozen_evaluation",
                     [{"messages": FROZEN_MESSAGES, "meta": {"conversation": "c1",
                                                             "sha256": example_digest(FROZEN_MESSAGES)}}], [])
    bench = tmp_path / "bench"
    task = bench / "tasks" / "01_inclusive_range"
    (task / "repo").mkdir(parents=True)
    (task / "task.yaml").write_text(json.dumps({"prompt": TASK_PROMPT}))
    (task / "repo" / "helper.py").write_text(REPO_FILE)
    (task / "repo" / "__init__.py").write_text("")
    monkeypatch.setattr(recipe_data, "BENCH_DIR", bench)
    settings = _settings(home)
    monkeypatch.setattr(trainer, "_settings", lambda: settings)
    return SimpleNamespace(folder=folder, recipe=folder / "recipe.yaml", home=home, bench=bench, settings=settings)


def _translate(text: str, folder: Path) -> dict:
    import yaml

    return recipes.translate(yaml.safe_load(text), folder)


# --------------------------------------------------------------------------- #
# The keys
# --------------------------------------------------------------------------- #

def test_the_documented_keys_map_onto_the_arguments_hyperparameters_and_plan(world):
    mapped = recipes.translate(recipes.read(world.recipe)[0], world.folder)
    assert mapped["args"] == {"base_model": str((world.folder / "base").resolve()), "rank": 8, "max_seq": 1024,
                              "log_to": "none", "epochs": 3, "seed": 7}
    assert mapped["hyper"] == {"lora_alpha": 16, "lora_dropout": 0.1, "target_modules": "all-linear",
                               "gradient_accumulation": 4, "learning_rate": 1e-4, "lr_scheduler": "cosine",
                               "warmup_ratio": 0.1}
    assert mapped["data"] == {"datasets": ["demo"], "dataset_dir": str((world.folder / "data").resolve()),
                              "val_size": 0.2, "seed": 7, "max_samples": 1000, "cutoff_len": 1024, "template": "qwen"}
    assert mapped["plan"] == {"batch_size": 2, "dtype": "bf16"} and mapped["output_dir"] == "saves/qwen-0.5b/lora/sft"
    assert any("2.5" in note and "3 whole epochs" in note for note in mapped["notes"])


def test_every_key_not_used_is_listed_with_the_reason(world):
    unused = recipes.translate(recipes.read(world.recipe)[0], world.folder)["unused"]
    assert set(unused) == {"trust_remote_code", "do_train", "overwrite_cache", "preprocessing_num_workers",
                           "logging_steps", "plot_loss", "my_own_key"}
    assert "--trust-remote-code" in unused["trust_remote_code"] and unused["my_own_key"]


def test_qlora_full_and_the_report_targets(tmp_path):
    def quant(extra: str) -> str:
        return _translate(f"quantization_bit: 4\n{extra}", tmp_path)["hyper"]["quantization"]

    assert quant("") == "nf4_dq" and quant("quantization_type: fp4\ndouble_quantization: false") == "fp4"
    assert _translate("quantization_bit: 8", tmp_path)["hyper"]["quantization"] == "int8"
    assert _translate("finetuning_type: full", tmp_path)["hyper"] == {"full_finetune": True}
    assert _translate("lora_target: q_proj,v_proj", tmp_path)["hyper"]["target_modules"] == ["q_proj", "v_proj"]
    both = _translate("report_to: [tensorboard, wandb, mlflow]", tmp_path)
    assert both["args"]["log_to"] == "both" and "mlflow" in both["unused"]["report_to"]
    assert _translate("max_steps: 50", tmp_path)["plan"] == {"max_steps": 50}


@pytest.mark.parametrize("text, words", [
    ("stage: dpo", "objective dpo"), ("stage: kto", "objective kto"), ("stage: ppo", "grpo"),
    ("stage: pt", "objective cpt"), ("stage: rm", "reward-model"), ("finetuning_type: freeze", "layers"),
    ("finetuning_type: oft", "lora"), ("quantization_bit: 3", "4 .NF4"), ("quantization_bit: 4\n"
     "quantization_method: hqq", "bitsandbytes only"), ("dataset_dir: ONLINE", "nothing is downloaded"),
    ("val_size: 100", "val_size"), ("bf16: true\nfp16: true", "one precision"), ("learning_rate: 5", "learning_rate"),
    ("lr_scheduler_type: warmup_stable_decay", "lr_scheduler"),
])
def test_what_carlegid_does_not_train_this_way_is_refused_by_name(tmp_path, text, words):
    with pytest.raises(ValueError, match=words):
        _translate(text, tmp_path)


def test_a_file_that_is_not_a_recipe_is_refused(tmp_path):
    for body, words in (("- a\n- b\n", "mapping"), ("a: [", "not a YAML"), ("x" * (recipes.MAX_BYTES + 1), "bytes")):
        (tmp_path / "r.yaml").write_text(body)
        with pytest.raises(ValueError, match=words):
            recipes.read(tmp_path / "r.yaml")
    with pytest.raises(ValueError, match="cannot read"):
        recipes.read(tmp_path / "missing.yaml")


def test_the_flags_given_are_found_and_the_run_folder_stays_under_the_runs(tmp_path):
    given = recipes.explicit_flags(trainer.build_parser(), ["--recipe", "r.yaml", "--rank=4", "--train"])
    assert given == {"recipe", "rank", "train"}
    settings = _settings(tmp_path)
    runs = tmp_path / "training" / "lora"
    assert recipes.run_folder(settings, "saves/llama3-8b/lora/sft") == runs / "saves_llama3-8b_lora_sft"
    assert recipes.run_folder(settings, "../../../etc") == runs / "etc"
    (runs / "etc").mkdir(parents=True)
    assert recipes.run_folder(settings, "/etc").parent == runs and recipes.run_folder(settings, "/etc").name != "etc"


# --------------------------------------------------------------------------- #
# The held-out sets and the data folder
# --------------------------------------------------------------------------- #

def test_held_out_rows_match_by_content_hash(world):
    held = recipe_data.HeldOut.load(world.home / "training" / "frozen_evaluation", world.bench)
    assert held.reason(FROZEN_MESSAGES) == "frozen_evaluation"
    assert held.reason([{"role": "user", "content": TASK_PROMPT.upper()}]) == "bench_task"
    spaced = REPO_FILE.replace("    ", "\t  ")              # the same file, other whitespace: the same hash
    assert held.reason([{"role": "user", "content": "x"}, {"role": "assistant", "content": f"```py\n{spaced}```"}]) \
        == "bench_repository"
    assert held.reason([{"role": "user", "content": "Add 1 and 1"}, {"role": "assistant", "content": ""}]) == ""
    assert held.summary["bench"]["repository_files"] == 1   # the empty __init__.py matches nothing
    assert recipe_data.HeldOut.load(None, None).reason(FROZEN_MESSAGES) == ""


def test_the_data_folder_excludes_and_counts_the_held_out_rows(world):
    mapped = recipes.translate(recipes.read(world.recipe)[0], world.folder)
    folder, facts = recipe_data.prepare(mapped["data"], world.settings, "recipe")
    assert folder.parent == (world.home / "training" / "datasets").resolve() and folder.name.startswith("recipe-recipe-")
    assert facts["held_out"]["excluded"] == 3
    assert facts["held_out"]["by_reason"] == {"bench_task": 1, "bench_repository": 1, "frozen_evaluation": 1}
    lines = [json.loads(line) for name in ("train.jsonl", "validation.jsonl")
             for line in (folder / name).read_text().splitlines()]
    assert len(lines) == 12 == facts["split"]["train"] + facts["split"]["validation"]
    assert not any(TASK_PROMPT in json.dumps(row) for row in lines)
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["dataset_version"] == facts["dataset_version"] and "sample.md" in manifest["files"]
    import trajectory_dataset

    assert trajectory_dataset.dataset_version(folder) == facts["dataset_version"]
    again, _ = recipe_data.prepare(mapped["data"], world.settings, "recipe")
    assert again == folder                                    # the same rows: the same folder, kept


def test_a_name_the_dataset_info_cannot_import_is_refused(world):
    mapped = recipes.translate(recipes.read(world.recipe)[0], world.folder)
    with pytest.raises(ValueError, match="ranking"):
        recipe_data.prepare({**mapped["data"], "datasets": ["pairs"]}, world.settings, "recipe")


# --------------------------------------------------------------------------- #
# train_lora.py --recipe
# --------------------------------------------------------------------------- #

def _gpu():
    return trainer.HardwareFacts(vendor="nvidia", gpus=[trainer.GpuFacts("GPU", 24500, 24000, 8.6)], ram_mb=32000)


ENV = trainer.EnvFacts("/env/bin/python", {"torch": "2.4", "transformers": "4.46", "peft": "0.13",
                                           "accelerate": "1.0", "bitsandbytes": "0.44"})


def test_the_command_line_plans_and_trains_from_the_recipe(world, monkeypatch, capsys):
    from engine.domains.science.mlresearch.training import run_record

    argv = ["--recipe", str(world.recipe), "--rank", "4", "--hyper", '{"learning_rate": 0.0003}']
    assert trainer.main(argv, hardware=_gpu(), env=ENV) == 0
    out = capsys.readouterr().out
    assert "3 held-out rows excluded" in out and "rank 4" in out
    assert "recipe: not used: " in out and "my_own_key" in out
    assert "the command line wins over the recipe for hyper.learning_rate, rank" in out
    assert trainer.main([*argv, "--sample-read"], hardware=_gpu(), env=ENV) == 0
    started = {}
    monkeypatch.setattr(trainer, "supervise_run", lambda run_dir, job: started.update(run=run_dir, job=job) or 0)
    monkeypatch.setattr(run_record, "write_reproducibility", lambda *a, **k: {})
    assert trainer.main([*argv, "--train"], hardware=_gpu(), env=ENV) == 0
    job = started["job"]
    assert started["run"] == world.home / "training" / "lora" / "saves_qwen-0.5b_lora_sft"
    assert job["plan"]["lora_rank"] == 4 and job["plan"]["batch_size"] == 2 and job["plan"]["grad_accum"] == 4
    assert job["plan"]["epochs"] == 3 and job["hyper"]["learning_rate"] == 0.0003 and job["hyper"]["lora_dropout"] == 0.1
    recipe = job["recipe"]
    assert recipe["recipe"]["sha256"] == recipes.read(world.recipe)[1]
    source = recipe["provenance"]["datasets"][0]
    assert source["name"] == "demo" and source["dataset_info"]["entry"] == {"file_name": "demo.json"}
    assert source["files"][0]["sha256"] and source["files"][0]["path"].endswith("demo.json")
    assert recipe["split"]["val_size"] == 0.2 and recipe["split"]["seed"] == 7
    assert recipe["split"]["train"] + recipe["split"]["validation"] == 12
    assert recipe["template"]["recipe"] == "qwen" and "base model's own chat template" in recipe["template"]["applied"]
    steps = {step["step"]: step for step in recipe["transforms"]}
    assert steps["import"]["formatting"] == "alpaca" and steps["held_out_exclusion"]["excluded"] == 3
    assert steps["truncation"]["cutoff_len"] == 1024 and steps["truncation"]["seq_len"] == job["plan"]["seq_len"]
    assert recipe["held_out"]["by_reason"]["frozen_evaluation"] == 1 and "my_own_key" in recipe["not_used"]
    assert recipe["command_line_wins"] == ["hyper.learning_rate", "rank"] and recipe["applied"]["rank"] == 4
    assert json.loads((started["run"] / "plan.json").read_text())["recipe"] == recipe


def test_a_refused_recipe_stops_before_anything(world, capsys):
    (world.folder / "dpo.yaml").write_text("stage: dpo\nmodel_name_or_path: base\n")
    assert trainer.main(["--recipe", str(world.folder / "dpo.yaml")], hardware=_gpu(), env=ENV) == 2
    assert "objective dpo" in capsys.readouterr().err
    assert not (world.home / "training" / "datasets").exists()


def test_without_a_recipe_the_plan_is_the_one_of_before(world):
    args = trainer.build_parser().parse_args(["--base-model", "x"])
    plan = trainer.Plan(ok=True, notes=["n"])
    assert recipes.adjust(plan, args, trainer.DatasetFacts()) is plan and plan.notes == ["n"]
    assert recipes.job_fields(args, plan) == {}


def test_the_seed_and_the_cut_given_on_the_command_line_reach_the_data(world):
    argv = ["--recipe", str(world.recipe), "--seed", "3", "--max-seq", "256"]
    args = trainer.build_parser().parse_args(argv)
    assert recipes.apply(args, trainer.build_parser(), argv, world.settings) == 0
    facts = args.recipe_facts
    assert args.seed == 3 and args.max_seq == 256 and args.rank == 8 and facts["split"]["seed"] == 3
    assert {step["step"]: step for step in facts["transforms"]}["truncation"]["cutoff_len"] == 256
    assert facts["command_line_wins"] == ["max_seq", "seed"]
