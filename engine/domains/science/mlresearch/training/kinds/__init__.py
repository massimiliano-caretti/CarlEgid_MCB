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
  vision     ON HOLD (I213 G; TODO_LIST UNS-28 and UNS-8): refused with that reason, nothing of it is built

Every module here that the training Python imports (pairs.py, voice_data.py) uses the standard library only.
"""

from __future__ import annotations

LORA, EMBEDDING, VOICE, VISION = "lora", "embedding", "voice", "vision"
KINDS = (LORA, EMBEDDING, VOICE)
ON_HOLD = {VISION: "vision fine-tuning is on hold (I213 G, TODO_LIST UNS-28): nothing of it is built"}
SCRIPT = "train_kinds.py"                   # scripts/training/: the supervisor and the workers of the other kinds


def kind_of(args: dict) -> str:
    """The run's kind from its arguments (absent = lora); ValueError for an unknown kind or one on hold."""
    kind = str((args or {}).get("kind") or LORA).strip().lower()
    if kind in ON_HOLD:
        raise ValueError(ON_HOLD[kind])
    if kind not in KINDS:
        raise ValueError(f"kind: one of {', '.join(KINDS)} ({VISION}: on hold)")
    return kind


def of_job(job: dict) -> str:
    """The kind a run folder's plan.json records (runs of before have none: lora)."""
    return str((job or {}).get("kind") or LORA)
