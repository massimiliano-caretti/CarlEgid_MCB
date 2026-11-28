"""
Music generation graphs for ComfyUI (API format), one per ACE-Step family.

  - ACE-Step v1 3.5B: one all-in-one checkpoint (CheckpointLoaderSimple), 50 steps. The default.
  - ACE-Step 1.5 turbo 2B: split files (UNETLoader + DualCLIPLoader + VAELoader), 8 steps, cfg 1, the graph of
    ComfyUI's own blueprint "Text to Audio (ACE-Step 1.5)". Its optional 5 Hz language model (the "thinking" audio
    codes: qwen_1.7b_ace15 / qwen_4b_ace15) is used only when `ace_step_15.lm` names a file; without it the
    small text encoder fills both loader slots and the DiT composes on its own (ACE-Step 1.5's DiT-only mode).

The family is chosen by `comfyui.music_model.checkpoint` (a file name with "1.5" / "v1.5" / "ace15" is ACE-Step
1.5) or explicitly by `comfyui.music_model.family` (ace_step_v1 | ace_step_15).
"""

from __future__ import annotations

import re
from typing import Any

ACE_STEP_V1 = "ace_step_v1"
ACE_STEP_15 = "ace_step_15"
FAMILIES = (ACE_STEP_V1, ACE_STEP_15)

# What ACE-Step 1.5 needs besides the diffusion model (ComfyUI's official split files)
ACE_STEP_15_DEFAULTS: dict[str, Any] = {
    "text_encoder": "qwen_0.6b_ace15.safetensors",
    "lm": "",                                   # "" = DiT-only (no 5 Hz LM downloaded)
    "vae": "ace_1.5_vae.safetensors",
    "steps": 8, "cfg": 1.0, "sampler": "euler", "scheduler": "simple", "shift": 3.0,
    "bpm": 120, "keyscale": "C major", "timesignature": "4", "language": "auto",
}
LANGUAGES_15 = frozenset(
    "ar az bg bn ca cs da de el en es fa fi fr he hi hr ht hu id is it ja ko la lt ms ne nl no pa pl pt ro ru sa sk "
    "sr sv sw ta te th tl tr uk ur vi yue zh unknown".split()
)
TIME_SIGNATURES = ("2", "3", "4", "6")
NOTES = ("C", "C#", "Db", "D", "D#", "Eb", "E", "F", "F#", "Gb", "G", "G#", "Ab", "A", "A#", "Bb", "B")
BPM_RE = re.compile(r"\b(\d{2,3})\s*bpm\b", re.IGNORECASE)
KEY_RE = re.compile(r"\b([A-G])\s*([#b]?)\s*(major|minor|maj|min)\b")
METER_RE = re.compile(r"\b([2346])\s*/\s*(4|8)\b")
INSTRUMENTAL = "[instrumental]"


def music_family(config: dict[str, Any]) -> str:
    """ace_step_v1 or ace_step_15, from `family` or else from the checkpoint's file name."""
    family = str(config.get("family") or "").strip().lower()
    if family in FAMILIES:
        return family
    name = str(config.get("checkpoint") or "").lower()
    return ACE_STEP_15 if re.search(r"(v?1[._]5|ace15)", name) else ACE_STEP_V1


def ace_step_15_settings(config: dict[str, Any]) -> dict[str, Any]:
    """The 1.5 settings: defaults, overridden by the `ace_step_15` sub-section of music_model."""
    return {**ACE_STEP_15_DEFAULTS, **dict(config.get("ace_step_15") or {})}


def tags_bpm(tags: str, default: int) -> int:
    """Tempo written in the style ("110 bpm"), within 10-300; otherwise the default."""
    match = BPM_RE.search(tags or "")
    value = int(match.group(1)) if match else int(default)
    return max(10, min(300, value))


def tags_keyscale(tags: str, default: str) -> str:
    """Key written in the style ("A minor", "F# major"); otherwise the default."""
    match = KEY_RE.search(tags or "")
    if not match:
        return default
    note = match.group(1) + match.group(2)
    quality = "minor" if match.group(3).startswith("min") else "major"
    return f"{note} {quality}" if note in NOTES else default


