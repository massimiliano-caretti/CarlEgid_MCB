"""
UNS-4: the hyperparameter overrides and the YAML configuration of a run. Bounds and reasons, what the installed peft /
the backend / the method allow, the values a run trains with, a configuration read with the same checks, saved as a
NEW file (replaced only with consent), recorded in the run folder and reloadable.
"""

from __future__ import annotations

import pytest

from engine.domains.science.mlresearch.training import hyperparams, run_config


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #

def test_valid_overrides_are_normalised_and_absent_ones_left_out():
    clean = hyperparams.validate({"learning_rate": "1e-4", "lora_alpha": 32.0, "use_dora": True, "lora_dropout": None,
                                  "target_modules": "q_proj, v_proj,q_proj", "optimizer": "adafactor"})
    assert clean == {"learning_rate": 1e-4, "lora_alpha": 32, "use_dora": True, "target_modules": ["q_proj", "v_proj"],
                     "optimizer": "adafactor"}
    assert isinstance(clean["lora_alpha"], int)
    assert hyperparams.validate({"target_modules": ["all-linear"]}) == {"target_modules": "all-linear"}
    assert hyperparams.validate(None) == {} and hyperparams.validate({}) == {}


def test_every_refused_value_is_named_with_its_bounds():
    with pytest.raises(ValueError) as refused:
        hyperparams.validate({"learning_rate": 1.0, "lora_alpha": 2.5, "use_rslora": "yes", "lr_scheduler": "magic",
                              "target_modules": ["q proj"], "betas": 3, "warmup_ratio": True})
    text = str(refused.value)
    for part in ("learning_rate: between 1e-07 and 0.01", "lora_alpha: a whole number", "use_rslora: true or false",
                 "lr_scheduler: one of linear", "target_modules: 1 to 32 module names", "betas: unknown",
                 "warmup_ratio: a number"):
        assert part in text


def test_of_arguments_takes_only_the_overrides_of_a_call():
    args = {"base_model": "/m", "rank": 8, "gradient_accumulation": 4, "weight_decay": None}
    assert hyperparams.of_arguments(args) == {"gradient_accumulation": 4}


# --------------------------------------------------------------------------- #
# What this machine and this plan allow
# --------------------------------------------------------------------------- #

PACKAGES = {"peft": "0.13.2", "bitsandbytes": "0.44"}


@pytest.mark.parametrize("hyper, method, backend, packages, accelerator, expected", [
    ({"use_dora": True}, "lora", "carlegid", PACKAGES, "cuda", ""),
    ({"use_dora": True}, "lora", "carlegid", {"peft": "0.8.2"}, "cuda", "use_dora needs peft >= 0.9"),
    ({"use_rslora": True}, "lora", "peft", {"peft": "0.6.0"}, "cuda", "use_rslora needs peft >= 0.7"),
    ({"use_dora": True}, "lora", "unsloth", PACKAGES, "cuda", "not offered by the unsloth backend"),
    ({"target_modules": "all-linear"}, "lora", "unsloth", PACKAGES, "cuda", "takes a list of module names"),
    ({"loftq": True}, "lora", "carlegid", PACKAGES, "cuda", "this plan trains a 16-bit base"),
    ({"loftq": True}, "qlora", "carlegid", PACKAGES, "cuda", ""),
    ({"loftq": True, "use_dora": True}, "qlora", "carlegid", PACKAGES, "cuda", "LoftQ with DoRA"),
    ({"optimizer": "paged_adamw_8bit"}, "lora", "carlegid", {"peft": "0.13"}, "cuda", "needs bitsandbytes"),
    ({"optimizer": "paged_adamw_8bit"}, "lora", "carlegid", PACKAGES, "mps", "needs bitsandbytes"),
    ({"optimizer": "adamw_torch_fused"}, "lora", "carlegid", PACKAGES, "mps", ""),
])
def test_compatibility_says_why_an_override_cannot_run_here(hyper, method, backend, packages, accelerator, expected):
    refusal = hyperparams.compatibility(hyper, method, backend, packages, accelerator)
    assert (expected in refusal) if expected else refusal == ""


def test_loftq_needs_safetensors_weights():
    assert "safetensors" in hyperparams.compatibility({"loftq": True}, "qlora", "peft", PACKAGES, "cuda", False)


