"""
FEAT-15: what an image run reads (the standard library only: the training Python imports this module too).

The base: a local diffusers folder (model_index.json): Stable Diffusion 1.x / 2.x (a UNet, one CLIP text encoder) or
SDXL (a UNet, two text encoders). Flux and SD3 (a transformer denoiser) are named and refused for now.

The examples: a folder of images, each with its caption, in one of three forms (the first that applies):
  metadata.jsonl      {"file_name": "a.png", "text": "a photo of sks dog on a sofa"} per line
  <image>.txt         beside each image, its caption
  caption.txt         one caption for every image of the folder (a subject: "a photo of sks dog")
An image without a caption is refused by name; the images are files inside the folder (nothing is downloaded).

  read_pipeline(folder)   {"family", "params_m", "resolution", "prediction", "denoiser", "text_encoders"}; ValueError
  rows(folder)            [(image path, caption)] in a stable order
  facts(folder)           {"images", "captions", "problems", "largest"} for the plan
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
METADATA, COMMON = "metadata.jsonl", "caption.txt"
FAMILIES = {"StableDiffusionPipeline": "sd", "StableDiffusionXLPipeline": "sdxl"}
TRANSFORMER_PIPELINES = ("FluxPipeline", "StableDiffusion3Pipeline", "SanaPipeline", "PixArtSigmaPipeline")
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


def read_pipeline(folder: str | Path) -> dict[str, Any]:
    """The base pipeline's facts; ValueError when it is not a pipeline trained here."""
    folder = Path(folder)
    index = _json(folder / "model_index.json")
    name = str(index.get("_class_name") or "")
    if not index:
        raise ValueError(f"{folder}: not a diffusers folder (model_index.json missing)")
    if name in TRANSFORMER_PIPELINES:
        raise ValueError(f"{name}: a transformer-denoiser pipeline (Flux, SD3...) is not trained here yet; "
                         "Stable Diffusion 1.x / 2.x and SDXL are")
    family = FAMILIES.get(name)
    if family is None:
        raise ValueError(f"{name or 'this pipeline'}: only StableDiffusionPipeline and StableDiffusionXLPipeline "
                         "folders are trained here")
    unet = _json(folder / "unet" / "config.json")
    if not unet:
        raise ValueError(f"{folder}: unet/config.json missing")
    scheduler = _json(folder / "scheduler" / "scheduler_config.json")
    vae = _json(folder / "vae" / "config.json")
    scale = 2 ** (len(vae.get("block_out_channels") or [1, 2, 3, 4]) - 1)
    sample = int(unet.get("sample_size") or (128 if family == "sdxl" else 64))
    params_m = _weights_mb(folder / "unet") / 2 if (folder / "unet").is_dir() else 0.0     # 16-bit weights
    encoders = [name for name in ("text_encoder", "text_encoder_2") if (folder / name).is_dir()]
    return {"path": str(folder), "family": family, "pipeline": name, "params_m": round(params_m, 1),
            "resolution": sample * scale, "latent_scale": scale,
            "prediction": str(scheduler.get("prediction_type") or "epsilon"), "denoiser": "unet",
            "text_encoders": encoders, "cross_attention_dim": unet.get("cross_attention_dim")}


def _inside(folder: Path, name: str) -> Path:
    root = folder.resolve()
    path = (root / name).resolve()
    if "://" in name or not path.is_relative_to(root):
        raise ValueError(f"{name}: an image file inside the examples folder")
    if path.suffix.lower() not in IMAGE_SUFFIXES:
        raise ValueError(f"{name}: not an image ({', '.join(IMAGE_SUFFIXES)})")
    return path


def rows(folder: str | Path) -> tuple[list[tuple[Path, str]], list[str]]:
    """([(image, caption)], problems): metadata.jsonl, else a .txt beside each image, else caption.txt."""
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
                path = _inside(folder, str(row.get("file_name") or ""))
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
    for path in sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES):
        own = path.with_suffix(".txt")
        caption = own.read_text(encoding="utf-8").strip() if own.is_file() else common
        if caption:
            found.append((path, caption))
        else:
            problems.append(f"{path.relative_to(folder)}: no caption ({path.stem}.txt, {COMMON} or {METADATA})")
    return found[:MAX_IMAGES], problems


def facts(folder: str | Path) -> dict[str, Any]:
    folder = Path(folder)
    if not folder.is_dir():
        return {"images": 0, "captions": 0, "problems": [f"{folder}: no such folder"], "largest": 0}
    found, problems = rows(folder)
    largest = 0
    try:
        from PIL import Image
    except ImportError:                                           # sizes unknown: the worker resizes anyway
        Image = None
    if Image is not None:
        for path, _ in found[:200]:
            try:
                with Image.open(path) as image:
                    largest = max(largest, max(image.size))
            except OSError:
                problems.append(f"{path.name}: not a readable image")
    if not found and not problems:
        problems.append(f"no image in {folder}")
    return {"images": len(found), "captions": len({caption for _, caption in found}), "problems": problems[:MAX_PROBLEMS],
            "largest": largest}


__all__ = ["COMMON", "FAMILIES", "METADATA", "facts", "read_pipeline", "rows"]
