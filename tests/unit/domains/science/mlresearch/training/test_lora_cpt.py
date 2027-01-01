"""
FEAT-12: continued pre-training on raw text (scripts/training/lora_cpt.py). Pure: the documents of a split from
train.jsonl {"text"} lines or from .txt / .md files (a tenth held out for validation), the data check the planner runs,
the full windows with EOS between documents and no padding. With a training Python (skipped otherwise): a tiny random
Llama reading one repeated sentence is learning it (the loss falls by more than a tenth), every token counted.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[6]
sys.path.insert(0, str(ROOT / "scripts" / "training"))

import lora_cpt  # noqa: E402
from tests.unit.domains.science.mlresearch.training.test_lora_dpo import _training_python  # noqa: E402


def test_documents_from_jsonl_or_text_files(tmp_path):
    jsonl = tmp_path / "a"
    jsonl.mkdir()
    (jsonl / "train.jsonl").write_text(json.dumps({"text": "First."}) + "\n" + json.dumps({"other": 1}) + "\nnot json\n")
    (jsonl / "validation.jsonl").write_text(json.dumps({"text": "Held."}) + "\n")
    assert lora_cpt.documents(jsonl) == ["First."] and lora_cpt.documents(jsonl, "validation") == ["Held."]
    report = lora_cpt.check_data(jsonl)
    assert report["documents"] == 1 and [p.split(":")[0] for p in report["problems"]] == ["line 2", "line 3"]
    texts = tmp_path / "b"
    texts.mkdir()
    for number in range(12):
        (texts / f"doc{number:02}.md").write_text(f"Document {number}")
    (texts / "image.png").write_bytes(b"x")
    assert len(lora_cpt.documents(texts)) == 11 and lora_cpt.documents(texts, "validation") == ["Document 11"]
    assert lora_cpt.check_data(texts) == {"documents": 11, "characters": sum(len(f"Document {n}") for n in range(11)),
                                          "problems": []}
    assert lora_cpt.check_data(tmp_path / "empty")["problems"]


def test_full_windows_with_eos_between_documents():
    windows = lora_cpt.windows([[1, 2, 3], [4, 5], [6, 7, 8, 9, 10, 11]], 4, eos=0)
    assert windows == [[1, 2, 3, 0], [4, 5, 0, 6], [7, 8, 9, 10], [11, 0]]
    assert all(len(window) == 8 for window in lora_cpt.windows([[7] * 40], 8, eos=None))
    assert lora_cpt.windows([[1]], 8, eos=None) == []                       # too short to learn from


class Tokenizer:
    bos_token_id, eos_token_id = 1, 2

    def __call__(self, text, add_special_tokens=False):
        return {"input_ids": [3 + (ord(char) % 50) for char in text]}


def test_encode_text_labels_every_token():
    items = lora_cpt.encode_text(["abcdefgh", "ij"], Tokenizer(), 6)
    assert items[0]["input_ids"][0] == 1 and items[0]["labels"] == items[0]["input_ids"]
    assert all(len(item["input_ids"]) <= 6 for item in items)


SCRIPT = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
import torch
from transformers import LlamaConfig, LlamaForCausalLM
from peft import LoraConfig, get_peft_model
import lora_cpt
torch.manual_seed(0)
model = LlamaForCausalLM(LlamaConfig(vocab_size=64, hidden_size=32, intermediate_size=64, num_hidden_layers=2,
                                     num_attention_heads=2, num_key_value_heads=2, max_position_embeddings=64))
model = get_peft_model(model, LoraConfig(r=8, lora_alpha=16, target_modules="all-linear",
                                         lora_dropout=0.0))
class Tok:
    bos_token_id, eos_token_id = 1, 2
    def __call__(self, text, add_special_tokens=False):
        return {"input_ids": [3 + (ord(c) % 50) for c in text]}
items = lora_cpt.encode_text(["the quick brown fox jumps over the lazy dog. " * 6], Tok(), 32)
ids = torch.tensor([item["input_ids"] for item in items if len(item["input_ids"]) == 32])
optimizer = torch.optim.Adam([p for p in model.parameters() if p.requires_grad], lr=2e-2)
losses = []
for _ in range(120):
    loss = model(input_ids=ids, labels=ids).loss
    optimizer.zero_grad(); loss.backward(); optimizer.step(); losses.append(float(loss))
print(json.dumps({"first": losses[0], "last": losses[-1], "windows": len(ids)}))
'''


def test_cpt_on_a_tiny_model_in_the_training_python(tmp_path):
    python = _training_python()
    if python is None:
        pytest.skip("no training Python with torch, transformers and peft")
    script = tmp_path / "cpt_check.py"
    script.write_text(SCRIPT)
    done = subprocess.run([python, str(script), str(ROOT / "scripts" / "training")], capture_output=True, text=True,
                          timeout=300, env={**os.environ, "OMP_NUM_THREADS": "2", "CUDA_VISIBLE_DEVICES": ""})
    assert done.returncode == 0, done.stderr[-2000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["windows"] >= 5 and result["last"] < 0.9 * result["first"]        # the text is being learned
