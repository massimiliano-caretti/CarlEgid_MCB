"""
The plan of a voice run (pure apart from the filesystem checks; nothing is imported from the voice environments).

Which installed TTS can be fine-tuned here, looked at on this computer (2026-11-24):

  piper       YES: piper-tts ships its VITS trainer (piper.train, with the "train" extra: torch, lightning, librosa,
              pysilero-vad, pathvalidate, onnx) and its monotonic-alignment extension, built once. A voice is
              fine-tuned from a Piper TRAINING checkpoint (.ckpt): the .onnx voices CarlEgid speaks with cannot be
              trained, their checkpoints are named with the download command (never downloaded). The result is a
              new .onnx voice
  qwen3tts    no: the qwen_tts package is inference only (its repository's fine-tuning scripts are not installed)
  kokoro      no: Kokoro's training code is not published
  chatterbox  no: chatterbox-tts is inference only

Consent: a voice is trained only with consent "own" (the owner's own voice) or "given" (the person whose voice it is
agreed); the declaration goes into the run and into the voices store with the voice. The memory and disk numbers are
labelled estimates (VITS medium) until a run on this machine measures them.
"""

from __future__ import annotations

import math
from pathlib import Path

from engine.domains.science.mlresearch.training.kinds import voice_data

PIPER = "piper"
ENGINES = {PIPER: "", "qwen3tts": "the qwen_tts package is inference only (its repository's fine-tuning scripts are "
                                  "not installed)",
           "kokoro": "Kokoro's training code is not published", "chatterbox": "chatterbox-tts is inference only"}
CONSENTS = ("own", "given")
REQUIRED = ("piper-tts", "torch", "lightning", "librosa", "pysilero-vad", "pathvalidate", "onnx")
INSTALL_EXTRA = '"piper-tts[train]"'
CHECKPOINTS_REPO = "rhasspy/piper-checkpoints"
STATIC_MB, PER_ITEM_MB = 1500, 300   # VITS medium, segment 8192 (estimate)
BATCHES = (32, 24, 16, 12, 8, 4, 2)
CHECKPOINT_MB, VOICE_MB = 850, 70
TARGET_STEPS = 3000                  # a fine-tune's usual length when the epochs are not given
USABLE_SHARE = 0.90


def consent_refusal(consent: object) -> str:
    """"" when the call declares consent, else why the voice is not trained."""
    if str(consent or "") in CONSENTS:
        return ""
    return ("a voice is trained only with a declaration of consent: consent own (it is your own voice) or consent "
            "given (the person whose voice it is agreed)")


def monotonic_built(site: Path | None) -> bool:
    """The Piper trainer's alignment extension is compiled (vits/monotonic_align/monotonic_align/core.*)."""
    if site is None:
        return False
    folder = site / "piper" / "train" / "vits" / "monotonic_align" / "monotonic_align"
    return folder.is_dir() and any(path.name.startswith("core.") for path in folder.iterdir())


def base_checkpoint(raw: object) -> tuple[Path | None, str]:
    """(the .ckpt to fine-tune from, "") or (None, why not): a .ckpt file or a folder holding exactly one."""
    path = Path(str(raw or "")).expanduser()
    if not str(raw or "").strip():
        return None, "choose the Piper training checkpoint (.ckpt) of the voice to start from"
    if path.is_dir():
        found = sorted(path.rglob("*.ckpt"))
        if len(found) != 1:
            return None, (f"{path}: {'no' if not found else len(found)} .ckpt files (choose one)")
        path = found[0]
    if path.suffix.lower() == ".onnx":
        return None, (f"{path.name} is a voice to speak with, not a training checkpoint: its .ckpt is in "
                      f"{CHECKPOINTS_REPO} on Hugging Face (huggingface-cli download {CHECKPOINTS_REPO} --include "
                      "'<language>/<voice>/*' --local-dir ~/models/piper-checkpoints, only with your OK)")
    if path.suffix.lower() != ".ckpt" or not path.is_file():
        return None, f"{path}: not a .ckpt file"
    return path, ""


