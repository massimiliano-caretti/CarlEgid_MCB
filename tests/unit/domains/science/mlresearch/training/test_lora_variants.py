"""
FEAT-16: the compute precision (hyper "compute_dtype": bf16 | fp16; FP8 refused with the reason) and the adapter
initialisations from the base weights (hyper "lora_init": pissa | olora, scripts/training/lora_variants.py). Absent,
every plan and every LoraConfig keyword is the one of before. Given, the planner checks them against the hardware,
the backend, the method and peft, sizes the initialisation, and the trained adapter is converted for the original base
(a plain LoRA of twice the rank): checked here on the bytes, and with a training Python (skipped otherwise) on a tiny
random Llama on the CPU through peft itself, a resume and a checkpoint export included.
"""

from __future__ import annotations

import importlib
import json
import math
import os
import subprocess
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from engine.domains.science.mlresearch.training import hyperparams
from tests.support.script_folders import add_script_folders
from tests.unit.domains.science.mlresearch.training.test_lora_dpo import _training_python

add_script_folders("training")
trainer = importlib.import_module("train_lora")
worker = importlib.import_module("lora_worker")
variants = importlib.import_module("lora_variants")
checkpoints = importlib.import_module("lora_checkpoints")

ROOT = Path(__file__).resolve().parents[6]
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
# The overrides
# --------------------------------------------------------------------------- #

def test_the_new_overrides_are_validated_and_fp8_is_answered_plainly():
    assert hyperparams.validate({"compute_dtype": "fp16", "lora_init": "olora"}) == {"compute_dtype": "fp16",
                                                                                     "lora_init": "olora"}
    for asked in ("fp8", "FP8_e4m3", "float8"):
        with pytest.raises(ValueError, match="FP8 training is not offered: it needs FP8 tensor cores") as refused:
            hyperparams.validate({"compute_dtype": asked})
        assert "8.9" in str(refused.value) and "choose bf16 or fp16" in str(refused.value)
    with pytest.raises(ValueError, match="compute_dtype: one of bf16, fp16"):
        hyperparams.validate({"compute_dtype": "fp32"})
    with pytest.raises(ValueError, match="lora_init: one of pissa, olora"):
        hyperparams.validate({"lora_init": "eva"})
    props = hyperparams.schema_properties()
    assert props["compute_dtype"]["enum"] == ["bf16", "fp16"] and props["lora_init"]["enum"] == ["pissa", "olora"]
    assert {row["name"] for row in hyperparams.describe()} >= {"compute_dtype", "lora_init"}


@pytest.mark.parametrize("hyper, method, backend, packages, accelerator, expected", [
    ({"lora_init": "olora"}, "qlora", "carlegid_triton", PACKAGES, "cuda", ""),
    ({"lora_init": "pissa"}, "lora", "carlegid", PACKAGES, "cuda", ""),
    ({"lora_init": "pissa"}, "qlora", "carlegid", PACKAGES, "cuda", "splits the 16-bit weights"),
    ({"lora_init": "olora"}, "lora", "unsloth", PACKAGES, "cuda", "not offered by the unsloth backend"),
    ({"lora_init": "olora", "loftq": True}, "qlora", "carlegid", PACKAGES, "cuda", "two initialisations"),
    ({"lora_init": "pissa", "use_dora": True}, "lora", "carlegid", PACKAGES, "cuda", "with DoRA"),
    ({"lora_init": "pissa", "full_finetune": True}, "lora", "carlegid", PACKAGES, "cuda", "lora_init: LoRA options"),
    ({"lora_init": "olora"}, "lora", "carlegid", {"peft": "0.10.0"}, "cuda", "needs peft >= 0.11"),
    ({"compute_dtype": "fp16"}, "lora", "carlegid", PACKAGES, "cuda", ""),
    ({"compute_dtype": "bf16"}, "lora", "carlegid", PACKAGES, "cpu", "a CPU run trains in fp32"),
])
def test_compatibility_names_what_cannot_run(hyper, method, backend, packages, accelerator, expected):
    refusal = hyperparams.compatibility(hyper, method, backend, packages, accelerator)
    assert (expected in refusal) if expected else refusal == ""


