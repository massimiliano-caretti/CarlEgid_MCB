"""
UNS-28: what the Training page offers for each kind of run, read from this computer only (nothing is downloaded):

  lora       the page's own models and datasets (page_catalog.py), unchanged
  embedding  the local sentence-embedding folders among the models found (a sentence-transformers folder or an
             encoder), and CarlEgid's own embedding model with where its trainable weights would come from
  voice      the TTS engines and whether each can be trained here (voice_plan.ENGINES), the Piper training
             checkpoints (*.ckpt) under the model folders and <training_root>/voices, the recording folders
             (metadata.csv) under <training_root>, and the consent choices
  image      FEAT-15: the diffusers pipeline folders (model_index.json with a UNet, or a transformer when its switch is
             on: Flux / SD3, Wan video) under the model folders, and the folders of captioned images or clips under
             <training_root>
  vision     FEAT-10: the LoRA path with a vision-language base model (the page's own models and datasets)

The walks are the bounded ones of page_catalog.py (depth, entries); the embedding folders reuse the models walk.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.training import page_catalog, run_record
from engine.domains.science.mlresearch.training.kinds import EMBEDDING, IMAGE, LORA, VISION, VOICE
from engine.domains.science.mlresearch.training.kinds import embedding_plan, image_data, voice_data, voice_plan

VOICES = "voices"                         # <training_root>/voices: checkpoints and recordings kept for voice runs


def encoders(models: list[dict]) -> list[dict]:
    """The model rows that are sentence-embedding folders."""
    found = []
    for row in models:
        folder = Path(row["path"])
        marked = any((folder / name).is_file() for name in embedding_plan.ST_MARKERS)
        if marked or row.get("model_type") in embedding_plan.ENCODER_TYPES:
            found.append({**row, "sentence_transformers": marked})
    return found


def _has_checkpoint(folder: Path, names: set[str]) -> bool:
    return any(name.endswith(".ckpt") for name in names)


def checkpoints(settings: Any) -> list[dict]:
    roots = [*page_catalog.model_roots(settings), run_record.training_root(settings) / VOICES]
    rows = []
    for root in [root for root in roots if root.is_dir()]:
        for folder in page_catalog._folders(root, page_catalog.MODEL_DEPTH, _has_checkpoint):
            rows += [{"path": str(path), "name": f"{folder.name}/{path.name}",
                      "size_mb": round(path.stat().st_size / 1024 / 1024)} for path in sorted(folder.glob("*.ckpt"))]
    return list({row["path"]: row for row in rows}.values())[:page_catalog.MAX_FOUND]


def _has_recordings(folder: Path, names: set[str]) -> bool:
    return voice_data.METADATA in names


def recordings(settings: Any) -> list[dict]:
    root = run_record.training_root(settings)
    found = page_catalog._folders(root, page_catalog.DATA_DEPTH, _has_recordings,
                                  (run_record.runs_root(settings), root / "models"))
    return [{"path": str(folder), "name": str(folder.relative_to(root)) if folder != root else folder.name,
             "clips": page_catalog.lines(folder / voice_data.METADATA)} for folder in found]


def _is_pipeline(folder: Path, names: set[str]) -> bool:
    """A diffusers folder, or a base kept as single files (media_local.py: diffusion_models/ beside text_encoders/
    and vae/, directly or under split_files/)."""
    if "model_index.json" in names:
        return "unet" in names or "transformer" in names
    return folder.name != "split_files" and ("split_files" in names or {"diffusion_models", "vae"} <= names)


def pipelines(settings: Any) -> list[dict]:
    """FEAT-15: the pipeline folders an image run trains: SD / SDXL, and Flux / SD3 / Wan (video) when their switch
    is on (image_plan.allowed_families); the others are left out."""
    from engine.domains.science.mlresearch import ml_settings
    from engine.domains.science.mlresearch.training.kinds import image_plan

    allowed = image_plan.allowed_families(ml_settings(settings))
    rows = []
    for root in [root for root in page_catalog.model_roots(settings) if root.is_dir()]:
        for folder in page_catalog._folders(root, page_catalog.MODEL_DEPTH, _is_pipeline):
            try:
                found = image_data.read_pipeline(folder)
            except ValueError:
                continue
            if found["family"] in allowed:
                rows.append({"path": str(folder), "name": folder.name, "family": found["family"],
                             "resolution": found["resolution"], "media": found["media"]})
    return list({row["path"]: row for row in rows}.values())[:page_catalog.MAX_FOUND]


def _has_images(folder: Path, names: set[str]) -> bool:
    if image_data.METADATA in names or image_data.COMMON in names:
        return True
    kinds = image_data.IMAGE_SUFFIXES + image_data.VIDEO_SUFFIXES             # images, or clips for a video model
    stems = {name.rsplit(".", 1)[0] for name in names if name.lower().endswith(kinds)}
    return any(f"{stem}.txt" in names for stem in stems)


def image_sets(settings: Any) -> list[dict]:
    root = run_record.training_root(settings)
    found = page_catalog._folders(root, page_catalog.DATA_DEPTH, _has_images,
                                  (run_record.runs_root(settings), root / "models"))
    return [{"path": str(folder), "name": str(folder.relative_to(root)) if folder != root else folder.name}
            for folder in found]


def describe(settings: Any, models: list[dict]) -> list[dict]:
    """The kinds as the page lists them, in order: lora, embedding, voice, image, then vision (a LoRA, FEAT-10)."""
    return [{"id": LORA},
            {"id": EMBEDDING, "models": encoders(models), "carlegid_model": embedding_plan.carlegid_model(settings)},
            {"id": VOICE, "engines": [{"id": engine, "trainable": not why, "why": why}
                                      for engine, why in voice_plan.ENGINES.items()],
             "checkpoints": checkpoints(settings), "datasets": recordings(settings),
             "consents": list(voice_plan.CONSENTS)},
            {"id": IMAGE, "models": pipelines(settings), "datasets": image_sets(settings)},
            {"id": VISION, "as": LORA}]
