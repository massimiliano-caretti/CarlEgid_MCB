"""
FEAT-15: image runs of a transformer denoiser (Flux, SD3) and video runs (Wan 2.1), each off until its GPU run
(mlresearch.training_image_transformer, mlresearch.training_video). Pure: the pipeline folders are read (family,
media, resolution, text encoders, the scheduler's shift), the clips folder and its refusals, the plan (refused while
the switch is off; 16 bits when they fit, NF4 when they do not and bitsandbytes is there, refused without it; the T5
on the CPU when it is larger than the card; a video's frames and side lowered to fit), the switches, the Training
page's pipeline list, the frame count and the shift. With a training Python (skipped otherwise), through the real
worker on tiny Flux, SD3 and Wan pipelines built from configurations (nothing downloaded): the flow loss of the
examples falls, the adapter is written for diffusers and ComfyUI, the before / after samples (a GIF for a clip) exist.
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.science.mlresearch.training.kinds import image_data, image_plan
from tests.unit.domains.science.mlresearch.training.test_lora_dpo import ROOT, _training_python

sys.path.insert(0, str(ROOT / "scripts" / "training"))
flow = importlib.import_module("image_flow")


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def _flow_folder(folder: Path, name: str, transformer: dict, vae: dict, scheduler: dict, encoders=(), mb: int = 2):
    _write(folder / "model_index.json", {"_class_name": name})
    _write(folder / "transformer" / "config.json", transformer)
    _write(folder / "vae" / "config.json", vae)
    _write(folder / "scheduler" / "scheduler_config.json", scheduler)
    (folder / "transformer" / "diffusion_pytorch_model.safetensors").write_bytes(b"0" * (mb * 1024 * 1024))
    for encoder in encoders:
        (folder / encoder).mkdir(parents=True, exist_ok=True)
        (folder / encoder / "model.safetensors").write_bytes(b"0" * (1024 * 1024))
    return folder


def test_flux_sd3_and_wan_folders_are_read(tmp_path):
    flux = image_data.read_pipeline(_flow_folder(
        tmp_path / "flux", "FluxPipeline", {"guidance_embeds": True}, {"block_out_channels": [128, 256, 512, 512]},
        {"shift": 3.0, "use_dynamic_shifting": True}, ("text_encoder", "text_encoder_2")))
    assert (flux["family"], flux["media"], flux["denoiser"], flux["resolution"], flux["prediction"]) == \
        ("flux", "image", "transformer", 1024, "flow")
    assert flux["guidance"] and flux["dynamic_shift"] and flux["text_mb"] == 2.0 and flux["params_m"] == 1.0
    sd3 = image_data.read_pipeline(_flow_folder(tmp_path / "sd3", "StableDiffusion3Pipeline", {"sample_size": 64},
                                                {"block_out_channels": [1, 2, 3, 4]}, {"shift": 3.0}))
    assert (sd3["family"], sd3["resolution"], sd3["shift"], sd3["dynamic_shift"]) == ("sd3", 512, 3.0, False)
    wan = image_data.read_pipeline(_flow_folder(tmp_path / "wan", "WanPipeline", {"num_layers": 30},
                                                {"temperal_downsample": [False, True, True]}, {"flow_shift": 3.0}))
    assert (wan["family"], wan["media"], wan["resolution"], wan["frames"], wan["latent_scale"],
            wan["temporal_scale"], wan["shift"]) == ("wan", "video", 480, 81, 8, 4, 3.0)
    _write(tmp_path / "sana" / "model_index.json", {"_class_name": "SanaPipeline"})
    with pytest.raises(ValueError, match="only Stable Diffusion"):
        image_data.read_pipeline(tmp_path / "sana")


def test_a_clips_folder_is_read_for_a_video_model(tmp_path):
    from PIL import Image

    clips = tmp_path / "clips"
    clips.mkdir()
    frames = [Image.new("RGB", (24, 16), (index * 40, 0, 0)) for index in range(3)]
    frames[0].save(clips / "a.gif", save_all=True, append_images=frames[1:])
    (clips / "b.mp4").write_bytes(b"\x00")
    Image.new("RGB", (8, 8)).save(clips / "still.png")
    (clips / "caption.txt").write_text("sks style")
    rows, problems = image_data.rows(clips, "video")
    assert [path.name for path, _ in rows] == ["a.gif", "b.mp4"] and not problems     # the PNG is not a clip
    facts = image_data.facts(clips, "video")
    assert (facts["images"], facts["largest"]) == (2, 24)                          # a GIF's size is read
    (clips / "metadata.jsonl").write_text(json.dumps({"file_name": "still.png", "text": "x"}))
    assert "not a clip" in image_data.rows(clips, "video")[1][0]
    assert image_data.facts(tmp_path / "none", "video")["problems"]


def _gpu(free_mb: int) -> dict:
    return {"accelerator": "cuda", "gpus": [{"name": "GPU", "free_mb": free_mb, "bf16": True}]}


PACKAGES = {name: "1" for name in (*image_plan.REQUIRED, *image_plan.OPTIONAL)}
DATA = {"images": 12, "captions": 12, "problems": []}
FLUX = {"family": "flux", "media": "image", "denoiser": "transformer", "params_m": 11900, "latent_scale": 8,
        "resolution": 1024, "prediction": "flow", "text_mb": 9500, "text_tokens": 512, "guidance": True}
SD3 = {**FLUX, "family": "sd3", "params_m": 2030, "text_mb": 9800, "text_tokens": 256, "guidance": False}
WAN = {**FLUX, "family": "wan", "media": "video", "params_m": 1300, "resolution": 480, "frames": 81,
       "temporal_scale": 4, "text_mb": 10600, "guidance": False}
ON = image_plan.BASE_FAMILIES + ("flux", "sd3", "zimage", "wan", "wan22")


def test_the_switches_keep_flux_sd3_and_video_off():
    ml = SimpleNamespace(training_image_transformer=False, training_video=False)
    assert image_plan.allowed_families(ml) == ("sd", "sdxl")
    assert image_plan.allowed_families(SimpleNamespace(training_image_transformer=True,
                                                       training_video=True)) == ON
    off = image_plan.plan(FLUX, DATA, _gpu(7600), "/py", PACKAGES)
    assert not off["ok"] and "mlresearch.training_image_transformer" in off["reason"]
    assert "mlresearch.training_video" in image_plan.plan(WAN, DATA, _gpu(7600), "/py", PACKAGES)["reason"]
    from engine.core.settings import MlResearchSettings

    defaults = MlResearchSettings()
    assert not defaults.training_image_transformer and not defaults.training_video


def test_the_plan_of_a_transformer_fits_16_bits_or_nf4():
    sd3 = image_plan.plan(SD3, DATA, _gpu(7600), "/py", PACKAGES, allowed=ON)
    assert sd3["ok"] and sd3["quantize"] == "" and sd3["denoiser"] == "transformer" and sd3["text_device"] == "cpu"
    assert sd3["text_tokens"] == 256 and any("on the CPU" in note for note in sd3["notes"])
    assert "not enough VRAM" in image_plan.plan(FLUX, DATA, _gpu(7600), "/py", PACKAGES, allowed=ON)["reason"]
    flux = image_plan.plan(FLUX, DATA, _gpu(12000), "/py", PACKAGES, allowed=ON)     # 12B: NF4 from 12 GB
    assert flux["ok"] and flux["quantize"] == "nf4" and flux["estimated_mb"] <= flux["budget_mb"]
    assert any("NF4" in note for note in flux["notes"]) and flux["guidance"]
    without = image_plan.plan(FLUX, DATA, _gpu(12000), "/py", {name: "1" for name in image_plan.REQUIRED}, allowed=ON)
    assert not without["ok"] and "bitsandbytes" in without["reason"]
    big = image_plan.plan(FLUX, DATA, _gpu(40000), "/py", PACKAGES, allowed=ON)
    assert big["quantize"] == "" and big["text_device"] == "gpu" and big["resolution"] == 1024
    mps = image_plan.plan(FLUX, DATA, {"accelerator": "mps", "gpus": [{"free_mb": 7600}]}, "/py", PACKAGES,
                          allowed=ON)
    assert not mps["ok"] and "not enough VRAM" in mps["reason"]          # NF4 is bitsandbytes on NVIDIA only


def test_the_plan_of_a_video_lowers_frames_then_side():
    wan = image_plan.plan(WAN, DATA, _gpu(7600), "/py", PACKAGES, allowed=ON)
    assert wan["ok"] and wan["media"] == "video" and wan["batch_size"] == 1
    assert wan["frames"] in image_plan.FRAMES and (wan["frames"] - 1) % 4 == 0
    assert wan["resolution"] >= image_plan.VIDEO_MIN_SIDE and any("square clips" in n for n in wan["notes"])
    small = image_plan.plan(WAN, DATA, _gpu(4500), "/py", PACKAGES, allowed=ON)
    assert small["ok"] and (small["frames"] < wan["frames"] or small["resolution"] < wan["resolution"])
    assert image_plan.tokens(WAN, 480, 33) == 30 * 30 * 9
    assert "no captioned clip" in image_plan.plan(WAN, {"images": 0, "problems": []}, _gpu(7600), "/py", PACKAGES,
                                                  allowed=ON)["reason"]


def test_the_page_lists_a_transformer_pipeline_only_with_its_switch(isolated_settings, tmp_path):
    from engine.domains.science.mlresearch.training.kinds import kind_catalog

    models = Path(isolated_settings.paths.models_dir)
    _flow_folder(models / "flux-dev", "FluxPipeline", {"num_layers": 19}, {"block_out_channels": [1, 2, 3, 4]}, {})
    _flow_folder(models / "wan-1.3b", "WanPipeline", {"num_layers": 30}, {}, {})
    isolated_settings.mlresearch.training_image_transformer = False      # both on by default since 2026-12-19
    isolated_settings.mlresearch.training_video = False
    assert kind_catalog.pipelines(isolated_settings) == []
    isolated_settings.mlresearch.training_image_transformer = True
    assert [row["family"] for row in kind_catalog.pipelines(isolated_settings)] == ["flux"]
    isolated_settings.mlresearch.training_video = True
    assert sorted(row["media"] for row in kind_catalog.pipelines(isolated_settings)) == ["image", "video"]


def test_frames_and_the_shift():
    assert [flow.frame_count(n, 17) for n in (40, 17, 16, 9, 1)] == [17, 17, 13, 9, 1]
    assert flow.shifted(0.5, 3.0, False) == pytest.approx(0.75) and flow.shifted(0.5, 3.0, True) == 0.5
    assert flow.shifted(0.2, 1.0, False) == 0.2


WORKER = r'''
import json, subprocess, sys
from pathlib import Path
root, out, family = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path[:0] = [str(root)]
from tests.support import tiny_diffusion as tiny
from engine.domains.science.mlresearch.training.kinds import image_data
base = tiny.flow_pipeline_folder(out / "base", family)
video = family == "wan"
data = tiny.clip_folder(out / "data") if video else tiny.image_folder(out / "data")
model = image_data.read_pipeline(base)
run_dir = out / "run"; run_dir.mkdir()
plan = {"kind": "image", "family": family, "device": "cpu", "dtype": "fp32", "resolution": 32,
        "batch_size": 1 if video else 2, "epochs": 20, "lora_rank": 4, "lora_alpha": 4, "learning_rate": 2e-3,
        "total_steps": 60, "prediction": "flow", "denoiser": "transformer", "media": model["media"],
        "frames": 5 if video else 1, "text_tokens": 16, "guidance": model["guidance"], "shift": model["shift"],
        "dynamic_shift": model["dynamic_shift"], "quantize": "", "text_device": "cpu"}
job = {"kind": "image", "plan": plan, "base_model": str(base), "data_dir": str(data), "out_dir": str(run_dir),
       "seed": 3, "limits": {"keep_checkpoints": 1, "checkpoint_steps": 30, "disk_margin_mb": 0}, "name": "tiny"}
(run_dir / "plan.json").write_text(json.dumps(job))
done = subprocess.run([sys.executable, str(root / "scripts/training/train_kinds.py"), "--worker",
                       str(run_dir / "plan.json")], capture_output=True, text=True, timeout=900)
summary = json.loads((run_dir / "metrics/image.json").read_text()) if (run_dir / "metrics/image.json").is_file() else {}
keys = []
if summary.get("files"):
    from safetensors import safe_open
    with safe_open(summary["files"]["comfyui"], "pt") as handle:
        keys = list(handle.keys())
history = (run_dir / "metrics/history.jsonl").read_text().splitlines() if summary else []
print(json.dumps({"code": done.returncode, "err": done.stderr[-2000:], "summary": summary, "keys": keys[:2],
                  "history": len(history)}))
'''


@pytest.mark.parametrize("family", ["flux", "sd3", "wan"])
def test_the_real_worker_trains_a_transformer_adapter(tmp_path, family):
    python = _training_python()
    if python is None:
        pytest.skip("no training Python with torch, transformers and peft")
    if subprocess.run([python, "-c", "import diffusers"], capture_output=True).returncode:
        pytest.skip("no diffusers in the training Python")
    script = tmp_path / "flow_worker_check.py"
    script.write_text(WORKER)
    done = subprocess.run([python, str(script), str(ROOT), str(tmp_path), family], capture_output=True, text=True,
                          timeout=1200, env={**os.environ, "CUDA_VISIBLE_DEVICES": "", "HF_HUB_OFFLINE": "1",
                                             "OMP_NUM_THREADS": "1"})
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["code"] == 0, result["err"]
    summary = result["summary"]
    assert summary["prediction"] == "flow" and summary["probe_loss"]["after"] < summary["probe_loss"]["before"]
    assert result["keys"][0].startswith("transformer.") and Path(summary["files"]["diffusers"]).is_file()
    assert result["history"] == summary["steps"]                          # every step's loss for the chart
    made = summary["samples"]
    assert Path(made["before"]).is_file() and Path(made["after"]).is_file(), made
    assert made["after"].endswith(".gif" if family == "wan" else ".png")