def test_the_run_record_names_them_only_when_given():
    plan = {"learning_rate": 2e-4, "lora_alpha": 32, "grad_accum": 8, "optim": "", "backend": "carlegid",
            "dtype": "fp16"}
    assert not {"compute_dtype", "lora_init"} & set(hyperparams.resolved(plan, {}))
    record = hyperparams.resolved(plan, {"compute_dtype": "fp16", "lora_init": "pissa"})
    assert record["compute_dtype"] == "fp16" and record["lora_init"] == "pissa"


def test_the_lora_config_keywords_change_only_when_asked():
    plan = {"lora_rank": 16, "lora_alpha": 32}
    before = {"r": 16, "lora_alpha": 32, "lora_dropout": 0.05, "target_modules": "all-linear", "task_type": "CAUSAL_LM"}
    assert worker.lora_options(plan, {}) == before
    assert worker.lora_options(plan, {"lora_init": "olora"}) == {**before, "init_lora_weights": "olora"}


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

def test_without_the_overrides_the_plan_is_the_one_of_before():
    for free in (8000, 3500):
        assert asdict(trainer.plan_training(gpu(free), ENV, model(), DATA, hyper={})) == \
            asdict(trainer.plan_training(gpu(free), ENV, model(), DATA))


def test_the_compute_dtype_asked_for_is_the_plans_or_refused_without_bf16():
    plain = trainer.plan_training(gpu(8000), ENV, model(), DATA)
    assert plain.ok and plain.dtype == "bf16"
    fp16 = trainer.plan_training(gpu(8000), ENV, model(), DATA, hyper={"compute_dtype": "fp16"})
    assert fp16.ok and fp16.dtype == "fp16" and fp16.estimated_mb == plain.estimated_mb   # same bytes a value
    assert any("Compute precision asked for: fp16" in note for note in fp16.notes)
    same = trainer.plan_training(gpu(8000), ENV, model(), DATA, hyper={"compute_dtype": "bf16"})
    assert same.ok and same.dtype == "bf16" and not any("Compute precision" in note for note in same.notes)
    turing = trainer.plan_training(gpu(8000, capability=7.5), ENV, model(), DATA, hyper={"compute_dtype": "bf16"})
    assert not turing.ok and "this GPU has no bf16" in turing.reason
    cpu = trainer.HardwareFacts(vendor="", gpus=[], ram_mb=32000)
    small = trainer.plan_training(cpu, ENV, model(0.5, hidden=896), DATA, allow_cpu=True, hyper={"compute_dtype": "fp16"})
    assert not small.ok and "a CPU run trains in fp32" in small.reason


def test_pissa_trains_a_16_bit_base_and_olora_a_quantised_one_too():
    pissa = trainer.plan_training(gpu(8000), ENV, model(), DATA, hyper={"lora_init": "pissa"})
    assert pissa.ok and pissa.method == "lora"
    assert pissa.estimated_mb >= variants.init_peak_mb(model(), pissa, {"lora_init": "pissa"})
    assert any("Adapter initialisation pissa" in note and "rank 32" in note for note in pissa.notes)
    tight = trainer.plan_training(gpu(3500), ENV, model(), DATA, hyper={"lora_init": "pissa"})
    assert not tight.ok and "splits the 16-bit weights" in tight.reason         # only a quantised base fits
    olora = trainer.plan_training(gpu(3500), ENV, model(), DATA, hyper={"lora_init": "olora"})
    assert olora.ok and olora.method == "qlora"
    asked = trainer.plan_training(gpu(8000), ENV, model(), DATA, hyper={"lora_init": "pissa", "quantization": "nf4"})
    assert not asked.ok and "splits the 16-bit weights" in asked.reason


