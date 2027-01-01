"""
FEAT-14: full fine-tuning (scripts/training/lora_full.py, through lora_fit.apply and lora_worker.py). Pure: the
precisions tried (most precise first), the memory of weights + gradients + optimizer state, the trained share of
chosen layers, the plan (fp32 master weights when they fit, bf16 with an 8-bit optimizer when only that fits, refused
when nothing does), the LoRA-only options refused, the export of a whole model without a merge. With a training
Python (torch + transformers; skipped otherwise), on a tiny random Llama built from a configuration: only the chosen
layer trains, the DPO loss starts at ln 2 exactly with the reference computed once before training (no adapter to
switch off), a few steps teach the preference, and the saved model is whole, in the base's dtype, and loads back.
"""

from __future__ import annotations

import importlib
import json
import math
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders
from tests.unit.domains.science.mlresearch.training.test_lora_dpo import ROOT, _training_python

add_script_folders("training")
trainer = importlib.import_module("train_lora")
lora_full = importlib.import_module("lora_full")
exporter = importlib.import_module("lora_export")
ollama = importlib.import_module("lora_ollama")


def model(params_b: float, layers: int = 28, hidden: int = 1536, vocab: int = 151936):
    return trainer.ModelFacts(path="/m", params_b=params_b, n_layers=layers, hidden=hidden, vocab=vocab,
                              context_length=32768, model_type="qwen2", has_tools=True)


def gpu(free_mb: int, capability: float = 8.6):
    return trainer.HardwareFacts(vendor="nvidia", gpus=[trainer.GpuFacts("GPU", free_mb + 500, free_mb, capability)],
                                 ram_mb=32000)


def env(bnb: bool = True):
    packages = {"torch": "2.4", "transformers": "4.46", "peft": "0.13", "accelerate": "1.0"}
    return trainer.EnvFacts("/env/bin/python", {**packages, **({"bitsandbytes": "0.44"} if bnb else {})})


DATA = trainer.DatasetFacts(train=200, validation=20, p95_tokens=1000, max_tokens=4000)


def test_the_windows_are_the_planners():
    assert lora_full.WINDOWS == trainer.SEQ_CANDIDATES and lora_full.BATCHES == trainer.BATCH_CANDIDATES
    assert lora_full.MIN_SEQ == trainer.MIN_SEQ and lora_full.EFFECTIVE_BATCH == trainer.EFFECTIVE_BATCH


def test_the_precisions_most_precise_first():
    assert lora_full.candidates("cuda", True, "bf16") == [("fp32", "adamw_torch_fused"), ("fp32", "paged_adamw_8bit"),
                                                          ("bf16", "paged_adamw_8bit")]
    assert lora_full.candidates("cuda", False, "bf16") == [("fp32", "adamw_torch_fused"), ("bf16", "adamw_torch_fused")]
    assert lora_full.candidates("cuda", True, "fp16") == [("fp32", "adamw_torch_fused"), ("fp32", "paged_adamw_8bit")]
    assert lora_full.candidates("mps", True, "bf16") == [("fp32", "adamw_torch"), ("bf16", "adamw_torch")]
    assert lora_full.candidates("cuda", True, "bf16", "adafactor") == [("fp32", "adafactor"), ("bf16", "adafactor")]
    small = model(0.5, 24, 896)
    sizes = [lora_full.estimate_mb(small, p, o, 1024, 1, True) for p, o in lora_full.candidates("cuda", True, "bf16")]
    assert sizes == sorted(sizes, reverse=True)                       # each step lighter than the one before
    share = lora_full.trained_share(small, [20, 21, 22, 23])
    assert 0.1 < share < 4 / 24 and lora_full.trained_share(small, None) == 1.0
    assert lora_full.estimate_mb(small, "fp32", "adamw_torch", 1024, 1, True, share) < sizes[0]


