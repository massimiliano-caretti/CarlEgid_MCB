"""
The real HF Trainer path of the fine-tuning worker (scripts/training/lora_worker.py through train_lora.py --worker)
on a tiny local model on the CPU: the plain path and the chunked loss give the same losses step for step, packed
rows train, a search trial is pruned, selective recomputation keeps the numbers. The helpers that need no torch are
tested everywhere; the runs need torch + transformers + peft (the training Python) and are skipped elsewhere.
"""

from __future__ import annotations

import importlib
import json
import subprocess
import sys

import pytest

from tests.support.script_folders import add_script_folders

SCRIPTS = add_script_folders("training")
worker = importlib.import_module("lora_worker")


class Encoding(dict):
    """What apply_chat_template(tokenize=True) returns in transformers 5 (a BatchEncoding)."""


class FakeTokenizer:
    def apply_chat_template(self, messages, tools=None, tokenize=True, add_generation_prompt=False):
        ids = []
        for message in messages:
            ids += [1 if message["role"] == "user" else 2] + [ord(c) for c in message["content"]] + [0]
        if add_generation_prompt:
            ids += [2]
        return Encoding(input_ids=ids, attention_mask=[1] * len(ids))


def test_encode_reads_a_batch_encoding_and_masks_the_assistant_only():
    items = worker.encode([{"messages": [{"role": "user", "content": "ab"}, {"role": "assistant", "content": "cd"}]}],
                          FakeTokenizer(), 64)
    assert items[0]["input_ids"] == [1, 97, 98, 0, 2, 99, 100, 0]
    assert items[0]["labels"] == [-100, -100, -100, -100, -100, 99, 100, 0]


def test_allocator_and_argument_options():
    environ = {"PYTORCH_ALLOC_CONF": "owner:choice"}
    plan = {"alloc_env": {"PYTORCH_ALLOC_CONF": "expandable_segments:True", "OTHER": "1"}}
    assert worker.allocator_settings(plan, environ) == {"OTHER": "1"} and environ["PYTORCH_ALLOC_CONF"] == "owner:choice"
    assert worker.allocator_settings({}, environ) == {}
    new = worker.argument_options({"optim": "paged_adamw_8bit", "liger": True, "chunked_loss": True},
                                  {"use_liger_kernel", "train_sampling_strategy", "prediction_loss_only"}, True)
    assert new == {"warmup_steps": 0.05, "optim": "paged_adamw_8bit", "use_liger_kernel": True,
                   "train_sampling_strategy": "group_by_length", "prediction_loss_only": True}
    old = worker.argument_options({}, {"warmup_ratio", "group_by_length"}, True)
    assert old == {"warmup_ratio": 0.05, "group_by_length": True}
    items, size = worker.batches([{"input_ids": [1] * 5, "labels": [1] * 5}] * 4, {"seq_len": 8, "batch_size": 2}, True)
    assert size == 1 and sorted(len(item["examples"]) for item in items) == [1, 3]     # 16-token bins of 5-token rows


def run(tmp_path, name, extra, search=None):
    from tests.support import tiny_causal_lm as tiny

    base = tmp_path / "model"
    if not base.is_dir():
        tiny.model_folder(base)
        tiny.write_dataset(tmp_path / "data")
    run_dir = tmp_path / name
    run_dir.mkdir()
    plan = {"method": "lora", "device": "cpu", "dtype": "fp32", "seq_len": 64, "batch_size": 2, "grad_accum": 2,
            "lora_rank": 4, "lora_alpha": 8, "epochs": 2, "learning_rate": 1e-3, **extra}
    job = {"plan": plan, "base_model": str(base), "data_dir": str(tmp_path / "data"), "out_dir": str(run_dir),
           "seed": 3, "limits": {"keep_checkpoints": 1, "checkpoint_steps": 100}, "search": search}
    (run_dir / "plan.json").write_text(json.dumps(job))
    done = subprocess.run([sys.executable, str(SCRIPTS / "training" / "train_lora.py"), "--worker",
                           str(run_dir / "plan.json")], capture_output=True, text=True, timeout=300)
    progress = json.loads((run_dir / "progress.json").read_text())
    curve = [json.loads(line)["eval_loss"] for line in (run_dir / "metrics" / "eval_curve.jsonl").read_text().splitlines()]
    return done, progress, curve


@pytest.fixture()
def training_python():
    for name in ("torch", "transformers", "peft", "tokenizers"):
        pytest.importorskip(name)


def test_chunked_loss_and_selective_recompute_train_exactly_like_the_plain_path(tmp_path, training_python):
    done, plain, plain_curve = run(tmp_path, "plain", {})
    assert done.returncode == 0, done.stderr[-2000:]
    assert plain["step"] == 6 and plain["options"]["chunked_loss"] is False
    assert (tmp_path / "plain" / "adapter" / "adapter_config.json").is_file()
    done, own, own_curve = run(tmp_path, "own", {"backend": "carlegid", "chunked_loss": True})
    assert done.returncode == 0, done.stderr[-2000:]
    assert own["options"]["chunked_loss"] is True
    assert abs(own["loss"] - plain["loss"]) <= 1e-5 and len(own_curve) == len(plain_curve) == 2
    assert all(abs(a - b) <= 1e-5 for a, b in zip(own_curve, plain_curve))
    done, kept, kept_curve = run(tmp_path, "kept", {"recompute": "auto", "full_layers": 1})
    assert done.returncode == 0 and kept["full_layers"] == 1 and kept_curve == plain_curve


def test_a_diverging_run_skips_its_nan_steps_then_stops_with_the_reason(tmp_path, training_python):
    done, progress, _ = run(tmp_path, "diverge", {"learning_rate": 1e30})
    assert progress["exit"]["reason"].startswith("training diverged"), (progress, done.stderr[-2000:])
    assert progress["nonfinite_steps"] == 3 and progress["step"] < 6
    assert "NaN or infinite gradients" in done.stdout


def test_packed_rows_train_and_a_bad_trial_is_pruned(tmp_path, training_python):
    done, packed, curve = run(tmp_path, "packed", {"backend": "carlegid", "chunked_loss": True, "packing": True},
                              search={"best_curve": [0.001, 0.001], "margin": 0.02})
    assert packed["options"]["packing"] is True
    assert done.returncode == 3 and packed["exit"]["reason"] == "pruned by the hyperparameter search"
    assert len(curve) == 1 and not (tmp_path / "packed" / "adapter").exists()
