"""
INF-9: a QLoRA run's last evaluation made again in bf16 (scripts/training/lora_eval_bf16.py,
mlresearch.training_eval_bf16, auto by default): the setting reaches only a QLoRA plan on CUDA, the memory check, and
what metrics/eval.json says in every case. The bf16 pass itself needs a GPU and is not run here.
"""

from __future__ import annotations

import importlib
import json
from types import SimpleNamespace

from tests.support.script_folders import add_script_folders

add_script_folders("training")
backends = importlib.import_module("lora_backends")
trainer = importlib.import_module("train_lora")
bf16 = importlib.import_module("lora_eval_bf16")

ENV = trainer.EnvFacts("/env/bin/python", {"torch": "2.11.0", "transformers": "5.15.0", "peft": "0.21.2",
                                            "accelerate": "1.15.0", "bitsandbytes": "0.50.2"})
DATA = trainer.DatasetFacts(train=200, validation=20, p95_tokens=3000, max_tokens=9000)


def hardware(free_mb):
    return trainer.HardwareFacts(vendor="nvidia", gpus=[trainer.GpuFacts("GPU", free_mb + 500, free_mb, 8.6, True)],
                                 ram_mb=32000, backend="cuda")


def model(params_b=1.7):
    return trainer.ModelFacts(path="/m", params_b=params_b, n_layers=28, hidden=2048, vocab=151936,
                              context_length=32768)


def test_the_setting_is_auto_by_default_and_bad_values_fall_back():
    from engine.core.settings import MlResearchSettings
    assert backends.options_of(SimpleNamespace(mlresearch=MlResearchSettings())).eval_bf16 == "auto"
    assert backends.TrainingOptions().eval_bf16 == "auto"
    for value, expected in (("auto", "auto"), ("off", "off"), (False, "off"), ("yes", "auto"), (None, "auto")):
        options = backends.options_of(SimpleNamespace(mlresearch=SimpleNamespace(training_eval_bf16=value)))
        assert options.eval_bf16 == expected


def test_only_a_qlora_plan_on_cuda_carries_it():
    auto = backends.TrainingOptions(eval_bf16="auto")
    qlora = trainer.plan_training(hardware(6000), ENV, model(4.0), DATA, options=auto)
    assert qlora.ok and qlora.method == "qlora" and qlora.eval_bf16 == "auto"
    lora = trainer.plan_training(hardware(40000), ENV, model(0.5), DATA, options=auto)
    assert lora.ok and lora.method == "lora" and lora.eval_bf16 == "off"
    default = trainer.plan_training(hardware(6000), ENV, model(4.0), DATA)
    assert default.method == "qlora" and default.eval_bf16 == "auto"
    off = trainer.plan_training(hardware(6000), ENV, model(4.0), DATA, options=backends.TrainingOptions(eval_bf16="off"))
    assert off.method == "qlora" and off.eval_bf16 == "off"
    choice = backends.choose(auto, ENV, SimpleNamespace(accelerator="mps"), "qlora")
    assert choice.eval_bf16 == "off"                                  # only on a CUDA / ROCm GPU


def test_wanted_only_for_a_single_gpu_qlora_text_run():
    plan = {"eval_bf16": "auto", "method": "qlora", "device": "cuda", "dtype": "bf16"}
    assert bf16.wanted(plan, False, False, False)
    assert not bf16.wanted({**plan, "eval_bf16": "off"}, False, False, False)
    assert not bf16.wanted({**plan, "method": "lora"}, False, False, False)
    assert not bf16.wanted({**plan, "dtype": "fp16"}, False, False, False)          # a GPU without bf16
    assert not any(bf16.wanted(plan, *flags) for flags in ((True, False, False), (False, True, False),
                                                           (False, False, True)))
    assert bf16.precision({"method": "qlora"}) == "nf4" and bf16.precision({"method": "lora", "dtype": "bf16"}) == "bf16"
    for variant, expected in (("nf4_dq", "nf4"), ("nf4", "nf4"), ("fp4_dq", "fp4"), ("int8", "int8"), (None, "nf4")):
        assert bf16.precision({"method": "qlora"}, {"quantization": variant}) == expected


