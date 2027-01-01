"""
FEAT-11: GRPO with verifiable rewards (scripts/training/lora_grpo.py). Pure: the data format and its refusals, the
planner's check, every kind of check (JSON with keys, the final answer as a number or a text, a pattern, texts that
must or must not be there, Python tests), the advantages within a group, the plan (groups fill the batch). In the
bubblewrap sandbox (skipped without bwrap): the share of tests that pass, and code that reads the home, opens a
socket, loops forever or takes too much memory scores 0. With a training Python (skipped otherwise), on a tiny random
model (a word of five rewarded): the mean reward of sampled answers rises with GRPO steps, the reference (adapter off) never moves.
"""

from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders
from tests.unit.domains.science.mlresearch.training.test_lora_dpo import ROOT, _training_python

add_script_folders("training")
grpo = importlib.import_module("lora_grpo")


def test_the_data_and_its_refusals(tmp_path):
    prompt, checks = grpo.task_of({"prompt": "2+2?", "reward": {"kind": "answer", "expected": "4"}})
    assert prompt == [{"role": "user", "content": "2+2?"}] and checks[0]["kind"] == "answer"
    _, checks = grpo.task_of({"messages": [{"role": "user", "content": "f"}],
                              "reward": [{"kind": "python_tests", "tests": "assert f(1) == 2"}, {"kind": "json"}]})
    assert checks[0]["tests"] == ["assert f(1) == 2"] and len(checks) == 2
    for bad in ({"prompt": "x"}, {"prompt": "x", "reward": {"kind": "vibes"}}, {"reward": {"kind": "json"}},
                {"prompt": "x", "reward": {"kind": "regex", "pattern": "("}},
                {"prompt": "x", "reward": {"kind": "answer"}},
                {"messages": [{"role": "assistant", "content": "a"}], "reward": {"kind": "json"}}):
        with pytest.raises(ValueError):
            grpo.task_of(bad)
    (tmp_path / "train.jsonl").write_text(json.dumps({"prompt": "x", "reward": {"kind": "json"}}) + "\nnot json\n")
    report = grpo.check_data(tmp_path)
    assert report["prompts"] == 1 and report["kinds"] == ["json"] and report["problems"][0].startswith("line 2")
    assert grpo.check_data(tmp_path / "missing")["problems"]


def test_every_check_scores():
    assert grpo.score([{"kind": "answer", "expected": "1,000"}], "Thinking...\nAnswer: 1000.") == 1.0
    assert grpo.score([{"kind": "answer", "expected": "42"}], "so \\boxed{42} it is") == 1.0
    assert grpo.score([{"kind": "answer", "expected": "Paris"}], "The capital is\nparis") == 1.0
    assert grpo.score([{"kind": "answer", "expected": "42"}], "Answer: 41") == 0.0
    assert grpo.score([{"kind": "json", "required": ["a"]}], 'Here:\n```json\n{"a": 1}\n```') == 1.0
    assert grpo.score([{"kind": "json", "required": ["a", "b"]}], '{"a": 1}') == 0.5
    assert grpo.score([{"kind": "json"}], "not json") == 0.0
    assert grpo.score([{"kind": "regex", "pattern": r"\d{3}"}], "code 123") == 1.0
    assert grpo.score([{"kind": "contains", "all": ["ok"], "none": ["error"]}], "OK done") == 1.0
    assert grpo.score([{"kind": "contains", "all": ["ok"], "none": ["error"]}], "ok but error") == 0.0
    runner = lambda code, tests: 0.5 if "def f" in code else 0.0                  # noqa: E731
    text = "Here:\n```python\ndef f(x):\n    return x\n```"
    assert grpo.score([{"kind": "python_tests", "tests": ["t"]}, {"kind": "regex", "pattern": "Here"}], text,
                      runner) == 0.75
    assert grpo.code_of(text).startswith("def f")


def test_advantages_and_the_plan():
    assert grpo.advantages([1, 1, 1, 1, 0, 1, 0, 1], 4)[:4] == [0.0] * 4                  # a flat group teaches nothing
    second = grpo.advantages([1, 1, 1, 1, 0, 1, 0, 1], 4)[4:]
    assert second[0] < 0 < second[1] and abs(sum(second)) < 1e-9
    plan = grpo.adjust_plan({"batch_size": 8, "grad_accum": 2, "seq_len": 2048, "packing": True})
    assert (plan["batch_size"], plan["grad_accum"], plan["grpo_generations"], plan["grpo_max_new"]) == (2, 2, 4, 512)
    assert plan["packing"] is False and plan["grpo_beta"] == grpo.KL_BETA
    assert grpo.adjust_plan({"batch_size": 1, "seq_len": 512}, full=True)["grpo_beta"] == 0.0


