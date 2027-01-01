"""
FEAT-13: ORPO, SimPO and KTO on the LoRA path (scripts/training/lora_prefs.py). Pure: the KTO rows and the data
check (good and bad answers both needed), the ORPO, SimPO and KTO values against their formulas. With a training Python (skipped
otherwise), on a tiny random Llama: ORPO raises the chosen answer's odds over the rejected one's with no reference
pass; SimPO (no reference either) starts at log(1 + e^gamma) for equal answers and raises the chosen answer's
length-normalised reward over the rejected one's, the objective is accepted by the hyperparameters; KTO starts at 1 - sigmoid(0) = 0.5 (a fresh LoRA is the reference), pushes the good answer up and the bad one
down, and the reference never moves.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[6]
sys.path.insert(0, str(ROOT / "scripts" / "training"))

import lora_prefs  # noqa: E402
from tests.unit.domains.science.mlresearch.training.test_lora_dpo import _training_python  # noqa: E402


def test_kto_rows_and_their_check(tmp_path):
    assert lora_prefs.kto_row({"prompt": "Hi", "completion": "Hello!", "label": True})[2] is True
    for bad in ({"prompt": "Hi", "completion": "x", "label": "yes"}, {"prompt": "Hi", "label": False},
                {"messages": [{"role": "assistant", "content": "x"}], "completion": "y", "label": True}):
        with pytest.raises(ValueError):
            lora_prefs.kto_row(bad)
    (tmp_path / "train.jsonl").write_text(json.dumps({"prompt": "Hi", "completion": "Hello", "label": True}) + "\n")
    assert "good and bad" in lora_prefs.check_kto(tmp_path)["problems"][-1]
    with open(tmp_path / "train.jsonl", "a") as handle:
        handle.write(json.dumps({"prompt": "Hi", "completion": "Go away", "label": False}) + "\n")
    assert lora_prefs.check_kto(tmp_path) == {"good": 1, "bad": 1, "problems": []}


def test_the_values_match_their_formulas():
    chosen, rejected = math.log(0.5), math.log(0.2)
    odds = math.log(0.5 / 0.5) - math.log(0.2 / 0.8)
    assert lora_prefs.orpo_value(chosen, rejected, 1.0, 0.1) == pytest.approx(1.0 + 0.1 * math.log1p(math.exp(-odds)))
    assert lora_prefs.simpo_value(chosen, rejected, 2.0, 1.0) == pytest.approx(
        math.log1p(math.exp(-(2.0 * (chosen - rejected) - 1.0))))
    assert lora_prefs.simpo_value(-1.0, -1.0, 2.0, 1.0) == pytest.approx(math.log1p(math.e))   # the margin is gamma
    assert lora_prefs.kto_value(0.0, 0.0, True) == pytest.approx(0.5)
    assert lora_prefs.kto_value(5.0, 0.0, True, beta=1.0) < 0.01 < lora_prefs.kto_value(5.0, 0.0, False, beta=1.0)


SCRIPT = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
import torch
from transformers import LlamaConfig, LlamaForCausalLM
from peft import LoraConfig, get_peft_model
import lora_dpo, lora_prefs
def tiny():
    torch.manual_seed(0)
    model = LlamaForCausalLM(LlamaConfig(vocab_size=64, hidden_size=32, intermediate_size=64, num_hidden_layers=2,
                                         num_attention_heads=2, num_key_value_heads=2, max_position_embeddings=64))
    return get_peft_model(model, LoraConfig(r=4, lora_alpha=8, target_modules=["q_proj", "v_proj"], lora_dropout=0.0))
prompt = [5, 6, 7, 8]
pairs = [{"chosen_ids": prompt + [10, 11, 12], "chosen_mask": [0] * 4 + [1] * 3,
          "rejected_ids": prompt + [20, 21], "rejected_mask": [0] * 4 + [1] * 2}] * 2
model = tiny()
inputs = lora_dpo.collate_pairs(pairs, 0, torch)
optimizer = torch.optim.Adam([p for p in model.parameters() if p.requires_grad], lr=1e-2)
first_odds = None
for _ in range(40):
    loss, metrics = lora_prefs.orpo_loss(model, inputs, 0.5, torch)
    first_odds = metrics["orpo/log_odds"] if first_odds is None else first_odds
    optimizer.zero_grad(); loss.backward(); optimizer.step()
orpo = {"first_odds": first_odds, "last_odds": metrics["orpo/log_odds"]}
model = tiny()
batch = [{"ids": prompt + [10, 11, 12], "mask": [0] * 4 + [1] * 3, "good": True},
         {"ids": prompt + [20, 21], "mask": [0] * 4 + [1] * 2, "good": False}]
inputs = lora_prefs.collate_kto(batch, 0, torch)
with torch.no_grad(), model.disable_adapter():
    reference, _ = lora_prefs._answer_stats(model, inputs, torch)
optimizer = torch.optim.Adam([p for p in model.parameters() if p.requires_grad], lr=1e-2)
first = None
for _ in range(40):
    loss, metrics = lora_prefs.kto_loss(model, inputs, 0.5, torch)
    first = float(loss) if first is None else first
    optimizer.zero_grad(); loss.backward(); optimizer.step()
with torch.no_grad():
    policy, _ = lora_prefs._answer_stats(model, inputs, torch)
    with model.disable_adapter():
        after, _ = lora_prefs._answer_stats(model, inputs, torch)
print(json.dumps({"orpo": orpo, "kto_first": first, "kto_last": float(loss),
                  "good_up": float(policy[0] - reference[0]), "bad_down": float(policy[1] - reference[1]),
                  "reference_moved": float((after - reference).abs().max())}))
'''


def test_orpo_and_kto_on_a_tiny_model_in_the_training_python(tmp_path):
    python = _training_python()
    if python is None:
        pytest.skip("no training Python with torch, transformers and peft")
    script = tmp_path / "prefs_check.py"
    script.write_text(SCRIPT)
    done = subprocess.run([python, str(script), str(ROOT / "scripts" / "training")], capture_output=True, text=True,
                          timeout=300, env={**os.environ, "OMP_NUM_THREADS": "2", "CUDA_VISIBLE_DEVICES": ""})
    assert done.returncode == 0, done.stderr[-2000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["orpo"]["last_odds"] > result["orpo"]["first_odds"] + 0.5          # the chosen answer is preferred
    assert result["kto_first"] == pytest.approx(0.5, abs=1e-5)                    # a fresh LoRA is the reference
    assert result["kto_last"] < result["kto_first"] and result["good_up"] > 0 > result["bad_down"]
    assert result["reference_moved"] == 0.0


def test_chosen_layers_and_the_planner_checks(tmp_path):
    """FEAT-14a: layer numbers and ranges become peft's layers_to_transform; the planner checks KTO and text data."""
    import lora_worker

    from engine.domains.science.mlresearch.tools import lora
    from engine.domains.science.mlresearch.training import hyperparams

    assert hyperparams.validate({"layers": "20-23, 30"}) == {"layers": [20, 21, 22, 23, 30]}
    assert hyperparams.validate({"layers": [3, 1, 3]}) == {"layers": [1, 3]}
    for bad in ("x", "5-2", "1-999", ""):
        with pytest.raises(ValueError):
            hyperparams.validate({"layers": bad})
    plan = {"lora_rank": 8, "lora_alpha": 16}
    assert lora_worker.lora_options(plan, {"layers": [20, 21]})["layers_to_transform"] == [20, 21]
    assert "layers_to_transform" not in lora_worker.lora_options(plan, {})
    assert lora_worker.unsloth_options(plan, {"layers": [2]}, 0)["layers_to_transform"] == [2]
    (tmp_path / "train.jsonl").write_text(json.dumps({"prompt": "Hi", "completion": "Hello", "label": True}) + "\n")
    assert lora._script_check("kto", tmp_path)["problems"]                       # no bad answer
    assert lora._script_check("cpt", tmp_path)["problems"]                       # no "text"


