"""
FEAT-15: image / video bases kept as single files (the ComfyUI layout): Z-Image ("zimage") and Wan 2.2 TI2V-5B
("wan22"); FLUX 3 Image Klein refused with its reason. Pure: the safetensors / GGUF headers are read without a weight
(single_file.py); header-only fakes with the real models' tensor names and shapes give the configurations diffusers
and transformers need (media_local.py), the Wan 2.2 VAE names map to diffusers', the plan (fp8 storage for Z-Image,
the GGUF kept for Wan 2.2, the text encoder on the CPU, the 8 GB figures), the Training page's listing. With a training
Python (skipped otherwise): the dequantisation of ComfyUI's fp8 / NVFP4 tensors, and the real worker on tiny
single-file bases (original tensor names, quantised text encoders, a Q8_0 GGUF): the loss falls, the adapter is
written, no sample is attempted.
"""

from __future__ import annotations

import json
import os
import struct
import subprocess
from pathlib import Path

import pytest

from engine.domains.science.mlresearch.training.kinds import (image_data, image_plan, kind_catalog, media_local,
                                                              single_file)
from tests.unit.domains.science.mlresearch.training.test_lora_dpo import ROOT, _training_python


# --------------------------------------------------------------------------- #
# Header-only fakes (the shapes of the real files; no data)
# --------------------------------------------------------------------------- #

