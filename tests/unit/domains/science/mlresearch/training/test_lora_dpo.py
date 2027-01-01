"""
FEAT-9: DPO on the LoRA path (scripts/training/lora_dpo.py). Pure: the pair formats and their refusals, the data check
the planner runs, the DPO plan (half the batch, twice the accumulation, a capped learning rate), the loss of one pair
(ln 2 when the policy is the reference), the answers' masks with the prompt cut from the left. With a training Python
(torch + transformers + peft; skipped otherwise): on a tiny random Llama built from a configuration (nothing
downloaded), the loss starts at ln 2 exactly (a fresh LoRA is the reference: the adapter off), the reference never
moves, and a few steps teach the preferred answer (loss down, accuracy 1).
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[6]
sys.path.insert(0, str(ROOT / "scripts" / "training"))

import lora_dpo  # noqa: E402


def test_pairs_and_their_refusals(tmp_path):
    assert lora_dpo.pair_of({"prompt": "Hi", "chosen": "Hello!", "rejected": "Go away."}) == (
        [{"role": "user", "content": "Hi"}], "Hello!", "Go away.")
    messages = [{"role": "system", "content": "Be kind"}, {"role": "user", "content": "Hi"}]
    assert lora_dpo.pair_of({"messages": messages, "chosen": {"role": "assistant", "content": "Hello!"},
                             "rejected": [{"role": "assistant", "content": "No."}]})[2] == "No."
    for bad in ([], {"prompt": "Hi"}, {"prompt": "Hi", "chosen": "a", "rejected": "a"},
                {"messages": [{"role": "assistant", "content": "x"}], "chosen": "a", "rejected": "b"}):
        with pytest.raises(ValueError):
            lora_dpo.pair_of(bad)
    (tmp_path / "train.jsonl").write_text(json.dumps({"prompt": "Hi", "chosen": "a", "rejected": "b"}) + "\n"
                                          + "not json\n" + json.dumps({"messages": [{"role": "user", "content": "x"}]}))
    report = lora_dpo.check_data(tmp_path)
    assert report["pairs"] == 1 and [p.split(":")[0] for p in report["problems"]] == ["line 2", "line 3"]
    assert lora_dpo.check_data(tmp_path / "missing")["problems"]


def test_the_plan_and_the_loss():
    plan = lora_dpo.adjust_plan({"batch_size": 4, "grad_accum": 2, "learning_rate": 2e-4, "packing": True})
    assert (plan["objective"], plan["batch_size"], plan["grad_accum"], plan["learning_rate"], plan["packing"]) == (
        "dpo", 2, 4, 5e-5, False)
    assert lora_dpo.adjust_plan({"batch_size": 1, "grad_accum": 8})["grad_accum"] == 8
    with pytest.raises(ValueError):
        lora_dpo.adjust_plan({}, beta=0)
    assert lora_dpo.dpo_loss_value(-5, -5, -5, -5) == pytest.approx(math.log(2))
    assert lora_dpo.dpo_loss_value(-1, -9, -5, -5, beta=1.0) < 0.001                # the preferred answer learned
    assert lora_dpo.dpo_loss_value(-9, -1, -5, -5, beta=10.0) == pytest.approx(80, rel=1e-6)   # stable far out


class CharTokenizer:
    """A chat template of one character per token: '<u>' + user text + '<a>' + answer."""

    def apply_chat_template(self, messages, tokenize=True, add_generation_prompt=False):
        text = "".join(("<u>" if m["role"] != "assistant" else "<a>") + m["content"] for m in messages)
        return [ord(char) for char in text + ("<a>" if add_generation_prompt else "")]


def test_the_answers_masks_and_a_long_prompt():
    rows = [{"prompt": "x" * 40, "chosen": "good", "rejected": "bad!"}, {"prompt": "Hi", "chosen": "ok", "rejected": "y" * 60}]
    items = lora_dpo.encode_pairs(rows, CharTokenizer(), 20)
    assert len(items) == 1                                                   # the second answer does not fit 20
    item = items[0]
    assert len(item["chosen_ids"]) == 20 and sum(item["chosen_mask"]) == 4
    assert "".join(chr(i) for i, m in zip(item["chosen_ids"], item["chosen_mask"]) if m) == "good"


def _training_python() -> str | None:
    candidates = [os.environ.get("CARLEGID_TRAINING_TEST_PYTHON", ""),
                  str(Path.home() / "miniforge3" / "envs" / "mcb-dev" / "bin" / "python")]
    for python in candidates:
        if python and Path(python).is_file():
            probe = subprocess.run([python, "-c", "import torch, transformers, peft"], capture_output=True, timeout=120)
            if probe.returncode == 0:
                return python
    return None


SCRIPT = r'''
import json, math, sys
sys.path.insert(0, sys.argv[1])
import torch
from transformers import LlamaConfig, LlamaForCausalLM
from peft import LoraConfig, get_peft_model
import lora_dpo
torch.manual_seed(0)
model = LlamaForCausalLM(LlamaConfig(vocab_size=64, hidden_size=32, intermediate_size=64, num_hidden_layers=2,
                                     num_attention_heads=2, num_key_value_heads=2, max_position_embeddings=64))
model = get_peft_model(model, LoraConfig(r=4, lora_alpha=8, target_modules=["q_proj", "v_proj"], lora_dropout=0.0))
prompt = [5, 6, 7, 8]
batch = [{"chosen_ids": prompt + [10, 11, 12], "chosen_mask": [0] * 4 + [1] * 3,
          "rejected_ids": prompt + [20, 21], "rejected_mask": [0] * 4 + [1] * 2}] * 2
inputs = lora_dpo.collate_pairs(batch, 0, torch)
with torch.no_grad(), model.disable_adapter():
    reference = lora_dpo.answer_logps(model, inputs, torch)
first, _ = lora_dpo.dpo_loss(model, inputs, 0.5, torch)
optimizer = torch.optim.Adam([p for p in model.parameters() if p.requires_grad], lr=1e-2)
for _ in range(60):
    loss, metrics = lora_dpo.dpo_loss(model, inputs, 0.5, torch)
    optimizer.zero_grad(); loss.backward(); optimizer.step()
with torch.no_grad(), model.disable_adapter():
    after = lora_dpo.answer_logps(model, inputs, torch)
print(json.dumps({"first": float(first), "last": float(loss), "accuracy": metrics["rewards/accuracy"],
                  "reference_moved": float((after - reference).abs().max())}))
'''


def test_dpo_on_a_tiny_model_in_the_training_python(tmp_path):
    python = _training_python()
    if python is None or shutil.which("true") is None:
        pytest.skip("no training Python with torch, transformers and peft")
    script = tmp_path / "dpo_check.py"
    script.write_text(SCRIPT)
    done = subprocess.run([python, str(script), str(ROOT / "scripts" / "training")], capture_output=True, text=True,
                          timeout=300, env={**os.environ, "OMP_NUM_THREADS": "2", "CUDA_VISIBLE_DEVICES": ""})
    assert done.returncode == 0, done.stderr[-2000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["first"] == pytest.approx(math.log(2), abs=1e-5)         # a fresh LoRA is the reference
    assert result["reference_moved"] == 0.0                                 # the adapter off: the base never trains
    assert result["last"] < result["first"] / 2 and result["accuracy"] == 1.0     # it learned the preference


def test_the_plan_of_a_dpo_run_keeps_the_owners_values():
    from types import SimpleNamespace

    import lora_fit

    def plan():
        return SimpleNamespace(ok=True, reason="", method="lora", backend="peft", lora_alpha=32, learning_rate=2e-4,
                               optim="", batch_size=4, grad_accum=4, packing=True, chunked_loss=True, notes=[])

    env, hardware, model = SimpleNamespace(packages={"peft": "0.22.0"}), SimpleNamespace(accelerator="cuda"), None
    chosen = plan()
    lora_fit.apply(chosen, {"objective": "dpo"}, env, hardware, model)
    assert (chosen.batch_size, chosen.grad_accum, chosen.learning_rate, chosen.packing, chosen.chunked_loss) == (
        2, 8, 5e-5, False, False)
    assert any("DPO" in note for note in chosen.notes)
    own = plan()
    lora_fit.apply(own, {"objective": "dpo", "learning_rate": 1e-4, "gradient_accumulation": 3}, env, hardware, model)
    assert (own.batch_size, own.grad_accum, own.learning_rate) == (2, 3, 1e-4)
    plain = plan()
    lora_fit.apply(plain, {"objective": "sft"}, env, hardware, model)
    assert (plain.batch_size, plain.packing) == (4, True)


def test_the_planner_refuses_data_that_are_not_pairs(tmp_path):
    from engine.domains.science.mlresearch.tools import lora

    (tmp_path / "train.jsonl").write_text(json.dumps({"messages": [{"role": "user", "content": "hi"},
                                                                    {"role": "assistant", "content": "hello"}]}) + "\n")
    report = lora._dpo_data(tmp_path)
    assert report["pairs"] == 0 and "line 1" in report["problems"][0]