def test_an_initialisation_that_does_not_fit_or_cannot_run_is_refused():
    plan = SimpleNamespace(device="cuda", dtype="bf16", method="lora", lora_rank=16, budget_mb=2000, estimated_mb=1500,
                           notes=[])
    assert "initialising the adapter needs about" in variants.adjust(plan, {"lora_init": "pissa"}, model())
    mps = SimpleNamespace(**{**vars(plan), "device": "mps", "budget_mb": 60000})
    assert "Apple MPS" in variants.adjust(mps, {"lora_init": "olora"}, model())
    assert variants.adjust(SimpleNamespace(**vars(plan)), {}, model()) == ""


def test_the_initialisation_peak_follows_the_base_bytes():
    plan = SimpleNamespace(method="lora", lora_rank=16)
    sixteen = variants.init_peak_mb(model(), plan, {"lora_init": "pissa"})
    four = variants.init_peak_mb(model(), SimpleNamespace(method="qlora", lora_rank=16), {"lora_init": "olora"})
    eight = variants.init_peak_mb(model(), plan, {"lora_init": "olora", "quantization": "int8"})
    assert four < eight < sixteen


# --------------------------------------------------------------------------- #
# The conversion, on the bytes
# --------------------------------------------------------------------------- #

KEY = "base_model.model.model.layers.0.self_attn.q_proj.lora_{}.weight"


