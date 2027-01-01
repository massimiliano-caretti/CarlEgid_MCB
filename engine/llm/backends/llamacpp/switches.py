"""
The llama.cpp switches of Settings (UNS-17), in place of hand-written llamacpp.extra_args.

Each switch is a setting of llamacpp.* (or of one llamacpp.local_models entry) mapped to the option the INSTALLED
llama-server lists in --help, never assumed:

    mmap / mlock         --load-mode auto|none|mmap|mlock|mmap+mlock|dio (b11xxx+); older builds --no-mmap, --mlock,
                         --direct-io
    cache_ram_mb         --cache-ram N (MiB of prompt cache in RAM; -1 = no limit, 0 = off)
    ctx_checkpoints      --ctx-checkpoints N (older name --swa-checkpoints)
    vision + mmproj      --mmproj <the local model's projector>; mmproj_offload false = --no-mmproj-offload

The defaults ("auto", false, true) add nothing, so the command line stays byte-identical until the owner edits; the
switches go before llamacpp.extra_args, which still come last and so win when they set the same option.
"""

from __future__ import annotations

import os
from typing import Any

from engine.llm.backends.llamacpp.common import logger
from engine.llm.backends.llamacpp.server_args import ServerFeatures

MMAP_CHOICES = ("auto", "on", "off", "direct")
AUTO = "auto"
# --load-mode value of (mmap, mlock); "direct" ignores mlock (DirectIO reads past the page cache)
LOAD_MODES = {("auto", False): "", ("auto", True): "mmap+mlock", ("on", False): "mmap", ("on", True): "mmap+mlock",
              ("off", False): "none", ("off", True): "mlock", ("direct", False): "dio", ("direct", True): "dio"}
CHECKPOINT_FLAGS = ("--ctx-checkpoints", "--swa-checkpoints")


def number(value: Any) -> int | None:
    """An "auto | N" setting: None for auto (llama.cpp's own default), else the integer."""
    if isinstance(value, bool) or value is None or str(value).strip().lower() in ("", AUTO):
        return None
    return int(value)


# --------------------------------------------------------------------------- #
# Options of each switch
# --------------------------------------------------------------------------- #

def load_args(mmap: str, mlock: bool, features: ServerFeatures) -> list[str]:
    mmap = str(mmap or AUTO).lower()
    if (mmap, bool(mlock)) == (AUTO, False):
        return []
    if features.has("--load-mode"):
        mode = LOAD_MODES.get((mmap, bool(mlock)), "")
        if mode and mode in features.load_modes:
            return ["--load-mode", mode]
        logger.info("llamacpp load mode %r not listed by this llama-server: not passed", mode)
        return []
    args = []                                         # builds before --load-mode: one option each
    if mmap == "off" and features.has("--no-mmap"):
        args.append("--no-mmap")
    if mmap == "direct" and features.has("--direct-io"):
        args.append("--direct-io")
    if mlock and mmap != "direct" and features.has("--mlock"):
        args.append("--mlock")
    return args


def cache_args(cache_ram_mb: Any, ctx_checkpoints: Any, features: ServerFeatures) -> list[str]:
    args: list[str] = []
    ram = number(cache_ram_mb)
    if ram is not None and features.has("--cache-ram"):
        args += ["--cache-ram", str(max(-1, ram))]
    checkpoints = number(ctx_checkpoints)
    flag = next((name for name in CHECKPOINT_FLAGS if features.has(name)), None)
    if checkpoints is not None and flag:
        args += [flag, str(max(0, checkpoints))]
    return args


def projector(settings: Any, local: Any) -> str:
    """The local model's readable projector when vision is on ("" = none: text only, as before)."""
    path = str(getattr(local, "mmproj", "") or "")
    if not path or not bool(getattr(settings, "vision", True)):
        return ""
    if not os.access(path, os.R_OK):
        logger.warning("Projector of %s not loaded: %s is not readable", getattr(local, "name", "?"), path)
        return ""
    return path


def vision_args(settings: Any, local: Any, features: ServerFeatures) -> list[str]:
    path = projector(settings, local) if local is not None else ""
    if not path or not features.has("--mmproj"):
        return []
    args = ["--mmproj", path]
    if not bool(getattr(settings, "mmproj_offload", True)) and features.has("--no-mmproj-offload"):
        args.append("--no-mmproj-offload")             # the projector on the CPU: its VRAM left to the layers
    return args


def switch_args(settings: Any, features: ServerFeatures, local: Any = None) -> list[str]:
    """Every option the switches add to the next start ([] with the defaults)."""
    return (load_args(getattr(settings, "mmap", AUTO), bool(getattr(settings, "mlock", False)), features)
            + cache_args(getattr(settings, "cache_ram_mb", AUTO), getattr(settings, "ctx_checkpoints", AUTO), features)
            + vision_args(settings, local, features))


# --------------------------------------------------------------------------- #
# What this build supports (the page shows a missing option disabled, with the reason)
# --------------------------------------------------------------------------- #

def _entry(flags: tuple[str, ...], features: ServerFeatures, **extra) -> dict:
    found = next((flag for flag in flags if features.has(flag)), "")
    return {"supported": bool(found), "flag": found or flags[0], **extra}


def support(features: ServerFeatures) -> dict[str, dict]:
    """Per switch: supported, the option it maps to (or the missing one) and the values this build accepts."""
    load = features.has("--load-mode")
    modes = features.load_modes
    mmap_values = [value for value in MMAP_CHOICES if value == AUTO or (
        LOAD_MODES[(value, False)] in modes if load else
        {"on": True, "off": features.has("--no-mmap"), "direct": features.has("--direct-io")}[value])]
    return {
        "mmap": _entry(("--load-mode", "--no-mmap") if load else ("--no-mmap", "--load-mode"), features,
                       values=mmap_values),
        "mlock": ({"supported": "mmap+mlock" in modes, "flag": "--load-mode"} if load
                  else _entry(("--mlock",), features)),
        "cache_ram_mb": _entry(("--cache-ram",), features),
        "ctx_checkpoints": _entry(CHECKPOINT_FLAGS, features),
        "save_slot_on_restart": _entry(("--slot-save-path",), features),
        "vision": _entry(("--mmproj",), features),
        "mmproj_offload": _entry(("--no-mmproj-offload",), features),
        "draft": {"supported": features.has("--model-draft"), "flag": "--model-draft",
                  "values": [kind for kind in features.spec_types if kind.startswith("draft-")]},
        "adapters": _entry(("--lora",), features),
    }


def extra_overlap(extra_args: list[str], added: list[str]) -> list[str]:
    """The options both the switches and llamacpp.extra_args set (extra_args, last, wins)."""
    hand = {str(arg).split("=", 1)[0] for arg in extra_args or [] if str(arg).startswith("-")}
    return sorted({arg for arg in added if arg.startswith("-")} & hand)
