"""
UNS-4: the owner's hyperparameter overrides through the plan (train_lora.plan_training + lora_fit.py), the worker's
keywords (lora_worker.py) and the tools (finetune_read plan / finetune_run start). Without an override everything is
exactly as before: the same plan, the same command, the same LoraConfig and TrainingArguments keywords.
"""

from __future__ import annotations

import importlib
import json
import shlex
from dataclasses import asdict

import pytest

from tests.support.script_folders import add_script_folders
from tests.unit.domains.science.mlresearch.test_ml_train_lora import folders, lora, run, shells, start_args  # noqa: F401
from tests.unit.domains.science.mlresearch.test_mlresearch_agent import _context

add_script_folders("training")
trainer = importlib.import_module("train_lora")
worker = importlib.import_module("lora_worker")
lora_fit = importlib.import_module("lora_fit")


def model(params_b: float, layers: int = 28, hidden: int = 3584, vocab: int = 152064):
    return trainer.ModelFacts(path="/m", params_b=params_b, n_layers=layers, hidden=hidden, vocab=vocab,
                              context_length=32768, model_type="qwen2", has_tools=True)


def gpu(free_mb: int, capability: float = 8.6):
    return trainer.HardwareFacts(vendor="nvidia", gpus=[trainer.GpuFacts("GPU", free_mb + 500, free_mb, capability)],
                                 ram_mb=32000)


ENV = trainer.EnvFacts("/env/bin/python", {"torch": "2.4", "transformers": "4.46", "peft": "0.13",
                                           "accelerate": "1.0", "bitsandbytes": "0.44"})
DATA = trainer.DatasetFacts(train=200, validation=20, p95_tokens=3000, max_tokens=9000)


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("free, size", [(24000, (1.5, 28, 1536)), (8000, (7, 28, 3584)), (6000, (14, 48, 5120))])
def test_without_overrides_the_plan_is_the_one_of_before(free, size):
    plans = [asdict(trainer.plan_training(gpu(free), ENV, model(*size), DATA, rank=16, hyper=hyper))
             for hyper in (None, {})]
    assert plans[0] == plans[1] == asdict(trainer.plan_training(gpu(free), ENV, model(*size), DATA, rank=16))


def test_overrides_go_into_the_plan():
    hyper = {"learning_rate": 5e-5, "lora_alpha": 8, "gradient_accumulation": 3, "optimizer": "adafactor"}
    plan = trainer.plan_training(gpu(24000), ENV, model(1.5, hidden=1536), DATA, hyper=hyper)
    assert plan.ok and (plan.learning_rate, plan.lora_alpha, plan.grad_accum, plan.optim) == (5e-5, 8, 3, "adafactor")
    assert trainer.plan_training(gpu(24000), ENV, model(1.5, hidden=1536), DATA,
                                 hyper={"optimizer": "default"}).optim == ""


def test_the_memory_estimate_follows_the_modules_and_dora():
    args = (gpu(24000), ENV, model(1.5, hidden=1536), DATA)
    base = trainer.plan_training(*args)
    fewer = trainer.plan_training(*args, hyper={"target_modules": ["q_proj", "v_proj"]})
    dora = trainer.plan_training(*args, hyper={"use_dora": True})
    assert fewer.estimated_mb < base.estimated_mb and fewer.estimated_disk_mb < base.estimated_disk_mb
    assert dora.estimated_mb > base.estimated_mb and dora.seq_len == base.seq_len
    head = trainer.plan_training(*args, hyper={"target_modules": ["q_proj", "lm_head"]})
    assert head.estimated_disk_mb > fewer.estimated_disk_mb


def test_a_choice_that_does_not_fit_says_why_and_suggests_one_that_does():
    plan = trainer.plan_training(gpu(6500), ENV, model(7), DATA, rank=512, hyper={"use_dora": True})
    assert not plan.ok and plan.reason.startswith("not enough VRAM")
    fits = [note for note in plan.notes if note.startswith("fit: ")]
    assert fits and " fits (" in fits[0] and "about" in fits[0]
    cut = trainer.plan_training(gpu(9000), ENV, model(7), DATA, rank=128, hyper={"lora_dropout": 0.1})
    assert cut.ok and cut.seq_len < 3000
    assert any("keeps" in note and f"(now {cut.seq_len})" in note for note in cut.notes)
    nothing = trainer.plan_training(gpu(2000), ENV, model(70, 80, 8192), DATA, hyper={"lora_dropout": 0.1})
    assert any("use a smaller base model" in note for note in nothing.notes)


def test_a_small_accumulation_is_flagged_with_the_one_that_keeps_the_batch():
    plan = trainer.plan_training(gpu(8000), ENV, model(7), DATA, hyper={"gradient_accumulation": 2})
    assert plan.ok and plan.grad_accum == 2
    note = next(note for note in plan.notes if "accumulation =" in note)
    assert f"gradient_accumulation {-(-trainer.EFFECTIVE_BATCH // plan.batch_size)} keeps it" in note


