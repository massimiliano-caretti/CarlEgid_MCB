"""
FEAT-16: the quantised base of a QLoRA run (hyperparams "quantization": nf4_dq, nf4, fp4_dq, fp4, int8). Absent, every
plan and every BitsAndBytesConfig keyword is the one of before (NF4 with double quantisation, or a 16-bit base when it
fits); given, the plan trains that quantised base, sized with its own bytes per weight, and refuses what cannot run.
"""

from __future__ import annotations

import importlib
from dataclasses import asdict

import pytest

from engine.domains.science.mlresearch.training import hyperparams
from tests.support.script_folders import add_script_folders

add_script_folders("training")
trainer = importlib.import_module("train_lora")
worker = importlib.import_module("lora_worker")
vision = importlib.import_module("lora_vision")
memory = importlib.import_module("lora_memory")

DTYPE = object()                                 # the compute dtype, passed through untouched
PACKAGES = {"peft": "0.13.2", "bitsandbytes": "0.44"}


def model(params_b: float = 1.7, layers: int = 28, hidden: int = 2048, vocab: int = 151936):
    return trainer.ModelFacts(path="/m", params_b=params_b, n_layers=layers, hidden=hidden, vocab=vocab,
                              context_length=32768, model_type="qwen3", has_tools=True)


def gpu(free_mb: int, capability: float = 8.6):
    return trainer.HardwareFacts(vendor="nvidia", gpus=[trainer.GpuFacts("GPU", free_mb + 500, free_mb, capability)],
                                 ram_mb=32000)


ENV = trainer.EnvFacts("/env/bin/python", {"torch": "2.4", "transformers": "4.46", "peft": "0.13",
                                           "accelerate": "1.0", "bitsandbytes": "0.44"})
DATA = trainer.DatasetFacts(train=200, validation=20, p95_tokens=1500, max_tokens=4000)


# --------------------------------------------------------------------------- #
# The worker's BitsAndBytesConfig keywords
# --------------------------------------------------------------------------- #

def test_without_the_override_the_keywords_are_the_ones_of_before():
    before = {"load_in_4bit": True, "bnb_4bit_quant_type": "nf4", "bnb_4bit_use_double_quant": True,
              "bnb_4bit_compute_dtype": DTYPE}
    assert worker.quantization_options({}, DTYPE) == before
    assert worker.quantization_options({"quantization": "nf4_dq"}, DTYPE) == before
    assert worker.quantization_options({"quantization": None}, DTYPE) == before


@pytest.mark.parametrize("variant, quant_type, nested", [("nf4", "nf4", False), ("fp4_dq", "fp4", True),
                                                         ("fp4", "fp4", False)])
def test_each_4bit_variant_sets_its_type_and_double_quantisation(variant, quant_type, nested):
    assert worker.quantization_options({"quantization": variant}, DTYPE) == {
        "load_in_4bit": True, "bnb_4bit_quant_type": quant_type, "bnb_4bit_use_double_quant": nested,
        "bnb_4bit_compute_dtype": DTYPE}


def test_int8_loads_an_8bit_base():
    assert worker.quantization_options({"quantization": "int8"}, DTYPE) == {"load_in_8bit": True}


def test_a_vision_model_keeps_its_tower_and_projector_unquantized():
    before = {"load_in_4bit": True, "bnb_4bit_quant_type": "nf4", "bnb_4bit_use_double_quant": True,
              "bnb_4bit_compute_dtype": DTYPE, "llm_int8_skip_modules": list(vision.SKIPPED)}
    assert vision.vision_quantization(worker.quantization_options({}, DTYPE)) == before
    assert vision.vision_quantization(worker.quantization_options({"quantization": "int8"}, DTYPE)) == {
        "load_in_8bit": True, "llm_int8_skip_modules": list(vision.SKIPPED)}


# --------------------------------------------------------------------------- #
# The override's checks
# --------------------------------------------------------------------------- #

def test_the_override_is_one_of_the_variants():
    assert hyperparams.validate({"quantization": "fp4"}) == {"quantization": "fp4"}
    with pytest.raises(ValueError, match="quantization: one of nf4_dq, nf4, fp4_dq, fp4, int8"):
        hyperparams.validate({"quantization": "fp8"})
    assert hyperparams.schema_properties()["quantization"]["enum"] == list(hyperparams.QUANTIZATIONS)