SIMPO = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
import torch
from transformers import LlamaConfig, LlamaForCausalLM
from peft import LoraConfig, get_peft_model
import lora_dpo, lora_prefs
torch.manual_seed(0)
model = get_peft_model(LlamaForCausalLM(LlamaConfig(vocab_size=64, hidden_size=32, intermediate_size=64,
                       num_hidden_layers=2, num_attention_heads=2, num_key_value_heads=2, max_position_embeddings=64)),
                       LoraConfig(r=4, lora_alpha=8, target_modules=["q_proj", "v_proj"], lora_dropout=0.0))
prompt = [5, 6, 7, 8]
pairs = [{"chosen_ids": prompt + [10, 11, 12], "chosen_mask": [0] * 4 + [1] * 3,
          "rejected_ids": prompt + [20, 21], "rejected_mask": [0] * 4 + [1] * 2}] * 2
inputs = lora_dpo.collate_pairs(pairs, 0, torch)
optimizer = torch.optim.Adam([p for p in model.parameters() if p.requires_grad], lr=1e-2)
first = None
for _ in range(40):
    loss, metrics = lora_prefs.simpo_loss(model, inputs, 2.0, 1.0, torch)
    first = (float(loss), metrics["rewards/margin"]) if first is None else first
    optimizer.zero_grad(); loss.backward(); optimizer.step()
print(json.dumps({"first_loss": first[0], "first_margin": first[1], "last_loss": float(loss),
                  "last_margin": metrics["rewards/margin"], "accuracy": metrics["rewards/accuracy"]}))
'''


def test_simpo_on_a_tiny_model_in_the_training_python(tmp_path):
    from engine.domains.science.mlresearch.training import hyperparams

    assert "simpo" in hyperparams.FIELDS["objective"].choices
    python = _training_python()
    if python is None:
        pytest.skip("no training Python with torch, transformers and peft")
    script = tmp_path / "simpo_check.py"
    script.write_text(SIMPO)
    done = subprocess.run([python, str(script), str(ROOT / "scripts" / "training")], capture_output=True, text=True,
                          timeout=300, env={**os.environ, "OMP_NUM_THREADS": "2", "CUDA_VISIBLE_DEVICES": ""})
    assert done.returncode == 0, done.stderr[-2000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["last_margin"] > result["first_margin"] + 1.0 and result["accuracy"] == 1.0
    assert result["last_loss"] < result["first_loss"] / 2