def test_the_plan_picks_the_most_precise_that_fits():
    roomy = trainer.plan_training(gpu(24000), env(), model(0.5, 24, 896), DATA, hyper={"full_finetune": True})
    assert roomy.ok and roomy.method == "full" and roomy.full_precision == "fp32", roomy.reason
    assert roomy.optim == "adamw_torch_fused" and roomy.learning_rate == 1e-5 and roomy.estimated_mb <= roomy.budget_mb
    assert any("full fine-tuning: every weight" in note for note in roomy.notes)
    eight = trainer.plan_training(gpu(7500), env(), model(0.5, 24, 896), DATA, hyper={"full_finetune": True})
    assert eight.ok and (eight.full_precision, eight.optim) == ("fp32", "paged_adamw_8bit"), eight.reason   # 8 GB
    tight = trainer.plan_training(gpu(5000), env(), model(0.5, 24, 896), DATA, hyper={"full_finetune": True})
    assert tight.ok and (tight.full_precision, tight.optim) == ("bf16", "paged_adamw_8bit"), tight.reason
    assert any("bf16 weights" in note for note in tight.notes)
    layers = trainer.plan_training(gpu(5000), env(), model(0.5, 24, 896), DATA,
                                   hyper={"full_finetune": True, "layers": [20, 21, 22, 23]})
    assert layers.ok and layers.full_precision == "fp32" and any("chosen layers" in note for note in layers.notes)
    big = trainer.plan_training(gpu(7500), env(), model(1.5), DATA, hyper={"full_finetune": True})
    assert not big.ok and big.reason.startswith("not enough VRAM for full fine-tuning")
    assert not any(note.startswith("fit:") for note in big.notes)     # LoRA's own suggestions do not apply
    lora = trainer.plan_training(gpu(7500), env(), model(1.5), DATA)
    assert lora.ok and lora.method in ("lora", "qlora")                # LoRA still fits where full does not
    dpo = trainer.plan_training(gpu(24000), env(), model(0.5, 24, 896), DATA,
                                hyper={"full_finetune": True, "objective": "dpo"})
    assert dpo.ok and dpo.learning_rate == 1e-6 and any("reference" in note for note in dpo.notes)
    own = trainer.plan_training(gpu(24000), env(), model(0.5, 24, 896), DATA,
                                hyper={"full_finetune": True, "learning_rate": 3e-5, "gradient_accumulation": 5})
    assert (own.learning_rate, own.grad_accum) == (3e-5, 5)


def test_lora_options_are_refused_and_the_backend_is_the_trainers():
    refused = trainer.plan_training(gpu(24000), env(), model(0.5, 24, 896), DATA,
                                    hyper={"full_finetune": True, "use_dora": True})
    assert not refused.ok and "full fine-tuning trains no adapter" in refused.reason
    plan = SimpleNamespace(ok=True, reason="", device="cuda", dtype="bf16", backend="unsloth", kernels=["x"],
                           base_dtype="", chunked_loss=True, budget_mb=20000, recompute="all", seq_len=1024,
                           batch_size=4, grad_accum=4, learning_rate=2e-4, optim="", notes=[])
    lora_full.adjust(plan, {"full_finetune": True}, model(0.5, 24, 896), 1000, {"bitsandbytes": "0.44"})
    assert plan.ok and plan.backend == "carlegid" and plan.kernels == [] and plan.method == "full"


def test_a_whole_model_is_exported_without_a_merge(tmp_path):
    run = tmp_path / "run"
    (run / "model").mkdir(parents=True)
    (run / "model" / "config.json").write_text("{}")
    (run / "model" / "model.safetensors").write_bytes(b"0" * 2048)
    llama = ollama.LlamaCpp(root=tmp_path, convert_hf=tmp_path / "convert_hf_to_gguf.py", quantize=tmp_path / "q")
    plan = exporter.plan_export(run / "adapter", route="adapter", llama=llama, python="py")
    assert not plan.refusal and plan.route == "merged" and plan.ram_mb == 0
    assert plan.steps[0] == "convert the merged model to GGUF f16" and not any("merge the" in s for s in plan.steps)
    assert plan.commands[0][2] == str(run / "model") and any("no merge" in note for note in plan.notes)
    from engine.domains.science.mlresearch.training import run_files

    assert run_files.final_weights(run) == run / "model" and run_files.is_weights_folder(run / "model")