def tags_timesignature(tags: str, default: str) -> str:
    """Beats per bar written in the style ("3/4", "6/8"); otherwise the default."""
    match = METER_RE.search(tags or "")
    value = match.group(1) if match else str(default)
    return value if value in TIME_SIGNATURES else "4"


def song_language(lyrics: str, language: str | None, default: str) -> str:
    """Language code for the 1.5 encoder: the given one, else the configured one; instrumental = unknown."""
    if not (lyrics or "").strip() or lyrics.strip().lower() == INSTRUMENTAL:
        return "unknown"
    for candidate in (language, default):
        code = str(candidate or "").strip().lower()
        if code in LANGUAGES_15:
            return code
    return "en"


def build_ace_step_v1_workflow(config: dict[str, Any], tags: str, lyrics: str, seconds: float, seed: int,
                               filename_prefix: str) -> dict[str, Any]:
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": config["checkpoint"]}},
        "2": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": config.get("shift", 5.0)}},
        "3": {"class_type": "TextEncodeAceStepAudio",
              "inputs": {"clip": ["1", 1], "tags": tags, "lyrics": lyrics or INSTRUMENTAL, "lyrics_strength": 0.99}},
        "4": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["3", 0]}},
        "5": {"class_type": "EmptyAceStepLatentAudio", "inputs": {"seconds": float(seconds), "batch_size": 1}},
        "6": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["2", 0], "positive": ["3", 0], "negative": ["4", 0], "latent_image": ["5", 0],
                "seed": seed, "steps": config.get("steps", 50),
                "cfg": config.get("cfg", 5.0), "sampler_name": config.get("sampler", "euler"),
                "scheduler": config.get("scheduler", "simple"), "denoise": 1.0,
            },
        },
        "7": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
        "8": {"class_type": "SaveAudioMP3", "inputs": {"audio": ["7", 0], "filename_prefix": filename_prefix, "quality": "V0"}},
    }


def build_ace_step_15_workflow(config: dict[str, Any], tags: str, lyrics: str, seconds: float, seed: int,
                               filename_prefix: str, language: str | None = None) -> dict[str, Any]:
    s = ace_step_15_settings(config)
    lm = str(s.get("lm") or "").strip()
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": config["checkpoint"], "weight_dtype": "default"}},
        "2": {"class_type": "DualCLIPLoader",
              "inputs": {"clip_name1": s["text_encoder"], "clip_name2": lm or s["text_encoder"], "type": "ace",
                         "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": s["vae"]}},
        "4": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": float(s["shift"])}},
        "5": {"class_type": "TextEncodeAceStepAudio1.5",
              "inputs": {
                  "clip": ["2", 0], "tags": tags, "lyrics": lyrics or INSTRUMENTAL, "seed": seed,
                  "bpm": tags_bpm(tags, s["bpm"]), "duration": float(seconds),
                  "timesignature": tags_timesignature(tags, s["timesignature"]),
                  "language": song_language(lyrics, language, s["language"]),
                  "keyscale": tags_keyscale(tags, s["keyscale"]),
                  "generate_audio_codes": bool(lm), "cfg_scale": 2.0, "temperature": 0.85, "top_p": 0.9,
                  "top_k": 0, "min_p": 0.0,
              }},
        "6": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["5", 0]}},
        "7": {"class_type": "EmptyAceStep1.5LatentAudio", "inputs": {"seconds": float(seconds), "batch_size": 1}},
        "8": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["4", 0], "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["7", 0],
                "seed": seed, "steps": int(s["steps"]), "cfg": float(s["cfg"]), "sampler_name": s["sampler"],
                "scheduler": s["scheduler"], "denoise": 1.0,
            },
        },
        "9": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveAudioMP3", "inputs": {"audio": ["9", 0], "filename_prefix": filename_prefix, "quality": "V0"}},
    }