def test_the_memory_need_and_the_room(tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({"torch_dtype": "bfloat16"}))
    (tmp_path / "model.safetensors").write_bytes(b"\0" * (4 * bf16.MB))
    plan = {"batch_size": 2, "seq_len": 1024, "budget_mb": 5000}
    chunked = bf16.need_mb(tmp_path, plan, True, 151936)
    assert chunked == 4 + bf16.OVERHEAD_MB
    assert bf16.need_mb(tmp_path, plan, False, 151936) == chunked + int(2 * 1024 * 151936 * 6 / bf16.MB)
    assert bf16.room_mb(plan, 7000) == 5000 and bf16.room_mb(plan, 3000) == 3000 and bf16.room_mb({}, 3000) == 3000


def test_eval_json_says_which_precision():
    nf4 = {"eval_loss": 1.31, "eval_runtime": 4.0, "eval_precision": "nf4"}
    done = bf16.merged(nf4, {"eval_loss": 1.27, "eval_runtime": 5.0})
    assert done == {"eval_loss": 1.27, "eval_runtime": 5.0, "eval_precision": "bf16", "quantised_eval_loss": 1.31,
                    "quantised_precision": "nf4"}
    skipped = bf16.merged(nf4, None, "not run: bf16 needs about 4500 MB, 3000 MB usable")
    assert skipped["eval_precision"] == "nf4" and skipped["eval_loss"] == 1.31 and "4500 MB" in skipped["eval_bf16"]
    int8 = bf16.merged({"eval_loss": 1.2, "eval_precision": "int8"}, {"eval_loss": 1.1})
    assert int8["quantised_precision"] == "int8" and int8["eval_precision"] == "bf16"


def test_a_qlora_run_without_the_bf16_pass_says_why_and_names_the_gguf():
    plan = {"eval_bf16": "auto", "method": "qlora", "device": "cuda", "dtype": "bf16"}
    assert bf16.skipped(plan, False, False, False) == ""                         # the pass runs
    assert bf16.skipped({**plan, "method": "lora"}, False, False, False) == ""   # nothing quantised to explain
    cases = (({**plan, "eval_bf16": "off"}, (False, False, False), "is off"),
             (plan, (True, False, False), "one CUDA GPU"), ({**plan, "device": "cpu"}, (False, False, False), "one CUDA"),
             (plan, (False, False, True), "vision"), (plan, (False, True, False), "full fine-tuning"),
             ({**plan, "dtype": "fp16"}, (False, False, False), "fp16"))
    for each, flags, words in cases:
        note = bf16.skipped(each, *flags)
        assert words in note and note.endswith(bf16.REFERENCE)


def test_a_failed_bf16_pass_keeps_nf4_and_says_why():
    assert bf16.failed_note(RuntimeError("CUDA out of memory.\nTried to allocate")).startswith("failed: CUDA out of")
    assert bf16.failed_note(RuntimeError()) == f"failed: RuntimeError; {bf16.REFERENCE}"
    kept = bf16.merged({"eval_loss": 1.4}, None, bf16.failed_note(KeyError("x")))
    assert kept["eval_precision"] == "nf4" and kept["eval_loss"] == 1.4 and bf16.REFERENCE in kept["eval_bf16"]


def test_the_checkpoint_list_compares_the_final_adapter_in_the_checkpoints_precision(tmp_path):
    """eval.json in bf16: the final row's loss for 'best' is its NF4 one, as every checkpoint's is."""
    checkpoints = importlib.import_module("lora_checkpoints")
    run = tmp_path / "run"
    (run / "adapter").mkdir(parents=True)
    (run / "adapter" / "adapter_config.json").write_text("{}")
    (run / "adapter" / "adapter_model.safetensors").write_bytes(b"\0" * 16)
    (run / "metrics").mkdir()
    (run / "metrics" / "eval.json").write_text(json.dumps(
        bf16.merged({"eval_loss": 1.31}, {"eval_loss": 1.27})))
    rows = checkpoints.list_checkpoints(run)
    assert rows and rows[-1]["eval_loss"] == 1.31