def _adapter(folder: Path, a: np.ndarray, b: np.ndarray, config: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    variants.write_safetensors(folder / variants.WEIGHTS, {KEY.format("A"): ("F32", a.view("<u4")),
                                                           KEY.format("B"): ("F32", b.view("<u4"))}, {"format": "pt"})
    (folder / variants.CONFIG).write_text(json.dumps(config))


def _floats(folder: Path) -> tuple[np.ndarray, np.ndarray, dict]:
    meta, tensors = variants.read_safetensors(folder / variants.WEIGHTS)
    a, b = (tensors[KEY.format(x)][1].view("<f4") for x in ("A", "B"))
    return a, b, meta


@pytest.mark.parametrize("rslora", [False, True])
def test_the_converted_adapter_adds_exactly_the_trained_change(tmp_path, rslora):
    rng = np.random.default_rng(0)
    a0, b0 = rng.standard_normal((4, 12), dtype=np.float32), rng.standard_normal((10, 4), dtype=np.float32)
    a, b = a0 + 0.1 * rng.standard_normal(a0.shape, dtype=np.float32), b0 + 0.1 * rng.standard_normal(b0.shape,
                                                                                                         dtype=np.float32)
    config = {"r": 4, "lora_alpha": 8, "use_rslora": rslora, "init_lora_weights": "pissa", "base_model_name_or_path": "/m"}
    _adapter(tmp_path / "init", a0, b0, config)
    _adapter(tmp_path / "adapter", a, b, config)
    record = variants.convert(tmp_path / "adapter", tmp_path / "init", tmp_path / "adapter")
    ca, cb, meta = _floats(tmp_path / "adapter")
    new = json.loads((tmp_path / "adapter" / variants.CONFIG).read_text())
    scale = (lambda alpha, r: alpha / math.sqrt(r)) if rslora else (lambda alpha, r: alpha / r)
    assert new["r"] == 8 and new["init_lora_weights"] is True and new["base_model_name_or_path"] == "/m"
    assert scale(new["lora_alpha"], new["r"]) == pytest.approx(scale(8, 4))       # the scaling kept
    assert np.allclose(cb @ ca, b @ a - b0 @ a0, atol=1e-5) and meta == {"format": "pt"}
    assert record["lora_init"] == "pissa" and record["converted_rank"] == 8
    assert variants.convert(tmp_path / "adapter", tmp_path / "init", tmp_path / "adapter") == record   # once only
    assert (cb == _floats(tmp_path / "adapter")[1]).all()


def test_the_sign_flip_works_on_half_precision_bits(tmp_path):
    values = np.array([[1.5, -2.0], [0.25, 0.0]], dtype=np.float16)
    (tmp_path / "init").mkdir()
    (tmp_path / "trained").mkdir()
    for folder in ("init", "trained"):
        variants.write_safetensors(tmp_path / folder / variants.WEIGHTS,
                                   {KEY.format("A"): ("F16", values.view("<u2")),
                                    KEY.format("B"): ("F16", values.view("<u2"))}, None)
        (tmp_path / folder / variants.CONFIG).write_text(json.dumps({"r": 2, "lora_alpha": 4}))
    variants.convert(tmp_path / "trained", tmp_path / "init", tmp_path / "out")
    _, tensors = variants.read_safetensors(tmp_path / "out" / variants.WEIGHTS)
    b = tensors[KEY.format("B")][1].view("<f2")
    assert b.shape == (2, 4) and (b[:, :2] == values).all() and (b[:, 2:] == -values).all()


def test_adapters_that_do_not_match_are_refused(tmp_path):
    a = np.ones((2, 3), dtype=np.float32)
    _adapter(tmp_path / "init", a, a.T.copy(), {"r": 2, "lora_alpha": 4})
    _adapter(tmp_path / "other", np.ones((4, 3), dtype=np.float32), a.T.copy(), {"r": 4, "lora_alpha": 8})
    with pytest.raises(ValueError, match="after training"):
        variants.convert(tmp_path / "other", tmp_path / "init", tmp_path / "out")
    with pytest.raises(ValueError, match="no adapter_model.safetensors"):
        variants.convert(tmp_path / "other", tmp_path / "missing", tmp_path / "out")
    variants.write_safetensors(tmp_path / "init" / variants.WEIGHTS, {"x.lora_magnitude_vector": ("F32", a.view("<u4"))},
                               None)
    variants.write_safetensors(tmp_path / "other" / variants.WEIGHTS, {"x.lora_magnitude_vector": ("F32", a.view("<u4"))},
                               None)
    with pytest.raises(ValueError, match="only lora_A / lora_B"):
        variants.convert(tmp_path / "other", tmp_path / "init", tmp_path / "out")


def test_a_checkpoint_exports_from_its_conversion_only_for_such_a_run(tmp_path):
    run = tmp_path / "run"
    point = run / "checkpoints" / "checkpoint-5"
    a, b = np.ones((2, 3), dtype=np.float32), np.ones((3, 2), dtype=np.float32)
    _adapter(point, a, b, {"r": 2, "lora_alpha": 4})
    row = {"path": str(point)}
    assert checkpoints.export_path(row, run, run / "export" / "checkpoint-5") == point            # a plain run
    _adapter(run / variants.INITIAL, a, b, {"r": 2, "lora_alpha": 4, "init_lora_weights": "olora"})
    out = checkpoints.export_path(row, run, run / "export" / "checkpoint-5")
    assert out == run / "export" / "checkpoint-5" / "adapter"
    assert json.loads((out / variants.CONFIG).read_text())["r"] == 4
    assert json.loads((out / variants.MARKER).read_text())["lora_init"] == "olora"
    assert json.loads((point / variants.CONFIG).read_text())["r"] == 2                             # never written


def test_the_files_are_read_by_the_safetensors_library_when_installed(tmp_path):
    safetensors_numpy = pytest.importorskip("safetensors.numpy")
    values = np.arange(6, dtype=np.float32).reshape(2, 3)
    variants.write_safetensors(tmp_path / "x.safetensors", {"w": ("F32", values.view("<u4"))}, {"format": "pt"})
    assert (safetensors_numpy.load_file(str(tmp_path / "x.safetensors"))["w"] == values).all()


# --------------------------------------------------------------------------- #
# Through peft itself (a training Python, the CPU only)
# --------------------------------------------------------------------------- #

SCRIPT = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
import torch
from transformers import LlamaConfig, LlamaForCausalLM
from peft import LoraConfig, PeftModel, get_peft_model
import lora_variants, lora_worker
from lora_checkpoints import export_path
work = Path(sys.argv[2])
torch.manual_seed(0)
config = LlamaConfig(vocab_size=64, hidden_size=32, intermediate_size=64, num_hidden_layers=2, num_attention_heads=2,
                     num_key_value_heads=2, max_position_embeddings=64)
LlamaForCausalLM(config).save_pretrained(work / "base")
ids = torch.randint(0, 64, (2, 12))
def logits(model):
    model.eval()                                             # no dropout on the adapter's input
    with torch.no_grad():
        return model(input_ids=ids).logits
def build(hyper):
    base = LlamaForCausalLM.from_pretrained(work / "base")
    return get_peft_model(base, LoraConfig(**lora_worker.lora_options({"lora_rank": 4, "lora_alpha": 8}, hyper)))
out = {}
for init, rslora in (("pissa", False), ("olora", False), ("pissa", True)):
    hyper = {"lora_init": init, **({"use_rslora": True} if rslora else {})}
    run = work / f"{init}_{rslora}"
    original = logits(LlamaForCausalLM.from_pretrained(work / "base"))
    model = build(hyper)
    same_at_start = float((logits(model) - original).abs().max())
    lora_variants.keep_initial(model, run, hyper)
    with torch.no_grad():
        for p in model.parameters():
            if p.requires_grad:
                p.add_(0.05 * torch.randn_like(p))          # what training would do to the adapter
    trained = logits(model)
    model.save_pretrained(str(run / "checkpoints" / "checkpoint-1"))
    lora_variants.save(model, run / "adapter", run, hyper)
    plain = PeftModel.from_pretrained(LlamaForCausalLM.from_pretrained(work / "base"), str(run / "adapter"))
    exported = export_path({"path": str(run / "checkpoints" / "checkpoint-1")}, run, run / "export" / "checkpoint-1")
    from_checkpoint = PeftModel.from_pretrained(LlamaForCausalLM.from_pretrained(work / "base"), str(exported))
    resumed = build(hyper)                                   # a resume: the same initialisation, then the weights
    resumed.load_adapter(str(run / "checkpoints" / "checkpoint-1"), "default", is_trainable=True)
    out[f"{init}_{rslora}"] = {"start": same_at_start, "changed": float((trained - original).abs().max()),
                               "converted": float((logits(plain) - trained).abs().max()),
                               "checkpoint": float((logits(from_checkpoint) - trained).abs().max()),
                               "resumed": float((logits(resumed) - trained).abs().max()),
                               "rank": json.loads((run / "adapter" / "adapter_config.json").read_text())["r"]}
print(json.dumps(out))
'''


def test_pissa_and_olora_through_peft_on_a_tiny_model(tmp_path):
    python = _training_python()
    if python is None:
        pytest.skip("no training Python with torch, transformers and peft")
    script = tmp_path / "variants_check.py"
    script.write_text(SCRIPT)
    done = subprocess.run([python, str(script), str(ROOT / "scripts" / "training"), str(tmp_path)], capture_output=True,
                          text=True, timeout=300, env={**os.environ, "CUDA_VISIBLE_DEVICES": "",
                                                       "PYTHONPATH": str(ROOT)})
    assert done.returncode == 0, done.stderr[-3000:]
    for name, result in json.loads(done.stdout.strip().splitlines()[-1]).items():
        assert result["start"] < 1e-4, name                  # PiSSA / OLoRA leave the model as it was at the start
        assert result["changed"] > 1e-3, name                # the "training" changed it
        assert result["converted"] < 1e-4, name              # the original base + the converted adapter: the same
        assert result["checkpoint"] < 1e-4, name             # a checkpoint exported through its conversion: the same
        assert result["resumed"] < 1e-4, name                # a resume rebuilds the residual base, then the weights
        assert result["rank"] == 8, name