def test_the_planner_adjusts_a_grpo_run():
    import lora_fit

    plan = SimpleNamespace(ok=True, reason="", method="lora", backend="peft", lora_alpha=32, learning_rate=2e-4,
                           optim="", batch_size=4, grad_accum=4, packing=True, chunked_loss=True, seq_len=1024,
                           notes=[])
    lora_fit.apply(plan, {"objective": "grpo"}, SimpleNamespace(packages={"peft": "0.22"}),
                   SimpleNamespace(accelerator="cuda"), None)
    assert (plan.batch_size, plan.grad_accum, plan.learning_rate, plan.grpo_generations) == (1, 4, 5e-6, 4)
    assert any("GRPO" in note for note in plan.notes)


@pytest.mark.skipif(shutil.which("bwrap") is None, reason="bubblewrap is not installed")
def test_the_answers_code_runs_isolated():
    assert grpo.run_python_tests("def f(x):\n    return 2 * x\n", ["assert f(2) == 4", "assert f(0) == 1"]) == 0.5
    home = os.path.expanduser("~/.bashrc")
    for code in (f"open({home!r}).read()", "import socket\nsocket.create_connection(('1.1.1.1', 80), 2)",
                 "x = bytearray(3 << 30)", "raise SystemExit(0)"):
        assert grpo.run_python_tests(code, ["assert True"]) == 0.0, code


SCRIPT = r'''
import json, sys
sys.path[:0] = [sys.argv[1], sys.argv[2]]
import torch
from peft import LoraConfig, get_peft_model
from tests.support import tiny_causal_lm as tiny
import lora_grpo
torch.manual_seed(0)
tokenizer = tiny.tokenizer()
model = tiny.model()
model = get_peft_model(model, LoraConfig(r=8, lora_alpha=16, target_modules=["q_proj", "v_proj", "o_proj", "down_proj"],
                                         lora_dropout=0.0))
items = lora_grpo.encode_prompts([{"prompt": "run tests", "reward": {"kind": "regex", "pattern": r"\b(ok|done|fine|yes|pass)\b"}}] * 4,
                                 tokenizer, 64, 6)
inputs = lora_grpo.collate_prompts(items, tokenizer.pad_token_id, torch)
plan = {"grpo_generations": 8, "grpo_max_new": 6, "grpo_beta": 0.04}

def mean_reward():
    probe = {**plan, "grpo_generations": 16}
    with torch.no_grad():
        model.train()
        _, metrics = lora_grpo.grpo_loss(model, inputs, tokenizer, probe, torch)
    return metrics["grpo/reward"]

reference = model.base_model.model.model.layers[0].self_attn.q_proj.base_layer.weight.detach().clone()
before = sum(mean_reward() for _ in range(3)) / 3
optimizer = torch.optim.Adam([p for p in model.parameters() if p.requires_grad], lr=2e-2)
for _ in range(60):
    model.train()
    loss, metrics = lora_grpo.grpo_loss(model, inputs, tokenizer, plan, torch)
    optimizer.zero_grad(); loss.backward(); optimizer.step()
after = sum(mean_reward() for _ in range(3)) / 3
moved = float((model.base_model.model.model.layers[0].self_attn.q_proj.base_layer.weight - reference).abs().max())
model.eval()
evaluation, _ = lora_grpo.grpo_loss(model, inputs, tokenizer, plan, torch)
print(json.dumps({"before": before, "after": after, "moved": moved, "kl": metrics.get("grpo/kl"),
                  "eval": float(evaluation)}))
'''


def test_grpo_teaches_a_tiny_model_in_the_training_python(tmp_path):
    python = _training_python()
    if python is None:
        pytest.skip("no training Python with torch, transformers and peft")
    script = tmp_path / "grpo_check.py"
    script.write_text(SCRIPT)
    done = subprocess.run([python, str(script), str(ROOT / "scripts" / "training"), str(ROOT)], capture_output=True,
                          text=True, timeout=600,
                          env={**os.environ, "OMP_NUM_THREADS": "2", "CUDA_VISIBLE_DEVICES": ""})
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["after"] > result["before"] + 0.15 and result["after"] > 0.45, result   # it learned the words
    assert result["moved"] == 0.0 and result["kl"] is not None             # the reference never trains
    assert 0.0 <= result["eval"] <= 1.0