def test_resolved_values_are_the_plans_own_without_overrides():
    plan = {"learning_rate": 2e-4, "lora_alpha": 32, "grad_accum": 8, "optim": "", "backend": "carlegid"}
    values = hyperparams.resolved(plan, {})
    assert values == {"learning_rate": 2e-4, "lora_alpha": 32, "lora_dropout": 0.05, "target_modules": "all-linear",
                      "use_dora": False, "use_rslora": False, "loftq": False, "lr_scheduler": "cosine",
                      "optimizer": "default", "warmup_ratio": 0.05, "gradient_accumulation": 8, "weight_decay": 0.0,
                      "max_grad_norm": 1.0}
    unsloth = hyperparams.resolved({**plan, "backend": "unsloth"}, {})
    assert unsloth["lora_dropout"] == 0.0 and unsloth["target_modules"] == list(hyperparams.DEFAULT_TARGETS)
    assert hyperparams.validate(values) == {**values, "use_dora": False}          # a record reloads as it is


def test_the_catalogue_describes_every_field_with_its_default():
    rows = {row["name"]: row for row in hyperparams.describe()}
    assert set(rows) == set(hyperparams.FIELDS)
    assert rows["learning_rate"]["min"] == 1e-7 and rows["lr_scheduler"]["choices"][1] == "cosine"
    props = hyperparams.schema_properties()
    assert props["target_modules"]["type"] == "array" and props["use_dora"]["type"] == "boolean"
    assert props["lr_scheduler"]["description"] == "absent cosine" and props["optimizer"]["type"] == "string"
    assert "minimum" not in props["learning_rate"]                       # validate() names the bounds


# --------------------------------------------------------------------------- #
# YAML configuration
# --------------------------------------------------------------------------- #

def test_a_configuration_round_trips_through_yaml():
    args = {"base_model": "/models/qwen", "data": "/data/x", "rank": 8, "epochs": 1, "seed": 7,
            "learning_rate": 1e-4, "target_modules": ["q_proj", "v_proj"], "use_rslora": True}
    text = run_config.dump(args)
    assert text.startswith("# CarlEgid fine-tuning configuration") and "hyperparameters:" in text
    assert run_config.parse(text) == args


def test_a_configuration_is_checked_like_the_arguments():
    with pytest.raises(ValueError) as refused:
        run_config.parse("format: carlegid.finetune.v1\nrank: high\nbatch: 3\nhyperparameters:\n  lora_dropout: 0.9\n")
    text = str(refused.value)
    assert "rank: a whole number" in text and "batch: unknown" in text and "lora_dropout: between 0 and 0.5" in text
    for bad in ("- a list", "a: [unclosed", "format: other.v9\n"):
        with pytest.raises(ValueError):
            run_config.parse(bad)
    with pytest.raises(ValueError, match="larger than"):
        run_config.parse("name: x\n" + "#" * run_config.MAX_BYTES)


def test_save_writes_a_new_file_and_replaces_one_only_with_consent(tmp_path):
    path = run_config.save(tmp_path, "small-lr", {"rank": 8, "learning_rate": 5e-5})
    assert path == tmp_path / "small-lr.yaml" and run_config.load_file(path) == {"rank": 8, "learning_rate": 5e-5}
    with pytest.raises(FileExistsError):
        run_config.save(tmp_path, "small-lr", {"rank": 16})
    assert run_config.load_file(path)["rank"] == 8                               # untouched
    run_config.save(tmp_path, "small-lr.yaml", {"rank": 16}, overwrite=True)
    assert run_config.load_file(path) == {"rank": 16}
    for bad in ("../up", "", "a/b", "x" * 80):
        with pytest.raises(ValueError):
            run_config.save(tmp_path, bad, {"rank": 8})
    with pytest.raises(ValueError):
        run_config.save(tmp_path, "bad-values", {"lora_alpha": 0})
    assert [row["name"] for row in run_config.listing(tmp_path)] == ["small-lr"]
    assert run_config.listing(tmp_path / "missing") == []


def test_explicit_arguments_win_over_the_configuration_file(tmp_path):
    path = run_config.save(tmp_path, "base", {"rank": 8, "epochs": 3, "learning_rate": 5e-5})
    merged = run_config.merged({"config": str(path), "rank": 32, "epochs": None})
    assert merged == {"rank": 32, "epochs": 3, "learning_rate": 5e-5}
    assert run_config.merged({"rank": 4}) == {"rank": 4}
    with pytest.raises(ValueError, match="file not found"):
        run_config.merged({"config": str(tmp_path / "nope.yaml")})
