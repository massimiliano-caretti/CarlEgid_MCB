"""
FEAT-15: what an image (or video) run reads (the standard library only: the training Python imports this module too).

The base: a local diffusers folder (model_index.json), one of the FAMILIES:
  sd, sdxl     Stable Diffusion 1.x / 2.x (a UNet, one CLIP text encoder), SDXL (a UNet, two text encoders)
  flux, sd3    FLUX.1 and Stable Diffusion 3 / 3.5: a transformer denoiser trained by flow matching
               (scripts/training/image_flow.py), text encoders CLIP + T5 (Flux) or two CLIPs + T5 (SD3); off until
               their GPU run (mlresearch.training_image_transformer)
  wan          Wan 2.1 text-to-video (WanPipeline: a 3D transformer, flow matching, one UMT5 encoder, a causal 3D
               VAE): the video side of FEAT-15, off until its GPU run (mlresearch.training_video). Chosen over
               CogVideoX, LTX-Video and HunyuanVideo: its 1.3B model trains in 16 bits within 8 GB on short clips,
               it shares the flow-matching objective of Flux / SD3 (one training path), and ComfyUI loads its LoRAs
Other pipelines (Sana, PixArt, Kandinsky...) are refused by name. A folder without model_index.json may hold a base
as single files (the ComfyUI layout, media_local.py): Z-Image ("zimage", an image transformer, with Flux / SD3's
switch) and Wan 2.2 TI2V-5B ("wan22", video, with Wan's switch); FLUX 3 Image Klein is refused with its reason.

The examples: a folder of images (clips for a video model: .mp4, .webm, .mov, .mkv, .gif), each with its caption, in
one of three forms (the first that applies):
  metadata.jsonl      {"file_name": "a.png", "text": "a photo of sks dog on a sofa"} per line
  <image>.txt         beside each image (clip), its caption
  caption.txt         one caption for every file of the folder (a subject: "a photo of sks dog")
An example without a caption is refused by name; the files are inside the folder (nothing is downloaded).

  read_pipeline(folder)   {"family", "media", "params_m", "resolution", "prediction", "denoiser", "text_encoders",
                          "text_mb", ...}; ValueError
  rows(folder, media)     [(image or clip path, caption)] in a stable order
  facts(folder, media)    {"images", "captions", "problems", "largest"} for the plan
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.training.kinds import media_local

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
VIDEO_SUFFIXES = (".mp4", ".webm", ".mov", ".mkv", ".gif")
METADATA, COMMON = "metadata.jsonl", "caption.txt"
FAMILIES = {"StableDiffusionPipeline": "sd", "StableDiffusionXLPipeline": "sdxl", "FluxPipeline": "flux",
            "StableDiffusion3Pipeline": "sd3", "WanPipeline": "wan"}
UNET_FAMILIES, TRANSFORMER_FAMILIES, VIDEO_FAMILIES = ("sd", "sdxl"), ("flux", "sd3", "zimage"), ("wan", "wan22")
NATIVE = {"flux": 1024, "sd3": 1024, "wan": 480}        # the side of the square crops (Wan 2.1: 480p)
NATIVE_FRAMES = 81                                       # Wan 2.1's clips: 81 frames (4k + 1) at 16 fps
TEXT_TOKENS = {"flux": 512, "sd3": 256, "wan": 512}     # the T5 tokens of a caption
MAX_PROBLEMS = 5
MAX_IMAGES = 5000


def _json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _weights_mb(folder: Path) -> float:
    total = 0
    for pattern in ("*.safetensors", "*.bin"):
        total += sum(path.stat().st_size for path in folder.glob(pattern) if path.is_file())
    return total / (1024 * 1024)


def media_of(family: str) -> str:
    return "video" if family in VIDEO_FAMILIES else "image"


def suffixes(media: str) -> tuple[str, ...]:
    return VIDEO_SUFFIXES if media == "video" else IMAGE_SUFFIXES


def _flow_pipeline(folder: Path, name: str, family: str) -> dict[str, Any]:
    """A transformer denoiser (Flux, SD3, Wan) trained by flow matching."""
    transformer = _json(folder / "transformer" / "config.json")
    if not transformer:
        raise ValueError(f"{folder}: transformer/config.json missing")
    vae = _json(folder / "vae" / "config.json")
    scheduler = _json(folder / "scheduler" / "scheduler_config.json")
    if family == "wan":
        downsample = vae.get("temperal_downsample") or [False, True, True]
        scale = int(vae.get("scale_factor_spatial") or 2 ** len(downsample))
        temporal = int(vae.get("scale_factor_temporal") or 2 ** sum(bool(item) for item in downsample))
    else:
        scale, temporal = 2 ** (len(vae.get("block_out_channels") or [1, 2, 3, 4]) - 1), 1
    sample = int(transformer.get("sample_size") or 0)
    encoders = [name for name in ("text_encoder", "text_encoder_2", "text_encoder_3") if (folder / name).is_dir()]
    params_m = _weights_mb(folder / "transformer") / 2 if (folder / "transformer").is_dir() else 0.0
    return {"path": str(folder), "family": family, "pipeline": name, "media": media_of(family),
            "params_m": round(params_m, 1), "resolution": sample * scale if family == "sd3" and sample
            else NATIVE[family], "latent_scale": scale, "temporal_scale": temporal,
            "frames": NATIVE_FRAMES if family == "wan" else 1, "prediction": "flow", "denoiser": "transformer",
            "text_encoders": encoders, "text_mb": round(sum(_weights_mb(folder / item) for item in encoders), 1),
            "text_tokens": TEXT_TOKENS[family], "guidance": bool(transformer.get("guidance_embeds")),
            "shift": float(scheduler.get("shift") or scheduler.get("flow_shift") or 1.0),
            "dynamic_shift": bool(scheduler.get("use_dynamic_shifting"))}


def read_pipeline(folder: str | Path) -> dict[str, Any]:
    """The base pipeline's facts; ValueError when it is not a pipeline trained here."""
    folder = Path(folder)
    index = _json(folder / "model_index.json")
    name = str(index.get("_class_name") or "")
    if not index:
        return media_local.read_local(folder)                     # single files, or a ValueError that says why
    family = FAMILIES.get(name)
    if family is None:
        raise ValueError(f"{name or 'this pipeline'}: only Stable Diffusion 1.x / 2.x, SDXL, Flux, SD3 and Wan "
                         "(video) pipeline folders are trained here")
    if family not in UNET_FAMILIES:
        return _flow_pipeline(folder, name, family)
    unet = _json(folder / "unet" / "config.json")
    if not unet:
        raise ValueError(f"{folder}: unet/config.json missing")
    scheduler = _json(folder / "scheduler" / "scheduler_config.json")
    vae = _json(folder / "vae" / "config.json")
    scale = 2 ** (len(vae.get("block_out_channels") or [1, 2, 3, 4]) - 1)
    sample = int(unet.get("sample_size") or (128 if family == "sdxl" else 64))
    params_m = _weights_mb(folder / "unet") / 2 if (folder / "unet").is_dir() else 0.0     # 16-bit weights
    encoders = [name for name in ("text_encoder", "text_encoder_2") if (folder / name).is_dir()]
    return {"path": str(folder), "family": family, "pipeline": name, "media": "image", "params_m": round(params_m, 1),
            "resolution": sample * scale, "latent_scale": scale,
            "prediction": str(scheduler.get("prediction_type") or "epsilon"), "denoiser": "unet",
            "text_encoders": encoders, "cross_attention_dim": unet.get("cross_attention_dim")}