SCRIPT = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
out = sys.argv[2]
import torch
from tokenizers import Tokenizer, models
from transformers import AutoModelForCausalLM, LlamaConfig, LlamaForCausalLM, PreTrainedTokenizerFast
import lora_dpo, lora_full
torch.manual_seed(0)
base = out + "/base"
config = LlamaConfig(vocab_size=64, hidden_size=32, intermediate_size=64, num_hidden_layers=2, num_attention_heads=2,
                     num_key_value_heads=2, max_position_embeddings=64)
LlamaForCausalLM(config).to(torch.bfloat16).save_pretrained(base)
vocab = {f"t{i}": i for i in range(64)}
PreTrainedTokenizerFast(tokenizer_object=Tokenizer(models.WordLevel(vocab=vocab, unk_token="t0")), unk_token="t0",
                        pad_token="t0", eos_token="t1").save_pretrained(base)
job = {"base_model": base, "hyper": {"layers": [1]}}
model, tokenizer = lora_full.load(job, {"device": "cpu", "full_precision": "fp32"}, torch)
trainable = sorted({name.split(".layers.")[1].split(".")[0] for name, p in model.named_parameters()
                    if p.requires_grad and ".layers." in name})
outer = [name for name, p in model.named_parameters() if p.requires_grad and ".layers." not in name]
before0 = model.model.layers[0].self_attn.q_proj.weight.detach().clone()
model.gradient_checkpointing_disable()
prompt = [5, 6, 7, 8]
items = [{"chosen_ids": prompt + [10, 11, 12], "chosen_mask": [0] * 4 + [1] * 3,
          "rejected_ids": prompt + [20, 21], "rejected_mask": [0] * 4 + [1] * 2}] * 2
collate = lambda chunk: lora_dpo.collate_pairs(chunk, 0, torch)
lora_full.add_reference(items, model, collate, lora_dpo.answer_logps, torch, 2, True)
inputs = collate(items)
first, _ = lora_dpo.dpo_loss(model, inputs, 0.5, torch)
optimizer = torch.optim.Adam([p for p in model.parameters() if p.requires_grad], lr=1e-2)
for _ in range(40):
    loss, metrics = lora_dpo.dpo_loss(model, inputs, 0.5, torch)
    optimizer.zero_grad(); loss.backward(); optimizer.step()
moved0 = float((model.model.layers[0].self_attn.q_proj.weight - before0).abs().max())
lora_full.save(model, tokenizer, out + "/model", base, torch)
from safetensors.torch import load_file
saved = load_file(out + "/model/model.safetensors")
again = AutoModelForCausalLM.from_pretrained(out + "/model", dtype=torch.float32)
same = float((again.model.layers[1].mlp.up_proj.weight - model.model.layers[1].mlp.up_proj.weight.to(torch.bfloat16)
              .float()).abs().max())
print(json.dumps({"trainable": trainable, "outer": outer, "first": float(first), "last": float(loss),
                  "accuracy": metrics["rewards/accuracy"], "moved0": moved0,
                  "dtypes": sorted({str(t.dtype) for t in saved.values()}), "same": same,
                  "reference": items[0]["reference"]}))
'''


def test_full_fine_tuning_on_a_tiny_model_in_the_training_python(tmp_path):
    python = _training_python()
    if python is None:
        pytest.skip("no training Python with torch, transformers and peft")
    script = tmp_path / "full_check.py"
    script.write_text(SCRIPT)
    done = subprocess.run([python, str(script), str(ROOT / "scripts" / "training"), str(tmp_path)],
                          capture_output=True, text=True, timeout=300,
                          env={**os.environ, "OMP_NUM_THREADS": "2", "CUDA_VISIBLE_DEVICES": "", "HF_HUB_OFFLINE": "1"})
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["trainable"] == ["1"] and result["outer"] == []           # only the chosen layer, no embeddings
    assert result["moved0"] == 0.0                                          # a frozen layer never moves
    assert result["first"] == pytest.approx(math.log(2), abs=1e-5)         # the start is the reference
    assert result["last"] < result["first"] / 2 and result["accuracy"] == 1.0
    assert result["dtypes"] == ["torch.bfloat16"] and result["same"] == 0.0     # whole, in the base's dtype
    assert len(result["reference"]) == 2
    assert (tmp_path / "model" / "config.json").is_file() and (tmp_path / "model" / "tokenizer.json").is_file()