def _safetensors(path: Path, tensors: dict, metadata: dict | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    head = {name: {"dtype": dtype, "shape": list(shape), "data_offsets": [0, 0]} for name, (dtype, shape) in
            tensors.items()}
    if metadata:
        head["__metadata__"] = metadata
    raw = json.dumps(head).encode()
    path.write_bytes(struct.pack("<Q", len(raw)) + raw)
    return path


def _gguf_string(text: str) -> bytes:
    raw = text.encode()
    return struct.pack("<Q", len(raw)) + raw


def _gguf(path: Path, tensors: dict, metadata: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    kinds = {"F32": 0, "F16": 1, "Q8_0": 8}
    body = b"GGUF" + struct.pack("<IQQ", 3, len(tensors), len(metadata))
    for key, value in metadata.items():
        body += _gguf_string(key) + (struct.pack("<I", 8) + _gguf_string(value) if isinstance(value, str)
                                     else struct.pack("<II", 4, value))
    for name, (dtype, shape) in tensors.items():
        body += _gguf_string(name) + struct.pack("<I", len(shape)) + b"".join(
            struct.pack("<Q", size) for size in reversed(shape)) + struct.pack("<IQ", kinds[dtype], 0)
    path.write_bytes(body)
    return path


def _zimage_tensors(layers: int = 30, refiners: int = 2, dim: int = 3840, cap: int = 2560) -> dict:
    found = {"x_embedder.weight": ("BF16", (dim, 64)), "x_embedder.bias": ("BF16", (dim,)),
             "cap_embedder.0.weight": ("BF16", (cap,)), "cap_embedder.1.weight": ("BF16", (dim, cap)),
             "final_layer.linear.weight": ("BF16", (64, dim)), "t_embedder.mlp.0.weight": ("BF16", (256, 1024))}
    for prefix, count in (("layers", layers), ("noise_refiner", refiners), ("context_refiner", refiners)):
        for index in range(count):
            stem = f"{prefix}.{index}"
            found.update({f"{stem}.attention.qkv.weight": ("BF16", (3 * dim, dim)),
                          f"{stem}.attention.out.weight": ("BF16", (dim, dim)),
                          f"{stem}.attention.q_norm.weight": ("BF16", (128,)),
                          f"{stem}.feed_forward.w1.weight": ("BF16", (10240, dim)),
                          f"{stem}.feed_forward.w2.weight": ("BF16", (dim, 10240)),
                          f"{stem}.feed_forward.w3.weight": ("BF16", (10240, dim))})
    return found


def _qwen_tensors() -> dict:
    found = {"model.embed_tokens.weight": ("BF16", (151936, 2560)), "model.norm.weight": ("BF16", (2560,))}
    for index in range(36):
        stem = f"model.layers.{index}"
        found.update({f"{stem}.self_attn.q_norm.weight": ("BF16", (128,)),
                      f"{stem}.self_attn.q_proj.weight": ("F8_E4M3", (4096, 2560)),
                      f"{stem}.self_attn.q_proj.weight_scale": ("F32", ()),
                      f"{stem}.self_attn.q_proj.comfy_quant": ("U8", (27,)),
                      f"{stem}.self_attn.k_proj.weight": ("F8_E4M3", (1024, 2560)),
                      f"{stem}.mlp.gate_proj.weight": ("F8_E4M3", (9728, 2560))})
    found.update({"model.layers.1.self_attn.k_proj.weight": ("U8", (1024, 1280)),          # NVFP4: two a byte
                  "model.layers.1.self_attn.k_proj.weight_scale": ("F8_E4M3", (1024, 160)),
                  "model.layers.1.self_attn.k_proj.weight_scale_2": ("F32", ())})
    return found


def _zimage_folder(root: Path, tokenizer: bool = True, vae: bool = True) -> Path:
    split = root / "split_files"
    _safetensors(split / "diffusion_models" / "z_image_turbo_bf16.safetensors", _zimage_tensors())
    _safetensors(split / "text_encoders" / "qwen_3_4b_fp8_mixed.safetensors", _qwen_tensors())
    if vae:
        channels = (128, 256, 512, 512)
        _safetensors(split / "vae" / "ae.safetensors", {
            **{f"encoder.down.{level}.block.0.conv1.weight": ("F32", (size, size, 3, 3))
               for level, size in enumerate(channels)}, "encoder.conv_out.weight": ("F32", (32, 512, 3, 3))})
    if tokenizer:
        (root / "tokenizer").mkdir(parents=True)
        (root / "tokenizer" / "tokenizer.json").write_text("{}")
        (root / "tokenizer" / "tokenizer_config.json").write_text(json.dumps({"chat_template": "{% if enable_thinking "
                                                                                              "%}{% endif %}"}))
    return root


def _wan22_folder(root: Path) -> Path:
    tensors = {"patch_embedding.weight": ("F32", (3072, 48, 1, 2, 2)), "head.head.weight": ("F16", (192, 3072)),
               "head.modulation": ("F16", (1, 2, 3072)), "text_embedding.0.weight": ("F16", (3072, 4096)),
               "time_embedding.0.weight": ("F16", (3072, 256))}
    for index in range(30):
        tensors.update({f"blocks.{index}.ffn.0.weight": ("Q8_0", (14336, 3072)),
                        f"blocks.{index}.self_attn.q.weight": ("Q8_0", (3072, 3072)),
                        f"blocks.{index}.norm3.weight": ("F16", (3072,))})
    _gguf(root / "Wan2.2-TI2V-5B-Q8_0.gguf", tensors, {"general.architecture": "wan", "general.file_type": 7})
    text = {"shared.weight": ("F16", (256384, 4096)), "spiece_model": ("U8", (4548313,)),
            "scaled_fp8": ("F8_E4M3", (0,))}
    for index in range(24):
        stem = f"encoder.block.{index}.layer"
        text.update({f"{stem}.0.SelfAttention.relative_attention_bias.weight": ("F16", (32, 64)),
                     f"{stem}.0.SelfAttention.q.weight": ("F8_E4M3", (4096, 4096)),
                     f"{stem}.0.SelfAttention.q.scale_weight": ("F32", ()),
                     f"{stem}.1.DenseReluDense.wi_0.weight": ("F8_E4M3", (10240, 4096))})
    split = root / "split_files"
    _safetensors(split / "text_encoders" / "umt5_xxl_fp8_e4m3fn_scaled.safetensors", text)
    _safetensors(split / "vae" / "wan2.2_vae.safetensors", {
        "encoder.conv1.weight": ("F16", (160, 12, 3, 3, 3)), "conv2.weight": ("F16", (48, 48, 1, 1, 1)),
        "encoder.downsamples.0.downsamples.0.residual.0.gamma": ("F16", (160, 1, 1, 1)),
        "decoder.head.2.weight": ("F16", (12, 256, 3, 3, 3))})
    return root


# --------------------------------------------------------------------------- #
# Headers, families, configurations
# --------------------------------------------------------------------------- #

def test_headers_are_read_without_a_weight(tmp_path):
    path = _safetensors(tmp_path / "a.safetensors", {"w": ("BF16", (2, 3))}, {"format": "pt"})
    assert single_file.header(path) == ({"w": ("BF16", (2, 3))}, {"format": "pt"})
    gguf = _gguf(tmp_path / "b.gguf", {"blocks.0.q.weight": ("Q8_0", (64, 32))}, {"general.architecture": "wan",
                                                                                  "general.file_type": 7})
    tensors, metadata = single_file.header(gguf)
    assert tensors == {"blocks.0.q.weight": ("Q8_0", (64, 32))}            # back in PyTorch's order
    assert metadata == {"general.architecture": "wan", "general.file_type": 7}
    (tmp_path / "c.gguf").write_bytes(b"NOPE")
    with pytest.raises(ValueError):
        single_file.header(tmp_path / "c.gguf")


def test_a_zimage_folder_gives_its_configurations(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    found = image_data.read_pipeline(_zimage_folder(tmp_path / "Z-Image-Turbo"))
    assert (found["family"], found["media"], found["denoiser"], found["resolution"], found["latent_scale"]) == \
        ("zimage", "image", "transformer", 1024, 8)
    configs = found["local"]["configs"]
    assert configs["transformer"] == {"_class_name": "ZImageTransformer2DModel", "all_patch_size": [2],
                                      "all_f_patch_size": [1], "in_channels": 16, "dim": 3840, "n_layers": 30,
                                      "n_refiner_layers": 2, "n_heads": 30, "n_kv_heads": 30, "cap_feat_dim": 2560}
    assert configs["vae"]["block_out_channels"] == [128, 256, 512, 512] and configs["vae"]["latent_channels"] == 16
    assert (configs["vae"]["scaling_factor"], configs["vae"]["shift_factor"]) == (0.3611, 0.1159)
    text = configs["text_encoder"]
    assert (text["hidden_size"], text["num_hidden_layers"], text["num_attention_heads"], text["num_key_value_heads"],
            text["intermediate_size"], text["vocab_size"]) == (2560, 36, 32, 8, 9728, 151936)
    assert found["local"]["tokenizer"].endswith("tokenizer") and found["local"]["format"] == "safetensors"
    assert 5900 < found["params_m"] < 6200 and found["local"]["block_mb"] > 300 and found["shift"] == 3.0


def test_a_wan22_folder_gives_its_configurations(tmp_path):
    found = image_data.read_pipeline(_wan22_folder(tmp_path / "Wan2.2-TI2V-5B"))
    assert (found["family"], found["media"], found["latent_scale"], found["frames"], found["resolution"]) == \
        ("wan22", "video", 16, 121, 704)
    transformer = found["local"]["configs"]["transformer"]
    assert (transformer["in_channels"], transformer["out_channels"], transformer["num_attention_heads"],
            transformer["ffn_dim"], transformer["text_dim"], transformer["num_layers"], transformer["patch_size"],
            transformer["cross_attn_norm"]) == (48, 48, 24, 14336, 4096, 30, [1, 2, 2], True)
    vae = found["local"]["configs"]["vae"]
    assert (vae["z_dim"], vae["base_dim"], vae["decoder_base_dim"], vae["patch_size"], vae["is_residual"],
            vae["scale_factor_spatial"], len(vae["latents_mean"]), len(vae["latents_std"])) == \
        (48, 160, 256, 2, True, 16, 48, 48)
    text = found["local"]["configs"]["text_encoder"]
    assert (text["d_model"], text["num_heads"], text["d_kv"], text["d_ff"], text["num_layers"],
            text["relative_attention_num_buckets"]) == (4096, 64, 64, 10240, 24, 32)
    assert found["local"]["format"] == "gguf" and found["local"]["tokenizer"] == ""


def test_klein_wan21_and_missing_parts_are_refused_by_name(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    klein = tmp_path / "FLUX-3-Image-Klein"
    _gguf(klein / "diffusion_models" / "flux-3-image-klein-Q8_0.gguf",
          {"txt_in.weight": ("Q8_0", (3072, 20480)), "content_mode_blocks.image.0.q_proj.weight": ("Q8_0", (3072, 3072))},
          {"general.architecture": "flux", "model": "f3-image-small"})
    with pytest.raises(ValueError, match="AutoencoderKLFlux2"):
        image_data.read_pipeline(klein)
    wan21 = tmp_path / "wan21"
    _safetensors(wan21 / "diffusion_models" / "wan.safetensors", {"patch_embedding.weight": ("BF16", (1536, 16, 1, 2, 2)),
                                                                   "head.head.weight": ("BF16", (64, 1536))})
    with pytest.raises(ValueError, match="diffusers folder"):
        image_data.read_pipeline(wan21)
    with pytest.raises(ValueError, match="no vae"):
        image_data.read_pipeline(_zimage_folder(tmp_path / "novae", vae=False))
    with pytest.raises(ValueError, match="Qwen3 tokenizer"):
        image_data.read_pipeline(_zimage_folder(tmp_path / "notok", tokenizer=False))
    with pytest.raises(ValueError, match="model_index.json missing"):
        image_data.read_pipeline(tmp_path / "missing")


def test_a_qwen3_tokenizer_beside_the_model_is_found(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    _zimage_folder(tmp_path / "models" / "Z-Image-Turbo", tokenizer=False)
    for name in ("Qwen3.5-4B", "Qwen3-Embedding-0.6B"):              # Qwen3.5: another vocabulary, never taken
        (tmp_path / "models" / name).mkdir()
        (tmp_path / "models" / name / "tokenizer.json").write_text("{}")
        (tmp_path / "models" / name / "tokenizer_config.json").write_text("{}")
        (tmp_path / "models" / name / "chat_template.jinja").write_text("{% if enable_thinking %}{% endif %}")
    found = image_data.read_pipeline(tmp_path / "models" / "Z-Image-Turbo")
    assert Path(found["local"]["tokenizer"]).name == "Qwen3-Embedding-0.6B"


def test_the_wan22_vae_names_map_to_diffusers():
    key = media_local.wan22_vae_key
    assert key("conv1.weight") == "quant_conv.weight" and key("conv2.bias") == "post_quant_conv.bias"
    assert key("encoder.conv1.weight") == "encoder.conv_in.weight"
    assert key("decoder.head.0.gamma") == "decoder.norm_out.gamma" and key("encoder.head.2.bias") == "encoder.conv_out.bias"
    assert key("encoder.middle.1.to_qkv.weight") == "encoder.mid_block.attentions.0.to_qkv.weight"
    assert key("decoder.middle.2.residual.6.weight") == "decoder.mid_block.resnets.1.conv2.weight"
    assert key("encoder.downsamples.1.downsamples.0.shortcut.weight") == \
        "encoder.down_blocks.1.resnets.0.conv_shortcut.weight"
    assert key("encoder.downsamples.2.downsamples.2.time_conv.bias") == "encoder.down_blocks.2.downsampler.time_conv.bias"
    assert key("decoder.upsamples.0.upsamples.3.resample.1.weight") == "decoder.up_blocks.0.upsampler.resample.1.weight"
    assert key("decoder.upsamples.3.upsamples.2.residual.3.gamma") == "decoder.up_blocks.3.resnets.2.norm2.gamma"


def test_the_training_page_lists_a_single_file_base():
    names = {"split_files", "README.md"}
    assert kind_catalog._is_pipeline(Path("/m/Z-Image-Turbo"), names)
    assert not kind_catalog._is_pipeline(Path("/m/Z-Image-Turbo/split_files"), {"diffusion_models", "vae"})
    assert kind_catalog._is_pipeline(Path("/m/Klein"), {"diffusion_models", "vae", "text_encoders"})
    assert not kind_catalog._is_pipeline(Path("/m/x"), {"model_index.json", "scheduler"})


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

def _gpu(free: int) -> dict:
    return {"accelerator": "cuda", "gpus": [{"name": "RTX 3070 Laptop", "free_mb": free, "total_mb": 8192,
                                              "compute_capability": 8.6}]}


PACKAGES = {name: "1" for name in (*image_plan.REQUIRED, "gguf", "sentencepiece")}
DATA = {"images": 6, "captions": 1, "problems": []}


def test_the_plan_of_zimage_stores_fp8_and_says_why_8_gb_is_short(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    model = image_data.read_pipeline(_zimage_folder(tmp_path / "Z-Image-Turbo"))
    allowed = image_plan.allowed_families(type("ML", (), {"training_image_transformer": True})())
    assert "zimage" in allowed and "wan22" not in allowed
    refused = image_plan.plan(model, DATA, _gpu(7600), "/py", PACKAGES, rank=4, allowed=allowed)
    assert not refused["ok"] and "not enough VRAM" in refused["reason"] and "6840 MB usable" in refused["reason"]
    roomy = image_plan.plan(model, DATA, _gpu(9000), "/py", PACKAGES, rank=4, allowed=allowed)
    assert roomy["ok"] and roomy["quantize"] == "fp8" and roomy["text_device"] == "cpu", roomy["reason"]
    assert any("fp8" in note for note in roomy["notes"]) and any("distilled" in note for note in roomy["notes"])
    assert image_plan.weights_mb(model, "fp8") == pytest.approx(model["params_m"] * 1e6 / image_plan.MB)
    assert not image_plan.plan(model, DATA, _gpu(9000), "/py", PACKAGES, rank=4)["ok"]       # switch off


def test_the_plan_of_wan22_keeps_the_gguf_within_8_gb(tmp_path):
    model = image_data.read_pipeline(_wan22_folder(tmp_path / "Wan2.2-TI2V-5B"))
    assert image_plan.quantize_modes(model, "cuda") == ("gguf",)
    found = image_plan.plan(model, {"images": 2, "captions": 1, "problems": []}, _gpu(7600), "/py", PACKAGES,
                            allowed=("wan22",))
    assert found["ok"] and found["quantize"] == "gguf" and found["media"] == "video", found["reason"]
    assert found["frames"] in image_plan.FRAMES and found["estimated_mb"] <= found["budget_mb"]
    assert image_plan.weights_mb(model, "gguf") == model["local"]["file_mb"]
    missing = image_plan.plan(model, {"images": 2, "captions": 1, "problems": []}, _gpu(7600), "/py",
                              {name: "1" for name in image_plan.REQUIRED}, allowed=("wan22",))
    assert "gguf" in missing["reason"] and "sentencepiece" in missing["reason"]


# --------------------------------------------------------------------------- #
# In the training Python: dequantisation and the real worker on tiny single files
# --------------------------------------------------------------------------- #

DEQUANT = r'''
import json, sys
sys.path[:0] = [sys.argv[1], sys.argv[1] + "/scripts/training"]
import torch
import image_local
from tests.support import tiny_media_local as tiny
from engine.domains.science.mlresearch.training.kinds import media_local
torch.manual_seed(0)
blocked = torch.arange(32 * 8, dtype=torch.float32).view(32, 8)
roundtrip = bool(torch.equal(image_local.unblock_scales(tiny.to_blocked(blocked), 32, 8), blocked))
weight = torch.randn(64, 64)
packed, block, scale = tiny.nvfp4(weight)
back = image_local.nvfp4(packed, block, scale, torch)
nvfp4_error = float((back - weight).norm() / weight.norm())
q, s = tiny.fp8(weight)
state = {"a.weight": q, "a.weight_scale": s, "a.comfy_quant": torch.zeros(3, dtype=torch.uint8),
         "b.weight": packed, "b.weight_scale": block, "b.weight_scale_2": scale, "c.weight": q, "c.scale_weight": s,
         "spiece_model": torch.zeros(4, dtype=torch.uint8), "d.bias": torch.ones(2, dtype=torch.float16)}
out = image_local.dequantize(state, torch, torch.bfloat16)
fp8_error = float((out["a.weight"].float() - weight).norm() / weight.norm())
from diffusers import AutoencoderKLWan
vae = AutoencoderKLWan(base_dim=16, decoder_base_dim=16, z_dim=48, is_residual=True, in_channels=12, out_channels=12,
                       patch_size=2, scale_factor_spatial=16)
names = list(vae.state_dict())
mapped = all(media_local.wan22_vae_key(tiny.wan22_vae_original(name)) == name for name in names)
print(json.dumps({"roundtrip": roundtrip, "nvfp4": nvfp4_error, "fp8": fp8_error, "keys": sorted(out),
                  "dtypes": sorted({str(v.dtype) for v in out.values()}), "vae_names": mapped, "vae_count": len(names)}))
'''

WORKER = r'''
import json, subprocess, sys
from pathlib import Path
root, out, family = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path[:0] = [str(root)]
from tests.support import tiny_diffusion, tiny_media_local as tiny
from engine.domains.science.mlresearch.training.kinds import image_data
base = tiny.zimage_folder(out / "base") if family == "zimage" else tiny.wan22_folder(out / "base")
video = family == "wan22"
data = tiny_diffusion.clip_folder(out / "data") if video else tiny_diffusion.image_folder(out / "data")
model = image_data.read_pipeline(base)
run_dir = out / "run"; run_dir.mkdir()
plan = {"kind": "image", "family": family, "device": "cpu", "dtype": "fp32", "resolution": 64 if video else 32,
        "batch_size": 1 if video else 2, "epochs": 20, "lora_rank": 4, "lora_alpha": 4, "learning_rate": 2e-3,
        "total_steps": 60, "prediction": "flow", "denoiser": "transformer", "media": model["media"],
        "frames": 5 if video else 1, "text_tokens": 16, "guidance": False, "shift": model["shift"],
        "dynamic_shift": False, "quantize": "gguf" if video else "fp8", "text_device": "cpu"}
job = {"kind": "image", "plan": plan, "base_model": str(base), "data_dir": str(data), "out_dir": str(run_dir),
       "seed": 3, "limits": {"keep_checkpoints": 1, "checkpoint_steps": 30, "disk_margin_mb": 0}, "name": "tiny"}
(run_dir / "plan.json").write_text(json.dumps(job))
done = subprocess.run([sys.executable, str(root / "scripts/training/train_kinds.py"), "--worker",
                       str(run_dir / "plan.json")], capture_output=True, text=True, timeout=900)
summary = json.loads((run_dir / "metrics/image.json").read_text()) if (run_dir / "metrics/image.json").is_file() else {}
keys = []
if summary.get("files"):
    from safetensors import safe_open
    with safe_open(summary["files"]["diffusers"], "pt") as handle:
        keys = sorted(handle.keys())
print(json.dumps({"code": done.returncode, "err": done.stderr[-2000:], "summary": summary, "keys": keys,
                  "family": model["family"]}))
'''


def _media_python() -> str:
    python = _training_python()
    if python is None:
        pytest.skip("no training Python with torch, transformers and peft")
    probe = subprocess.run([python, "-c", "import diffusers, gguf, sentencepiece, safetensors"], capture_output=True)
    if probe.returncode:
        pytest.skip("no diffusers / gguf / sentencepiece in the training Python")
    return python


def test_comfyui_quantised_tensors_are_dequantised(tmp_path):
    python = _media_python()
    script = tmp_path / "dequant_check.py"
    script.write_text(DEQUANT)
    done = subprocess.run([python, str(script), str(ROOT)], capture_output=True, text=True, timeout=600,
                          env={**os.environ, "OMP_NUM_THREADS": "2", "CUDA_VISIBLE_DEVICES": ""})
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["roundtrip"] and result["vae_names"] and result["vae_count"] > 100
    assert result["fp8"] < 0.05 and result["nvfp4"] < 0.2                # 3-bit mantissa / 4-bit codes
    assert result["keys"] == ["a.weight", "b.weight", "c.weight", "d.bias"] and result["dtypes"] == ["torch.bfloat16"]


@pytest.mark.parametrize("family", ["zimage", "wan22"])
def test_the_real_worker_trains_a_single_file_base(tmp_path, family):
    python = _media_python()
    script = tmp_path / "local_worker_check.py"
    script.write_text(WORKER)
    done = subprocess.run([python, str(script), str(ROOT), str(tmp_path), family], capture_output=True, text=True,
                          timeout=1200, env={**os.environ, "CUDA_VISIBLE_DEVICES": "", "HF_HUB_OFFLINE": "1",
                                             "OMP_NUM_THREADS": "1", "HOME": str(tmp_path)})
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["code"] == 0, result["err"]
    assert result["family"] == family
    summary = result["summary"]
    assert summary["probe_loss"]["after"] < summary["probe_loss"]["before"]
    assert result["keys"] and all(key.startswith("transformer.") and "lora_" in key for key in result["keys"])
    assert any(".to_q." in key for key in result["keys"]) and "skipped" in summary["samples"]
    assert Path(summary["files"]["comfyui"]).is_file()