@pytest.mark.parametrize("hyper, backend, packages, accelerator, expected", [
    ({"quantization": "fp4"}, "carlegid_triton", PACKAGES, "cuda", ""),
    ({"quantization": "int8"}, "carlegid", PACKAGES, "cuda", ""),
    ({"quantization": "nf4_dq"}, "unsloth", PACKAGES, "cuda", ""),
    ({"quantization": "nf4"}, "unsloth", PACKAGES, "cuda", "unsloth backend loads its own NF4 base"),
    ({"quantization": "nf4"}, "carlegid", {"peft": "0.13.2"}, "cuda", "needs bitsandbytes"),
    ({"quantization": "int8"}, "carlegid", PACKAGES, "mps", "int8 needs bitsandbytes' 8-bit layers"),
    ({"quantization": "nf4", "loftq": True}, "carlegid", PACKAGES, "cuda", ""),
    ({"quantization": "fp4", "loftq": True}, "carlegid", PACKAGES, "cuda", "NF4 weights only"),
    ({"quantization": "int8", "full_finetune": True}, "carlegid", PACKAGES, "cuda", "quantization: LoRA options"),
])
def test_compatibility_names_what_cannot_run(hyper, backend, packages, accelerator, expected):
    refusal = hyperparams.compatibility(hyper, "qlora", backend, packages, accelerator)
    assert (expected in refusal) if expected else refusal == ""


def test_the_run_record_names_the_base_it_trained_on():
    plan = {"learning_rate": 2e-4, "lora_alpha": 32, "grad_accum": 8, "optim": "", "backend": "carlegid"}
    assert "quantization" not in hyperparams.resolved(plan, {})                       # a 16-bit LoRA, as before
    assert hyperparams.resolved({**plan, "method": "qlora"}, {})["quantization"] == "nf4_dq"
    assert hyperparams.resolved({**plan, "method": "qlora"}, {"quantization": "fp4"})["quantization"] == "fp4"


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

def test_without_the_override_the_plan_is_the_one_of_before():
    for free in (8000, 3500):
        assert asdict(trainer.plan_training(gpu(free), ENV, model(), DATA, hyper={})) == \
            asdict(trainer.plan_training(gpu(free), ENV, model(), DATA))


@pytest.mark.parametrize("variant", hyperparams.QUANTIZATIONS)
def test_a_variant_asked_for_trains_that_quantised_base(variant):
    plain = trainer.plan_training(gpu(8000), ENV, model(), DATA)
    assert plain.ok and plain.method == "lora"                                       # 16-bit fits on 8 GB
    plan = trainer.plan_training(gpu(8000), ENV, model(), DATA, hyper={"quantization": variant})
    assert plan.ok and plan.method == "qlora"
    assert plan.seq_len * plan.batch_size >= plain.seq_len * plain.batch_size                # the room it frees
    assert any(f"QLoRA base asked for: {variant}" in note for note in plan.notes)


def test_the_memory_estimate_follows_the_bytes_of_each_base():
    sizes = {variant: memory.estimate_mb(model(), variant, 1024, 2, 16) for variant in hyperparams.QUANTIZATIONS}
    assert memory.estimate_mb(model(), "4bit", 1024, 2, 16) == sizes["nf4_dq"] == sizes["fp4_dq"]
    assert sizes["nf4_dq"] < sizes["nf4"] == sizes["fp4"] < sizes["int8"] < memory.estimate_mb(model(), "none", 1024, 2, 16)


def test_a_variant_that_does_not_fit_is_refused_with_its_name():
    plan = trainer.plan_training(gpu(2500), ENV, model(), DATA, hyper={"quantization": "int8"})
    assert not plan.ok and plan.reason.startswith("not enough VRAM: even QLoRA int8")


def test_a_quantised_base_is_refused_where_bitsandbytes_cannot_train_it():
    old = trainer.plan_training(gpu(8000, capability=5.2), ENV, model(), DATA, hyper={"quantization": "nf4"})
    assert not old.ok and "bitsandbytes has no quantised layers" in old.reason
    cpu = trainer.HardwareFacts(vendor="", gpus=[], ram_mb=32000)
    plan = trainer.plan_training(cpu, ENV, model(0.5, hidden=896), DATA, allow_cpu=True, hyper={"quantization": "nf4"})
    assert not plan.ok and "not on the CPU" in plan.reason


def test_loftq_is_usable_once_a_quantised_base_is_asked_for():
    lora = trainer.plan_training(gpu(8000), ENV, model(), DATA, hyper={"loftq": True})
    assert not lora.ok and "16-bit base" in lora.reason
    asked = trainer.plan_training(gpu(8000), ENV, model(), DATA, hyper={"loftq": True, "quantization": "nf4_dq"})
    assert asked.method == "qlora" and "16-bit base" not in asked.reason      # only "/m" has no safetensors left
    assert "safetensors" in asked.reason
