"""
FEAT-11: GRPO's answers through a vLLM server or llama-server instead of transformers' generate
(scripts/training/grpo_rollout.py, mlresearch.training_grpo_rollout, off until its GPU run). With fakes, no server and
no GPU: the setting's names, the planner's choice (a full fine-tuning keeps transformers) and the plan.json record
that keeps it, the requests (token ids in and out, neutral samplers, greedy for the evaluation), the parsing of both
servers' answers (an answer that ended on its own gets its end token), the sync of the adapter only when the trained
weights changed (vLLM: a new adapter name per version, the old one unloaded), the fallback to transformers when the
backend is missing or fails, and the ports. With a training Python (skipped otherwise): a fake server's answers go
through grpo_loss on a tiny model, the adapter is saved again only after an optimizer step.
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders
from tests.unit.domains.science.mlresearch.training.test_lora_dpo import ROOT, _training_python

add_script_folders("training")
rollout = importlib.import_module("grpo_rollout")
grpo = importlib.import_module("lora_grpo")


@pytest.fixture(autouse=True)
def _fresh():
    rollout._ACTIVE.clear()
    yield
    rollout._ACTIVE.clear()


def test_the_setting_names_and_the_planners_choice():
    assert [rollout.normalise(value) for value in (False, None, "", "transformers", "off", "vllm", "VLLM",
                                                   "llama-server", "llama_server", "llamacpp", "sglang")] == \
        ["off", "off", "off", "off", "off", "vllm", "vllm", "llama_server", "llama_server", "llama_server", "off"]
    assert rollout.plan_choice("off", False) == ("off", "")
    backend, note = rollout.plan_choice("vllm", False)
    assert backend == "vllm" and "vLLM" in note and "not measured" in note
    assert rollout.plan_choice("llama_server", True)[0] == "off"           # a full fine-tuning: transformers
    plan = grpo.adjust_plan({"batch_size": 8, "seq_len": 512}, rollout="vllm")
    assert (plan["grpo_rollout"], plan["grpo_max_new"]) == ("vllm", 256) and plan["grpo_rollout_note"]
    assert grpo.adjust_plan({"batch_size": 8, "seq_len": 512})["grpo_rollout"] == "off"
    assert grpo.max_new({"seq_len": 4096}) == grpo.MAX_NEW_TOKENS and grpo.max_new({"grpo_max_new": 7}) == 7


def test_the_settings_reach_the_plan_and_its_record():
    import lora_backends
    import lora_fit

    for value, expected in ((False, "off"), ("vllm", "vllm"), ("llama-server", "llama_server"), ("x", "off")):
        settings = SimpleNamespace(mlresearch=SimpleNamespace(training_grpo_rollout=value))
        assert lora_backends.options_of(settings).grpo_rollout == expected
    assert lora_backends.options_of(SimpleNamespace(mlresearch=None)).grpo_rollout == "off"
    from engine.core.settings import MlResearchSettings

    assert MlResearchSettings().training_grpo_rollout == "off"

    @dataclass
    class Plan:
        ok: bool = True
        reason: str = ""
        method: str = "lora"
        backend: str = "peft"
        lora_alpha: int = 32
        learning_rate: float = 2e-4
        optim: str = ""
        batch_size: int = 4
        grad_accum: int = 4
        packing: bool = True
        chunked_loss: bool = True
        seq_len: int = 1024
        notes: list = None

    plan = Plan(notes=[])
    lora_fit.apply(plan, {"objective": "grpo"}, SimpleNamespace(packages={"peft": "0.22"}),
                   SimpleNamespace(accelerator="cuda"), None, options=SimpleNamespace(grpo_rollout="vllm"))
    record = lora_fit.plan_record(plan)
    assert record["grpo_rollout"] == "vllm" and record["grpo_max_new"] == 512 and record["grpo_generations"] == 4
    assert "grpo_rollout_note" not in record and any("vLLM server" in note for note in plan.notes)
    json.dumps(record)                                                       # what plan.json keeps


def test_the_requests_and_the_answers():
    body = rollout.vllm_request("policy-3", [5, 6], 4, 32, [3, 9], True, 11)
    assert (body["model"], body["prompt"], body["n"], body["max_tokens"], body["temperature"]) == \
        ("policy-3", [5, 6], 4, 32, 1.0)
    assert body["return_token_ids"] and body["top_p"] == 1.0 and body["top_k"] == -1
    assert body["stop_token_ids"] == [3, 9]
    greedy = rollout.vllm_request("policy-3", [5], 4, 32, [3], False, 11)
    assert (greedy["n"], greedy["temperature"]) == (1, 0.0)
    llama = rollout.llama_request([5, 6], 32, True, 7)
    assert llama["return_tokens"] and llama["top_k"] == 0 and llama["min_p"] == 0.0 and llama["repeat_penalty"] == 1.0
    assert rollout.llama_request([5], 8, False, 7)["temperature"] == 0.0
    answers = rollout.parse_vllm({"choices": [{"index": 1, "token_ids": [8], "finish_reason": "length"},
                                              {"index": 0, "token_ids": [7, 3], "finish_reason": "stop"}]}, 2)
    assert answers == [([7, 3], True), ([8], False)]
    with pytest.raises(ValueError, match="token_ids"):
        rollout.parse_vllm({"choices": [{"index": 0, "text": "x"}]}, 1)
    with pytest.raises(ValueError, match="1 of 2"):
        rollout.parse_vllm({"choices": [{"index": 0, "token_ids": []}]}, 2)
    assert rollout.parse_llama({"tokens": [4, 5], "stop_type": "eos"}) == ([4, 5], True)
    assert rollout.parse_llama({"tokens": [4], "stopped_eos": False, "stop_type": "limit"}) == ([4], False)
    with pytest.raises(ValueError):
        rollout.parse_llama({"content": "x"})
    assert rollout.completions([([7], True), ([8, 9, 10], False), ([4, 3], True)], [3], 0, 3) == \
        [[7, 3, 0], [8, 9, 10], [4, 3, 0]]                                  # the end token where it ended


class FakeTensor:
    def __init__(self, rows, dtype="long", device="cpu"):
        self.rows, self.dtype, self.device = rows, dtype, device

    def tolist(self):
        return self.rows

    def detach(self):
        return self

    def float(self):
        return self

    def sum(self):
        return sum(self.rows) if isinstance(self.rows, list) else self.rows


class FakeTorch:
    @staticmethod
    def tensor(rows, dtype=None, device=None):
        return FakeTensor(rows, dtype, device)

    @staticmethod
    def cat(parts, dim=1):
        return FakeTensor([a + b for a, b in zip(parts[0].rows, parts[1].rows)])

    @staticmethod
    def stack(values):
        return FakeTensor(list(values))


class FakeModel:
    def __init__(self):
        self.weights = [FakeTensor([1.0, 2.0])]
        self.weights[0].requires_grad = True
        self.generated = 0

    def parameters(self):
        return self.weights

    def generate(self, **kwargs):
        self.generated += 1
        return FakeTensor([row + [99] for row in kwargs["input_ids"].rows])


class FakeBackend:
    name = "fake"

    def __init__(self, fail_at: int = 0):
        self.loads, self.samples, self.closed, self.fail_at = [], [], False, fail_at

    def load(self, model, version):
        self.loads.append(version)

    def sample(self, prompt, group, max_new, eos, sampling, seed):
        self.samples.append((prompt, group, sampling, seed))
        if self.fail_at and len(self.samples) >= self.fail_at:
            raise ConnectionError("refused")
        return [([20 + index, 3], True) if index % 2 else ([30 + index], False) for index in range(group)]

    def close(self):
        self.closed = True


TOKENIZER = SimpleNamespace(pad_token_id=0)
PLAN = {"grpo_generations": 2, "seed": 1}


def _generate(server, model, training=True):
    ids = FakeTensor([[0, 5, 6], [0, 5, 6], [7, 8, 9], [7, 8, 9]] if training else [[0, 5, 6], [7, 8, 9]])
    mask = FakeTensor([[0, 1, 1], [0, 1, 1], [1, 1, 1], [1, 1, 1]] if training else [[0, 1, 1], [1, 1, 1]])
    return server.generate(model, ids, mask, PLAN, training, TOKENIZER, {3}, FakeTorch, 4).rows


def test_a_server_answers_on_the_adapter_of_this_step():
    backend, model, notes = FakeBackend(), FakeModel(), []
    server = rollout.ServerRollout(backend, log=notes.append)
    rows = _generate(server, model)
    assert backend.samples[0][:3] == ([5, 6], 2, True) and backend.samples[1][:3] == ([7, 8, 9], 2, True)
    assert rows[0] == [0, 5, 6, 30, 0] and rows[1] == [0, 5, 6, 21, 3]     # left padding kept, answers padded
    assert backend.loads == [1] and len({sample[3] for sample in backend.samples}) == 2
    _generate(server, model)
    assert backend.loads == [1]                                             # unchanged weights: no new sync
    model.weights[0].rows = [1.0, 2.5]                                      # an optimizer step
    _generate(server, model, training=False)
    assert backend.loads == [1, 2] and backend.samples[-1][1:3] == (1, False)   # greedy: one answer per prompt
    assert model.generated == 0 and not notes


def test_a_failing_server_falls_back_to_transformers_once():
    backend, model, notes = FakeBackend(fail_at=2), FakeModel(), []
    server = rollout.ServerRollout(backend, log=notes.append)
    rows = _generate(server, model)
    assert rows[0][-1] == 99 and model.generated == 1 and backend.closed     # transformers wrote them
    _generate(server, model)
    assert model.generated == 2 and len(backend.samples) == 2 and len(notes) == 1 and "ConnectionError" in notes[0]


def test_the_rollout_of_a_plan(tmp_path):
    notes = []
    assert isinstance(rollout.rollout_of({}), rollout.TransformersRollout)
    plan = {"grpo_rollout": "vllm", "grpo_rollout_dir": str(tmp_path), "grpo_base": str(tmp_path)}

    def missing(_plan):
        raise FileNotFoundError("no vLLM environment")

    chosen = rollout.rollout_of(plan, notes.append, {"vllm": missing})
    assert isinstance(chosen, rollout.TransformersRollout) and "unavailable" in notes[-1]
    assert rollout.rollout_of(plan, notes.append, {"vllm": missing}) is chosen       # once per run
    rollout._ACTIVE.clear()
    made = rollout.rollout_of(plan, notes.append, {"vllm": lambda _plan: FakeBackend()})
    assert isinstance(made, rollout.ServerRollout)
    rollout._ACTIVE.clear()
    full = rollout.rollout_of({**plan, "method": "full"}, notes.append, {"vllm": lambda _plan: FakeBackend()})
    assert isinstance(full, rollout.TransformersRollout) and "full fine-tuning" in notes[-1]
    rollout._ACTIVE.clear()
    assert isinstance(rollout.rollout_of({"grpo_rollout": "llama_server"}, notes.append),
                      rollout.TransformersRollout) and "run's folder" in notes[-1]


def test_the_vllm_protocol_and_the_llama_protocol(tmp_path):
    posts = []

    def post(url, body):
        posts.append((url.rsplit("/", 1)[-1], body))
        if url.endswith("/completions"):
            return {"choices": [{"index": 0, "token_ids": [4, 3], "finish_reason": "stop"}]}
        if url.endswith("/completion"):
            return {"tokens": [6], "stop_type": "limit"}
        return {}

    saved = []
    model = SimpleNamespace(save_pretrained=lambda path: (saved.append(path), Path(path).mkdir(parents=True)))
    plan = {"grpo_rollout_dir": str(tmp_path), "grpo_generations": 2}
    vllm = rollout.VllmBackend(plan, post=post, start=False)
    (tmp_path / "v1.gguf").write_bytes(b"x")                                 # llama-server's copy of a version
    for version in (1, 2, 3):
        vllm.load(model, version)
    names = [(kind, body["lora_name"]) for kind, body in posts]
    assert names[:3] == [("load_lora_adapter", "policy-1"), ("load_lora_adapter", "policy-2"),
                         ("unload_lora_adapter", "policy-1")]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["v2", "v3"]          # only the newest kept
    assert vllm.sample([5], 1, 8, [3], False, 0) == [([4, 3], True)] and posts[-1][1]["model"] == "policy-3"
    llama = rollout.LlamaBackend(plan, post=post, start=False)
    assert llama.sample([5], 2, 8, [3], True, 10) == [([6], False), ([6], False)]
    assert sorted(body["seed"] for kind, body in posts if kind == "completion") == [10, 11]


def test_ports_avoid_carlegids_own():
    assert rollout.free_port() not in range(8770, 8780)


SCRIPT = r'''
import json, sys
sys.path[:0] = [sys.argv[1], sys.argv[2]]
from pathlib import Path
import torch
from peft import LoraConfig, get_peft_model
from tests.support import tiny_causal_lm as tiny
import grpo_rollout, lora_grpo
torch.manual_seed(0)
tokenizer = tiny.tokenizer()
model = get_peft_model(tiny.model(), LoraConfig(r=4, lora_alpha=8, target_modules=["q_proj", "v_proj"],
                                               lora_dropout=0.0))
ok = tokenizer.convert_tokens_to_ids("ok")
saved = []

class Fake:
    name = "fake"
    def load(self, model, version):
        target = Path(sys.argv[3]) / f"v{version}"
        model.save_pretrained(str(target)); saved.append((target / "adapter_config.json").is_file())
    def sample(self, prompt, group, max_new, eos, sampling, seed):
        return [([ok, tokenizer.eos_token_id], True) if index % 2 else ([5, 6, 7], False) for index in range(group)]
    def close(self):
        pass

plan = {"grpo_generations": 4, "grpo_max_new": 3, "grpo_beta": 0.04, "grpo_rollout": "vllm",
        "grpo_rollout_dir": sys.argv[3], "grpo_base": sys.argv[3]}
grpo_rollout.rollout_of(plan, print, {"vllm": lambda _plan: Fake()})
items = lora_grpo.encode_prompts([{"prompt": "run tests", "reward": {"kind": "contains", "all": ["ok"]}}] * 2,
                                 tokenizer, 64, 3)
inputs = lora_grpo.collate_prompts(items, tokenizer.pad_token_id, torch)
optimizer = torch.optim.Adam([p for p in model.parameters() if p.requires_grad], lr=1e-2)
model.train()
loss, metrics = lora_grpo.grpo_loss(model, inputs, tokenizer, plan, torch)
optimizer.zero_grad(); loss.backward(); optimizer.step()
lora_grpo.grpo_loss(model, inputs, tokenizer, plan, torch)
lora_grpo.grpo_loss(model, inputs, tokenizer, plan, torch)
print(json.dumps({"loss": float(loss), "reward": metrics["grpo/reward"], "server": metrics.get("grpo/server_answers"),
                  "saved": saved}))
'''


def test_server_answers_go_through_grpo_loss_in_the_training_python(tmp_path):
    python = _training_python()
    if python is None:
        pytest.skip("no training Python with torch, transformers and peft")
    script = tmp_path / "rollout_check.py"
    script.write_text(SCRIPT)
    done = subprocess.run([python, str(script), str(ROOT / "scripts" / "training"), str(ROOT), str(tmp_path / "r")],
                          capture_output=True, text=True, timeout=600,
                          env={**os.environ, "OMP_NUM_THREADS": "2", "CUDA_VISIBLE_DEVICES": ""})
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["reward"] == 0.5 and result["server"] == 1.0 and result["loss"] == result["loss"]   # finite
    assert result["saved"] == [True, True]                     # synced at the start and after the one step only