def plan(data: dict, hardware: dict, python: str | None, packages: dict, monotonic: bool, *, consent: object,
         base: Path | None, base_reason: str, epochs: int = 0, seed: int = 42, keep_checkpoints: int = 2,
         language: str = "", learning_rate: float | None = None) -> dict:
    """The run's plan: engine, batch, epochs, memory and disk, or why it cannot run."""
    result = {"kind": "voice", "engine": PIPER, "ok": False, "reason": "", "method": "vits_finetune",
              "device": "cpu", "dtype": "fp32", "seq_len": 0, "batch_size": 0, "grad_accum": 1, "epochs": epochs,
              "learning_rate": learning_rate or 2e-4, "seed": seed, "estimated_mb": 0, "estimated_disk_mb": 0,
              "budget_mb": 0, "install": [], "notes": [], "consent": str(consent or ""),
              "base_checkpoint": str(base) if base else "", "espeak_voice": language}
    refusal = consent_refusal(consent)
    if refusal:
        result["reason"] = refusal
        return result
    if base is None:
        result["reason"] = base_reason
        return result
    if not language:
        result["reason"] = "give the voice's language (the espeak-ng voice: it, en-us, de, fr...)"
        return result
    clips, total = int(data.get("clips") or 0), float(data.get("total_s") or 0)
    if clips < voice_data.MIN_CLIPS or total < voice_data.MIN_TOTAL_S:
        result["reason"] = (f"{clips} usable clips, {total:.0f} s of speech: at least {voice_data.MIN_CLIPS} clips "
                            f"and {voice_data.MIN_TOTAL_S:.0f} s are needed")
        return result
    from engine.domains.science.mlresearch.training.kinds.embedding_plan import TORCH_DEVICE, best_gpu

    gpu = best_gpu(hardware)
    budget = int(float(gpu["free_mb"]) * USABLE_SHARE) if gpu else int(hardware.get("ram_mb") or 0)
    batch = next((size for size in BATCHES if STATIC_MB + size * PER_ITEM_MB <= budget), 0)
    result["budget_mb"] = budget
    if gpu:
        result["device"] = TORCH_DEVICE.get(hardware.get("accelerator"), "cuda")
    if not batch:
        result["reason"] = (f"not enough memory: a batch of {BATCHES[-1]} needs about "
                            f"{STATIC_MB + BATCHES[-1] * PER_ITEM_MB} MB, {budget} MB usable")
        return result
    batch = min(batch, max(1, clips // 4))
    per_epoch = math.ceil(clips * 0.9 / batch)
    epochs = epochs or max(1, math.ceil(TARGET_STEPS / per_epoch))
    missing = [name for name in REQUIRED if not packages.get(name)]
    if missing:
        result["install"] = [f"{python} -m pip install {INSTALL_EXTRA}"] if python else [
            "conda create -n carlegid_voice_train python=3.11 -y",
            f"conda run -n carlegid_voice_train python -m pip install {INSTALL_EXTRA}",
            "then set mlresearch.training_voice_python to that environment's python"]
        result["reason"] = (f"missing in {python}: {', '.join(missing)}" if python else
                            "no Python environment for the voice training (mlresearch.training_voice_python)")
    elif not monotonic:
        result["install"] = [f"cd <{python} site-packages>/piper/train/vits/monotonic_align && {python} setup.py "
                             "build_ext --inplace"]
        result["reason"] = "the Piper trainer's alignment extension is not built (one command, named below)"
    result.update(ok=not result["reason"], batch_size=batch, epochs=epochs, estimated_mb=STATIC_MB + batch * PER_ITEM_MB,
                  total_steps=per_epoch * epochs, estimated_disk_mb=keep_checkpoints * CHECKPOINT_MB + VOICE_MB)
    if total < voice_data.GOOD_TOTAL_S:
        result["notes"].append(f"{total / 60:.0f} min of speech: under 30 min the voice keeps much of its base")
    if len(data.get("rates") or {}) > 1:
        result["notes"].append("the clips have different sample rates: they are resampled to the base voice's")
    if gpu is None:
        result["notes"].append("no GPU: a voice on the CPU takes days")
    result["notes"].append("checkpoints of the older piper_train may not load in this trainer (piper-tts 1.3 or later)")
    return result
