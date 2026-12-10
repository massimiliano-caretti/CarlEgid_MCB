"""
FEAT-15: the image kind of run, a LoRA of a Stable Diffusion / SDXL UNet for a style or a subject
(training/kinds/image_data.py, image_plan.py, adoption.image_export, scripts/training/image_worker.py). Pure: the
pipeline folder is read (SD, SDXL; Flux / SD3 and the others refused by name), the three caption forms and their
refusals (no caption, a file outside the folder), the plan (the model's resolution when it fits, a lower one when
not, refused without a GPU or with too little memory, the steps from the images), the export (planned, or copied
into CarlEgid's own LoRA folder and never over a file). With a training Python (skipped otherwise), on a tiny SD
pipeline built from configurations, through the real worker: the denoising loss of the examples falls, the adapter
is written for diffusers and in the kohya format ComfyUI reads, the before / after samples exist.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.science.mlresearch.training.kinds import adoption, image_data, image_plan
from tests.unit.domains.science.mlresearch.training.test_lora_dpo import ROOT, _training_python


def _pipeline(folder: Path, name: str = "StableDiffusionPipeline", sample: int = 64) -> Path:
    for part, config in (("unet", {"sample_size": sample, "cross_attention_dim": 768}),
                         ("vae", {"block_out_channels": [128, 256, 512, 512]}),
                         ("scheduler", {"prediction_type": "epsilon"})):
        (folder / part).mkdir(parents=True, exist_ok=True)
        (folder / part / ("scheduler_config.json" if part == "scheduler" else "config.json")).write_text(json.dumps(config))
    (folder / "unet" / "diffusion_pytorch_model.safetensors").write_bytes(b"0" * (2 * 1024 * 1024))
    (folder / "model_index.json").write_text(json.dumps({"_class_name": name}))
    return folder


def test_the_pipeline_folder_is_read_and_the_others_refused(tmp_path):
    found = image_data.read_pipeline(_pipeline(tmp_path / "sd15"))
    assert (found["family"], found["resolution"], found["prediction"], found["params_m"]) == ("sd", 512, "epsilon", 1.0)
    assert image_data.read_pipeline(_pipeline(tmp_path / "xl", "StableDiffusionXLPipeline", 128))["resolution"] == 1024
    for name in ("FluxPipeline", "KandinskyPipeline"):           # Flux without transformer/config.json; Kandinsky
        with pytest.raises(ValueError):
            image_data.read_pipeline(_pipeline(tmp_path / name, name))
    with pytest.raises(ValueError):
        image_data.read_pipeline(tmp_path / "missing")


def test_the_three_caption_forms_and_their_refusals(tmp_path):
    from PIL import Image

    own = tmp_path / "own"
    own.mkdir()
    for name in ("a", "b"):
        Image.new("RGB", (8, 8)).save(own / f"{name}.png")
    (own / "a.txt").write_text("a photo of sks dog")
    rows, problems = image_data.rows(own)
    assert [path.name for path, _ in rows] == ["a.png"] and "b.png: no caption" in problems[0]
    (own / "caption.txt").write_text("a photo of sks dog")
    assert [caption for _, caption in image_data.rows(own)[0]] == ["a photo of sks dog"] * 2      # the fallback
    meta = tmp_path / "meta"
    meta.mkdir()
    Image.new("RGB", (8, 8)).save(meta / "x.jpg")
    (meta / "metadata.jsonl").write_text("\n".join(json.dumps(row) for row in (
        {"file_name": "x.jpg", "text": "sks style"}, {"file_name": "../x.jpg", "text": "out"},
        {"file_name": "x.jpg"}, {"file_name": "missing.png", "text": "t"})))
    rows, problems = image_data.rows(meta)
    assert len(rows) == 1 and len(problems) == 3
    facts = image_data.facts(own)
    assert (facts["images"], facts["captions"], facts["problems"], facts["largest"]) == (2, 1, [], 8)


def _gpu(free_mb: int) -> dict:
    return {"accelerator": "cuda", "gpus": [{"name": "GPU", "free_mb": free_mb, "bf16": True}]}


PACKAGES = {name: "1" for name in image_plan.REQUIRED}


def test_the_plan_fits_the_resolution_to_the_memory():
    sd = {"family": "sd", "params_m": 860, "latent_scale": 8, "resolution": 512}
    data = {"images": 12, "captions": 12, "problems": []}
    plan = image_plan.plan(sd, data, _gpu(7600), "/py", PACKAGES)
    assert plan["ok"] and plan["resolution"] == 512 and plan["estimated_mb"] <= plan["budget_mb"]
    assert plan["total_steps"] == plan["epochs"] * -(-12 // plan["batch_size"]) >= image_plan.MIN_STEPS
    xl = image_plan.plan({**sd, "family": "sdxl", "params_m": 2567, "resolution": 1024}, data, _gpu(7600), "/py",
                         PACKAGES)
    assert xl["ok"] and xl["resolution"] < 1024 and any("instead of the model's 1024" in note for note in xl["notes"])
    assert "not enough VRAM" in image_plan.plan(sd, data, _gpu(2000), "/py", PACKAGES)["reason"]
    assert "needs a GPU" in image_plan.plan(sd, data, {"accelerator": None, "gpus": []}, "/py", PACKAGES)["reason"]
    missing = image_plan.plan(sd, data, _gpu(7600), "/py", {"torch": "2"})
    assert not missing["ok"] and "diffusers" in missing["reason"] and missing["install"]
    assert "the examples" in image_plan.plan(sd, {"problems": ["a.png: no caption"]}, _gpu(7600), "/py",
                                             PACKAGES)["reason"]
    assert image_plan.plan(sd, data, _gpu(7600), "/py", PACKAGES, epochs=3)["epochs"] == 3


def test_the_export_plans_and_copies_into_carlegids_own_folder(tmp_path):
    run = tmp_path / "run"
    (run / "lora").mkdir(parents=True)
    comfy = run / "lora" / "cat_comfyui.safetensors"
    comfy.write_bytes(b"x" * 1024)
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=str(tmp_path / "data")))
    with pytest.raises(ValueError, match="no trained adapter yet"):
        adoption.image_export(run, {}, settings)
    (run / "metrics").mkdir()
    (run / "metrics" / "image.json").write_text(json.dumps({"files": {"comfyui": str(comfy), "diffusers": str(
        run / "lora" / "pytorch_lora_weights.safetensors")}, "probe_loss": {"before": 0.5, "after": 0.4}}))
    planned = adoption.export("image", run, {}, settings, None)
    assert not planned["ran"] and planned["target"].endswith("image_loras/cat.safetensors")
    text = adoption.describe(planned)
    assert "0.5000 -> 0.4000" in text and "never writes ComfyUI's folders" in text
    copied = adoption.export("image", run, {"run": True}, settings, None)
    assert copied["ran"] and Path(copied["target"]).read_bytes() == comfy.read_bytes()
    with pytest.raises(ValueError, match="nothing is replaced"):
        adoption.export("image", run, {"run": True}, settings, None)


WORKER = r'''
import json, subprocess, sys
from pathlib import Path
root, out = Path(sys.argv[1]), Path(sys.argv[2])
sys.path[:0] = [str(root)]
from tests.support import tiny_diffusion as tiny
base = tiny.pipeline_folder(out / "base"); data = tiny.image_folder(out / "data")
run_dir = out / "run"; run_dir.mkdir()
plan = {"kind": "image", "family": "sd", "device": "cpu", "dtype": "fp32", "resolution": 32, "batch_size": 2,
        "epochs": 40, "lora_rank": 4, "lora_alpha": 4, "learning_rate": 1e-3, "total_steps": 80, "prediction": "epsilon"}
job = {"kind": "image", "plan": plan, "base_model": str(base), "data_dir": str(data), "out_dir": str(run_dir),
       "seed": 3, "limits": {"keep_checkpoints": 1, "checkpoint_steps": 40, "disk_margin_mb": 0}, "name": "tiny"}
(run_dir / "plan.json").write_text(json.dumps(job))
done = subprocess.run([sys.executable, str(root / "scripts/training/train_kinds.py"), "--worker", str(run_dir / "plan.json")],
                      capture_output=True, text=True, timeout=900)
from safetensors import safe_open
summary = json.loads((run_dir / "metrics/image.json").read_text()) if (run_dir / "metrics/image.json").is_file() else {}
keys = []
if summary.get("files"):
    with safe_open(summary["files"]["comfyui"], "pt") as handle:
        keys = list(handle.keys())
print(json.dumps({"code": done.returncode, "err": done.stderr[-2000:], "summary": summary, "keys": keys[:4],
                  "checkpoints": sorted(p.name for p in (run_dir / "checkpoints").iterdir())}))
'''


def test_the_real_worker_trains_an_image_adapter(tmp_path):
    python = _training_python()
    if python is None:
        pytest.skip("no training Python with torch, transformers and peft")
    probe = subprocess.run([python, "-c", "import diffusers"], capture_output=True)
    if probe.returncode:
        pytest.skip("no diffusers in the training Python")
    script = tmp_path / "image_worker_check.py"
    script.write_text(WORKER)
    # One CPU thread (like test_lora_ddp): torch's default of one per core spins against the other tests' processes;
    # 131 s idle, past the worker's 900 s timeout at load 60, 36 s with one thread at the same load
    done = subprocess.run([python, str(script), str(ROOT), str(tmp_path)], capture_output=True, text=True, timeout=1200,
                          env={**os.environ, "CUDA_VISIBLE_DEVICES": "", "HF_HUB_OFFLINE": "1", "OMP_NUM_THREADS": "1"})
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["code"] == 0, result["err"]
    summary = result["summary"]
    assert summary["steps"] == 80 and summary["probe_loss"]["after"] < summary["probe_loss"]["before"]
    assert Path(summary["files"]["diffusers"]).is_file() and result["keys"][0].startswith("lora_unet_")
    assert Path(summary["samples"]["before"]).is_file() and Path(summary["samples"]["after"]).is_file()
    assert result["checkpoints"] == ["checkpoint-80"]                     # keep_checkpoints 1


def test_train_kinds_knows_the_image_worker():
    sys.path.insert(0, str(ROOT / "scripts" / "training"))
    import train_kinds

    assert train_kinds.WORKERS["image"] == "image_worker"
