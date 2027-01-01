"""
FEAT-10: vision fine-tuning on image-text pairs (scripts/training/lora_vision.py, on the LoRA path). Pure: a
vision-language folder is recognised by its config, the two data formats become messages with image placeholders,
an image outside the data folder, an address or a non-image is refused, the planner's check names missing files, the
images' tokens are added to the window, the plan of a vision run (no packing, no chunked loss, the Trainer's path;
full fine-tuning and the other objectives refused), the dataset facts count the images. With a training Python
(skipped otherwise), on a tiny LLaVA built from a configuration: the adapter is on the language model only (the
vision tower never changes), and after a few steps the answer depends on the image (red: "fine thanks", blue:
"error fail"), through the real worker too (adapter and processor saved, the validation loss falls).
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders
from tests.unit.domains.science.mlresearch.training.test_lora_dpo import ROOT, _training_python

add_script_folders("training")
vision = importlib.import_module("lora_vision")
trainer = importlib.import_module("train_lora")


def _folder(tmp_path: Path, config: dict) -> Path:
    folder = tmp_path / "model"
    folder.mkdir(exist_ok=True)
    (folder / "config.json").write_text(json.dumps(config))
    return folder


def test_a_vision_model_is_recognised_and_its_image_tokens_estimated(tmp_path):
    assert vision.is_vision_folder(_folder(tmp_path, {"model_type": "llava", "vision_config": {}, "image_seq_length": 576}))
    assert vision.image_tokens(tmp_path / "model") == 576
    _folder(tmp_path, {"model_type": "qwen2_5_vl", "vision_config": {"depth": 32}})
    assert vision.image_tokens(tmp_path / "model") == vision.MAX_IMAGE_TOKENS
    _folder(tmp_path, {"model_type": "x", "vision_config": {"image_size": 224, "patch_size": 14}})
    assert vision.image_tokens(tmp_path / "model") == 257
    assert not vision.is_vision_folder(_folder(tmp_path, {"model_type": "qwen2"}))
    assert not vision.is_vision_folder(tmp_path / "missing")


def test_the_two_formats_and_the_refusals(tmp_path):
    messages, images = vision.messages_of({"image": "a.png", "prompt": "What?", "answer": "A cat."})
    assert images == ["a.png"] and messages[0]["content"] == [{"type": "image"}, {"type": "text", "text": "What?"}]
    messages, images = vision.messages_of({"messages": [
        {"role": "user", "content": [{"type": "image", "image": "x/1.jpg"}, {"type": "image", "path": "x/2.jpg"},
                                     {"type": "text", "text": "compare"}]},
        {"role": "assistant", "content": "the same"}]})
    assert images == ["x/1.jpg", "x/2.jpg"] and messages[1] == {"role": "assistant", "content": "the same"}
    for bad in ({"image": "a.png", "prompt": "p"}, {"messages": [{"role": "user", "content": "hi"}]},
                {"messages": [{"role": "user", "content": [{"type": "audio"}]}, {"role": "assistant", "content": "a"}]},
                {"messages": [{"role": "robot", "content": "x"}]}):
        with pytest.raises(ValueError):
            vision.messages_of(bad)
    for name in ("https://example.org/a.png", "/etc/passwd.png", "../outside.png", "notes.txt", "data:image/png;x"):
        with pytest.raises(ValueError):
            vision.image_path(tmp_path, name)
    assert vision.image_path(tmp_path, "sub/a.PNG") == (tmp_path / "sub" / "a.PNG").resolve()


def test_the_planners_check_and_the_dataset_facts(tmp_path):
    from PIL import Image

    (tmp_path / "images").mkdir()
    Image.new("RGB", (8, 6)).save(tmp_path / "images" / "ok.png")
    rows = [{"image": "images/ok.png", "prompt": "p", "answer": "a"},
            {"image": ["images/ok.png", "images/ok.png"], "prompt": "p", "answer": "a"},
            {"image": "images/missing.png", "prompt": "p", "answer": "a"},
            {"image": "../../x.png", "prompt": "p", "answer": "a"}]
    (tmp_path / "train.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    report = vision.check_data(tmp_path)
    assert report["rows"] == 2 and report["images"] == 3 and len(report["problems"]) == 2
    assert "no such file" in report["problems"][0] and "outside the data folder" in report["problems"][1]
    facts = trainer.dataset_facts(tmp_path)
    assert facts.train == 4 and facts.images == 2
    (tmp_path / "base").mkdir()
    model = _folder(tmp_path / "base", {"model_type": "llava", "vision_config": {}, "image_seq_length": 100})
    grown = vision.with_images(model, facts)
    assert grown.p95_tokens == facts.p95_tokens + 200 and grown.max_tokens == facts.max_tokens + 200


def test_the_plan_of_a_vision_run():
    def plan(method="qlora"):
        return SimpleNamespace(ok=True, reason="", method=method, backend="unsloth", kernels=["x"], packing=True,
                               chunked_loss=True, liger=True, base_dtype="", notes=[])

    chosen = plan()
    vision.adjust(chosen, {})
    assert chosen.ok and chosen.vision and chosen.backend == "carlegid" and chosen.base_dtype == "compute"
    assert (chosen.packing, chosen.chunked_loss, chosen.liger) == (False, False, False)
    for hyper in ({"full_finetune": True}, {"objective": "dpo"}, {"objective": "grpo"}):
        refused = plan()
        vision.adjust(refused, hyper)
        assert not refused.ok and "vision-language" in refused.reason
    assert vision.TARGETS.startswith("^(?!") and "vision_tower" in vision.TARGETS


SCRIPT = r'''
import json, sys
sys.path[:0] = [sys.argv[1], sys.argv[2]]
out = sys.argv[3]
import torch
from tests.support import tiny_causal_lm as tiny
import lora_vision
from pathlib import Path
base = tiny.vision_model_folder(Path(out) / "base")
data = tiny.write_vision_dataset(Path(out) / "data")
plan = {"method": "lora", "device": "cpu", "dtype": "fp32", "lora_rank": 8, "lora_alpha": 16, "vision": True}
model, processor = lora_vision.load({"base_model": str(base), "hyper": {}}, plan, torch)
trained = sorted({name.split(".lora_")[0] for name, p in model.named_parameters() if p.requires_grad})
tower_name = next(name for name, _ in model.named_parameters() if "vision_tower" in name and name.endswith("q_proj.weight"))
tower = dict(model.named_parameters())[tower_name].detach().clone()
rows = [json.loads(line) for line in (data / "train.jsonl").read_text().splitlines()]
items = lora_vision.encode(rows, processor, data, 64)
batch = lora_vision.collate(items, processor, data, 64, torch)
swapped = [{**item, "images": ["images/blue.png" if "red" in item["images"][0] else "images/red.png"]} for item in items]
wrong = lora_vision.collate(swapped, processor, data, 64, torch)
optimizer = torch.optim.Adam([p for p in model.parameters() if p.requires_grad], lr=1e-2)
model.train()
first = float(model(**batch).loss)
for _ in range(80):
    loss = model(**batch).loss
    optimizer.zero_grad(); loss.backward(); optimizer.step()
model.eval()
with torch.no_grad():
    right_loss, wrong_loss = float(model(**batch).loss), float(model(**wrong).loss)
moved = float((dict(model.named_parameters())[tower_name] - tower).abs().max())
print(json.dumps({"trained": trained, "first": first, "right": right_loss, "wrong": wrong_loss, "moved": moved,
                  "labels": int((batch["labels"] != -100).sum()), "keys": sorted(batch)}))
'''


def test_the_answer_learns_the_image_in_the_training_python(tmp_path):
    python = _training_python()
    if python is None:
        pytest.skip("no training Python with torch, transformers and peft")
    script = tmp_path / "vision_check.py"
    script.write_text(SCRIPT)
    done = subprocess.run([python, str(script), str(ROOT / "scripts" / "training"), str(ROOT), str(tmp_path)],
                          capture_output=True, text=True, timeout=600,
                          env={**os.environ, "OMP_NUM_THREADS": "2", "CUDA_VISIBLE_DEVICES": "", "HF_HUB_OFFLINE": "1"})
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["trained"] and all("language_model" in name for name in result["trained"]), result["trained"]
    assert result["moved"] == 0.0                                         # the vision tower never trains
    assert {"input_ids", "attention_mask", "pixel_values", "labels"} <= set(result["keys"])
    assert result["right"] < result["first"] / 2                         # it learned the answers
    assert result["wrong"] > result["right"] * 2, result                 # ... and which image asks for which


WORKER = r'''
import json, subprocess, sys
from pathlib import Path
root, out = Path(sys.argv[1]), Path(sys.argv[2])
sys.path[:0] = [str(root)]
from tests.support import tiny_causal_lm as tiny
base = tiny.vision_model_folder(out / "base"); data = tiny.write_vision_dataset(out / "data")
run_dir = out / "run"; run_dir.mkdir()
plan = {"method": "lora", "device": "cpu", "dtype": "fp32", "seq_len": 64, "batch_size": 2, "grad_accum": 1,
        "vision": True, "lora_rank": 4, "lora_alpha": 8, "epochs": 3, "learning_rate": 5e-3, "backend": "carlegid"}
job = {"plan": plan, "base_model": str(base), "data_dir": str(data), "out_dir": str(run_dir), "seed": 3,
       "limits": {"keep_checkpoints": 1, "checkpoint_steps": 100}}
(run_dir / "plan.json").write_text(json.dumps(job))
done = subprocess.run([sys.executable, str(root / "scripts/training/train_lora.py"), "--worker", str(run_dir / "plan.json")],
                      capture_output=True, text=True, timeout=600)
curve = [json.loads(line)["eval_loss"] for line in (run_dir / "metrics/eval_curve.jsonl").read_text().splitlines()]
print(json.dumps({"code": done.returncode, "err": done.stderr[-1500:], "files": sorted(p.name for p in (run_dir / "adapter").iterdir()),
                  "curve": curve}))
'''


def test_the_real_worker_trains_a_vision_adapter(tmp_path):
    python = _training_python()
    if python is None:
        pytest.skip("no training Python with torch, transformers and peft")
    script = tmp_path / "vision_worker.py"
    script.write_text(WORKER)
    done = subprocess.run([python, str(script), str(ROOT), str(tmp_path)], capture_output=True, text=True, timeout=900,
                          env={**os.environ, "OMP_NUM_THREADS": "2", "CUDA_VISIBLE_DEVICES": "", "HF_HUB_OFFLINE": "1"})
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["code"] == 0, result["err"]
    assert {"adapter_config.json", "adapter_model.safetensors", "processor_config.json"} <= set(result["files"])
    assert len(result["curve"]) == 3 and result["curve"][-1] < result["curve"][0]
