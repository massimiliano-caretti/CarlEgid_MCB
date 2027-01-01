"""
FEAT-3: a fine-tuning run's LoRA adapter chatted with in its own format, through the steering worker with no
direction (engine/llm/activation_steering: model_files.adapter_base, worker.WorkerState.load). Pure: an adapter folder
is read as its local base plus the adapter (layers, hidden size, the adapter's chat template); a base that is not a
local folder is refused (nothing is downloaded). With a training Python (skipped otherwise): the worker loads the
adapter on a tiny model, merges it, and its answers are the adapted model's, not the base's.
"""

from __future__ import annotations

import json
import os
import subprocess

import pytest

from engine.llm.activation_steering.model_files import ModelFolderError, adapter_base, read_model_folder
from tests.unit.domains.science.mlresearch.training.test_lora_dpo import ROOT, _training_python


def _base(folder):
    folder.mkdir()
    (folder / "config.json").write_text(json.dumps({"model_type": "llama", "num_hidden_layers": 2, "hidden_size": 32,
                                                    "max_position_embeddings": 256}))
    (folder / "model.safetensors").write_bytes(b"0" * 4096)
    return folder


def test_an_adapter_folder_is_its_base_plus_the_adapter(tmp_path):
    base = _base(tmp_path / "base")
    adapter = tmp_path / "adapter"
    adapter.mkdir()
    (adapter / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": str(base)}))
    (adapter / "adapter_model.safetensors").write_bytes(b"0" * 1024)
    (adapter / "chat_template.jinja").write_text("{% if tools %}{{ tools }}{% endif %}")
    found = read_model_folder(adapter)
    assert (found.path, found.base, found.n_layers, found.hidden) == (str(adapter), str(base), 2, 32)
    assert found.weight_bytes == 4096 + 1024 and found.has_tools
    assert adapter_base(base) is None                                     # a whole model is not an adapter
    (adapter / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": "org/remote-model"}))
    with pytest.raises(ModelFolderError, match="not a local model folder"):
        read_model_folder(adapter)


SCRIPT = r'''
import json, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1]]
out = Path(sys.argv[2])
import torch
from peft import LoraConfig, get_peft_model
from tests.support import tiny_causal_lm as tiny
from engine.llm.activation_steering.worker import WorkerState
base = tiny.model_folder(out / "base")
model = tiny.model(vocab=len(tiny.tokenizer()))
adapted = get_peft_model(model, LoraConfig(r=4, lora_alpha=8, target_modules=["q_proj", "v_proj"], init_lora_weights=False))
adapted.peft_config["default"].base_model_name_or_path = str(base)
adapted.save_pretrained(out / "adapter")
tiny.tokenizer().save_pretrained(out / "adapter")
state = WorkerState()
ids = torch.tensor([[4, 10, 11, 3, 5]])
state.load({"path": str(base), "device": "cpu", "dtype": "float32"})
plain = state.model(input_ids=ids).logits[0, -1]
state.load({"path": str(out / "adapter"), "device": "cpu", "dtype": "float32"})
mine = state.model(input_ids=ids).logits[0, -1]
with torch.no_grad():
    expected = adapted.merge_and_unload()(input_ids=ids).logits[0, -1]
print(json.dumps({"kind": type(state.model).__name__, "differs": float((mine - plain).abs().max()),
                  "matches": float((mine - expected).abs().max())}))
'''


def test_the_worker_chats_with_the_adapter_in_the_training_python(tmp_path):
    python = _training_python()
    if python is None:
        pytest.skip("no training Python with torch, transformers and peft")
    script = tmp_path / "adapter_chat.py"
    script.write_text(SCRIPT)
    done = subprocess.run([python, str(script), str(ROOT), str(tmp_path)], capture_output=True, text=True,
                          timeout=300,
                          env={**os.environ, "OMP_NUM_THREADS": "2", "CUDA_VISIBLE_DEVICES": "", "HF_HUB_OFFLINE": "1"})
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["kind"] == "LlamaForCausalLM"                          # merged: a plain model again
    assert result["differs"] > 1e-4 and result["matches"] < 1e-4         # the adapter's answers, not the base's