def _inside(folder: Path, name: str, media: str = "image") -> Path:
    root = folder.resolve()
    path = (root / name).resolve()
    if "://" in name or not path.is_relative_to(root):
        raise ValueError(f"{name}: a file inside the examples folder")
    if path.suffix.lower() not in suffixes(media):
        raise ValueError(f"{name}: not {'a clip' if media == 'video' else 'an image'} ({', '.join(suffixes(media))})")
    return path


def rows(folder: str | Path, media: str = "image") -> tuple[list[tuple[Path, str]], list[str]]:
    """([(image or clip, caption)], problems): metadata.jsonl, else a .txt beside each file, else caption.txt."""
    folder = Path(folder)
    found: list[tuple[Path, str]] = []
    problems: list[str] = []
    metadata = folder / METADATA
    if metadata.is_file():
        for number, line in enumerate(metadata.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                path = _inside(folder, str(row.get("file_name") or ""), media)
                caption = str(row.get("text") or row.get("caption") or "").strip()
                if not caption:
                    raise ValueError("no text (caption)")
                if not path.is_file():
                    raise ValueError(f"{path.name}: no such file")
                found.append((path, caption))
            except (ValueError, AttributeError, json.JSONDecodeError) as exc:
                problems.append(f"{METADATA} line {number}: {exc}")
        return found[:MAX_IMAGES], problems
    common = (folder / COMMON).read_text(encoding="utf-8").strip() if (folder / COMMON).is_file() else ""
    for path in sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in suffixes(media)):
        own = path.with_suffix(".txt")
        caption = own.read_text(encoding="utf-8").strip() if own.is_file() else common
        if caption:
            found.append((path, caption))
        else:
            problems.append(f"{path.relative_to(folder)}: no caption ({path.stem}.txt, {COMMON} or {METADATA})")
    return found[:MAX_IMAGES], problems


def facts(folder: str | Path, media: str = "image") -> dict[str, Any]:
    folder = Path(folder)
    if not folder.is_dir():
        return {"images": 0, "captions": 0, "problems": [f"{folder}: no such folder"], "largest": 0}
    found, problems = rows(folder, media)
    largest = 0
    try:
        from PIL import Image
    except ImportError:                                           # sizes unknown: the worker resizes anyway
        Image = None
    if Image is not None:                                         # a clip's size: read for a GIF only (PIL)
        for path, _ in [row for row in found if media == "image" or row[0].suffix.lower() == ".gif"][:200]:
            try:
                with Image.open(path) as image:
                    largest = max(largest, max(image.size))
            except OSError:
                problems.append(f"{path.name}: not a readable image")
    if not found and not problems:
        problems.append(f"no {'clip' if media == 'video' else 'image'} in {folder}")
    return {"images": len(found), "captions": len({caption for _, caption in found}), "problems": problems[:MAX_PROBLEMS],
            "largest": largest}


__all__ = ["COMMON", "FAMILIES", "METADATA", "TRANSFORMER_FAMILIES", "VIDEO_FAMILIES", "facts", "media_of",
           "read_pipeline", "rows", "suffixes"]
