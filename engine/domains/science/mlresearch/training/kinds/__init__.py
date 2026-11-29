"""
UNS-28: the kinds of fine-tuning run beside the LoRA / QLoRA of a chat model. Each one goes through the SAME tools
(finetune_read plan / finetune_run start, resume, stop, export with args.kind), the same Training page, run folders,
queue, supervisor (heat guard, time / energy / step caps, the chat's VRAM first, the disk margin) and job handles:

  lora       a chat model's LoRA / QLoRA (scripts/training/train_lora.py). The default: a call without `kind` is
             exactly the call of before
  embedding  contrastive fine-tuning of a local sentence-embedding model on pairs or triplets, retrieval measured
             before and after on a held-out split (embedding_plan.py, scripts/training/embedding_worker.py). Never
             made CarlEgid's own embedding model by itself (adoption.py, mlresearch.training_embedding_adopt: off)
  voice      fine-tuning of a local TTS voice on recorded clips with their transcripts, a declaration of consent
             always (voice_plan.py, scripts/training/voice_worker.py); the voice goes to the voices store and speaks
             only when it is chosen
  image      FEAT-15: a LoRA of a Stable Diffusion 1.x / 2.x or SDXL UNet for a style or a recurring subject, from
             captioned images (image_data.py, image_plan.py, scripts/training/image_worker.py); used in ComfyUI or
             through diffusers, never put to use by itself
  vision     FEAT-10: the LoRA / QLoRA path itself with a vision-language base model and image-text examples
             (scripts/training/lora_vision.py recognises the model by its config); the kind is a name for lora

Every module here that the training Python imports (pairs.py, voice_data.py, image_data.py) uses the standard
library only.
"""

from __future__ import annotations

LORA, EMBEDDING, VOICE, VISION, IMAGE = "lora", "embedding", "voice", "vision", "image"
KINDS = (LORA, EMBEDDING, VOICE, IMAGE)
ALIASES = {VISION: LORA}                    # FEAT-10: a vision-language model trains on the LoRA path
SCRIPT = "train_kinds.py"                   # scripts/training/: the supervisor and the workers of the other kinds


def kind_of(args: dict) -> str:
    """The run's kind from its arguments (absent = lora, vision = lora); ValueError for an unknown kind."""
    kind = str((args or {}).get("kind") or LORA).strip().lower()
    kind = ALIASES.get(kind, kind)
    if kind not in KINDS:
        raise ValueError(f"kind: one of {', '.join(KINDS)}, {VISION} (a LoRA of a vision-language model)")
    return kind


def of_job(job: dict) -> str:
    """The kind a run folder's plan.json records (runs of before have none: lora)."""
    return str((job or {}).get("kind") or LORA)