def test_an_override_this_machine_cannot_run_refuses_the_plan_with_the_reason():
    plan = trainer.plan_training(gpu(24000), ENV, model(1.5, hidden=1536), DATA, hyper={"loftq": True})
    assert plan.method == "lora" and not plan.ok and "16-bit base" in plan.reason
    old = trainer.EnvFacts("/env/bin/python", {**ENV.packages, "peft": "0.8.0"})
    plan = trainer.plan_training(gpu(24000), old, model(1.5, hidden=1536), DATA, hyper={"use_dora": True})
    assert not plan.ok and "peft >= 0.9" in plan.reason


def test_the_command_line_validates_and_records_the_configuration(tmp_path):
    with pytest.raises(ValueError, match="lora_dropout"):
        lora_fit.parse_hyper('{"lora_dropout": 2}')
    with pytest.raises(ValueError, match="not a JSON object"):
        lora_fit.parse_hyper("{nope")
    from engine.domains.science.mlresearch.training import run_config

    plan = asdict(trainer.plan_training(gpu(24000), ENV, model(1.5, hidden=1536), DATA, rank=8))
    path = lora_fit.record_config(tmp_path, {"plan": plan, "base_model": "/m", "data_dir": "/d",
                                             "hyper": {"use_rslora": True}}, 1024)
    loaded = run_config.load_file(path)
    assert loaded["rank"] == 8 and loaded["max_seq"] == 1024 and loaded["use_rslora"] is True
    assert loaded["gradient_accumulation"] == plan["grad_accum"] and loaded["lr_scheduler"] == "cosine"


# --------------------------------------------------------------------------- #
# The worker's keywords
# --------------------------------------------------------------------------- #

PLAN = {"lora_rank": 16, "lora_alpha": 32}


def test_the_worker_keywords_are_the_ones_of_before_without_overrides():
    assert worker.lora_options(PLAN, {}) == {"r": 16, "lora_alpha": 32, "lora_dropout": 0.05,
                                             "target_modules": "all-linear", "task_type": "CAUSAL_LM"}
    assert worker.unsloth_options(PLAN, {}, 3) == {
        "r": 16, "lora_alpha": 32, "lora_dropout": 0,
        "target_modules": ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        "use_gradient_checkpointing": "unsloth", "random_state": 3}
    assert worker.argument_options({}, {"warmup_ratio"}, False, None) == {"warmup_ratio": 0.05}


def test_the_worker_applies_the_overrides():
    hyper = {"lora_dropout": 0.1, "target_modules": ["q_proj"], "use_dora": True, "use_rslora": True,
             "warmup_ratio": 0.1, "weight_decay": 0.01, "max_grad_norm": 0.5}
    assert worker.lora_options(PLAN, hyper) == {"r": 16, "lora_alpha": 32, "lora_dropout": 0.1,
                                                "target_modules": ["q_proj"], "task_type": "CAUSAL_LM",
                                                "use_dora": True, "use_rslora": True}
    assert worker.unsloth_options(PLAN, hyper, 0)["use_rslora"] is True
    assert worker.argument_options({}, {"warmup_ratio"}, False, hyper) == {
        "warmup_ratio": 0.1, "weight_decay": 0.01, "max_grad_norm": 0.5}
    assert worker.argument_options({}, set(), False, hyper)["warmup_steps"] == 0.1


# --------------------------------------------------------------------------- #
# The tools
# --------------------------------------------------------------------------- #

def test_the_plan_tool_takes_overrides_and_a_saved_configuration(services, lora, folders, tmp_path):
    from engine.domains.science.mlresearch.training import run_config

    context, _ = _context(services, project_root=tmp_path)
    base, data = folders
    plain = run({"operation": "plan", "args": {"base_model": str(base), "data": str(data)}}, context)
    assert plain.ok and "hyper" not in plain.structured
    saved = run_config.save(tmp_path, "mine", {"learning_rate": 1e-5, "lora_alpha": 4})
    planned = run({"operation": "plan", "args": {"base_model": str(base), "data": str(data), "config": str(saved),
                                                 "lora_alpha": 64}}, context)
    assert planned.ok and planned.structured["hyper"] == {"learning_rate": 1e-5, "lora_alpha": 64}
    assert planned.structured["plan"]["learning_rate"] == 1e-5 and planned.structured["plan"]["lora_alpha"] == 64
    refused = run({"operation": "plan", "args": {"base_model": str(base), "data": str(data), "learning_rate": 3}},
                  context)
    assert not refused.ok and "learning_rate: between" in refused.output


def test_start_passes_the_overrides_only_when_given(services, lora, folders, shells, tmp_path):
    started, _ = shells
    context, _ = _context(services, project_root=tmp_path)
    assert run(start_args(*folders), context).ok
    assert "--hyper" not in started[0]["command"]
    assert run(start_args(*folders, name="toy2", warmup_ratio=0.1, use_rslora=True), context).ok
    words = shlex.split(started[1]["command"])
    assert json.loads(words[words.index("--hyper") + 1]) == {"use_rslora": True, "warmup_ratio": 0.1}
