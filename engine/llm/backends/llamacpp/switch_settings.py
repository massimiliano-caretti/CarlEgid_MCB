"""
The llama.cpp switches page (UNS-17, Settings > llama.cpp switches): what it shows and what a save writes.

  page_state()   every switch with its saved value (the configuration files as they are now), the value in use (the
                 running engine's settings: they differ until a restart), whether this llama-server lists its option
                 (switches.support) and the options the saved values add; each local model with its own fields
                 (GPU layers, context, draft, default adapter, projector and the projector files beside its GGUF)
  changes()      a save's body checked value by value -> the (keys, value) changes of settings.local.yaml; ValueError
                 naming the first wrong key; the merged result must still build LlamaCppSettings and its local models
                 (the engine must start with it)
"""

from __future__ import annotations

import os
from dataclasses import fields
from pathlib import Path
from typing import Any

from engine.llm.backends.llamacpp.local_models import DRAFT_TYPES, EMBEDDED_DRAFT_TYPES, NO_DRAFT, draft_type_name
from engine.llm.backends.llamacpp.server_args import ServerFeatures
from engine.llm.backends.llamacpp.switches import MMAP_CHOICES, extra_overlap, support, switch_args

SECTION = "llamacpp"
GLOBAL = ("mmap", "mlock", "cache_ram_mb", "ctx_checkpoints", "save_slot_on_restart", "vision", "mmproj_offload")
BOOLEAN = {"mlock", "save_slot_on_restart", "vision", "mmproj_offload"}
PER_MODEL = {"n_gpu_layers": ("n_gpu_layers",), "context": ("context",), "draft_type": ("draft", "type"),
             "default_adapter": ("default_adapter",), "mmproj": ("mmproj",)}
MAX_LAYERS, MAX_CONTEXT, MAX_CHECKPOINTS = 999, 10_000_000, 1024
MAX_PROJECTOR_FILES = 40


def _defaults() -> dict[str, Any]:
    from engine.core.settings import LlamaCppSettings

    return {f.name: getattr(LlamaCppSettings(), f.name) for f in fields(LlamaCppSettings)}


# --------------------------------------------------------------------------- #
# Checking one value
# --------------------------------------------------------------------------- #

def _auto_or_int(value: Any, low: int, high: int) -> Any:
    if isinstance(value, str) and value.strip().lower() == "auto":
        return "auto"
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError
    number = int(value)
    if not low <= number <= high or number != float(value):
        raise ValueError
    return number


def checked_switch(key: str, value: Any) -> Any:
    if key not in GLOBAL:
        raise KeyError(key)
    if key in BOOLEAN:
        if not isinstance(value, bool):
            raise ValueError(key)
        return value
    try:
        if key == "mmap":
            if value not in MMAP_CHOICES:
                raise ValueError
            return value
        return _auto_or_int(value, -1, 1 << 30) if key == "cache_ram_mb" else _auto_or_int(value, 0, MAX_CHECKPOINTS)
    except (TypeError, ValueError):
        raise ValueError(key) from None


def checked_model_value(entry: dict, key: str, value: Any) -> Any:
    """One field of a local model (entry: its saved settings)."""
    try:
        if key == "n_gpu_layers":
            return _auto_or_int(value, 0, MAX_LAYERS)
        if key == "context":
            number = _auto_or_int(value, 0, MAX_CONTEXT)
            if number == "auto":
                raise ValueError
            return number
        if key == "draft_type":
            draft = entry.get("draft") if isinstance(entry.get("draft"), dict) else {}
            if value not in (NO_DRAFT, *DRAFT_TYPES) or (value != NO_DRAFT and not draft.get("path")
                                                         and value not in EMBEDDED_DRAFT_TYPES):
                raise ValueError                        # a draft file is needed, except for a head in the GGUF (MTP)
            return value
        if key == "default_adapter":
            if value != "" and value not in (entry.get("adapters") or {}):
                raise ValueError
            return value
        if key == "mmproj":
            path = os.path.expanduser(str(value or ""))
            if path and not (path.endswith(".gguf") and os.path.isfile(path) and os.access(path, os.R_OK)):
                raise ValueError
            return str(value or "")
    except (TypeError, ValueError):
        raise ValueError(f"local_models.{key}") from None
    raise KeyError(key)


def changes(body_switches: dict, body_models: dict, saved: dict) -> list[tuple[tuple[str, ...], Any]]:
    """The settings.local.yaml changes of a save (only the values that differ from the saved ones)."""
    found: list[tuple[tuple[str, ...], Any]] = []
    for key, value in (body_switches or {}).items():
        value = checked_switch(key, value)
        if saved.get(key, _defaults().get(key)) != value:
            found.append(((SECTION, key), value))
    models = saved.get("local_models") if isinstance(saved.get("local_models"), dict) else {}
    for name, values in (body_models or {}).items():
        entry = models.get(name)
        if not isinstance(entry, dict):
            raise KeyError(name)
        for key, value in (values or {}).items():
            if key not in PER_MODEL:
                raise KeyError(f"{name}.{key}")
            value = checked_model_value(entry, key, value)
            if _model_value(entry, key) != value:
                found.append(((SECTION, "local_models", name, *PER_MODEL[key]), value))
    return found


def loadable(section: dict) -> None:
    """ValueError when the engine could not build its llama.cpp settings from this merged section."""
    from engine.core.settings import LlamaCppSettings
    from engine.llm.backends.llamacpp.local_models import parse_local_models

    try:
        settings = LlamaCppSettings(**section)
    except TypeError as exc:
        raise ValueError(str(exc)) from None
    raw = settings.local_models if isinstance(settings.local_models, dict) else {}
    if len(parse_local_models(raw)) != len(raw):
        raise ValueError("local_models")


# --------------------------------------------------------------------------- #
# What the page shows
# --------------------------------------------------------------------------- #

def _model_value(entry: dict, key: str) -> Any:
    if key == "draft_type":
        draft = entry.get("draft") if isinstance(entry.get("draft"), dict) else {}
        kind = draft_type_name(draft.get("type")) or NO_DRAFT
        return kind if draft.get("path") or kind in EMBEDDED_DRAFT_TYPES else NO_DRAFT
    if key == "n_gpu_layers":
        value = entry.get("n_gpu_layers", "auto")
        return "auto" if value in (None, "", "auto") else value
    if key == "context":
        return int(entry.get("context") or 0)
    return str(entry.get(key) or "")


def projector_files(gguf: str) -> list[str]:
    """Vision projectors beside a model's GGUF (its folder and the folders inside it), never downloaded."""
    from engine.llm.catalogue.gguf_import import is_projector

    folder = Path(os.path.expanduser(gguf)).parent
    if not folder.is_dir():
        return []
    found: list[str] = []
    for pattern in ("*.gguf", "*/*.gguf"):
        for path in sorted(folder.glob(pattern)):
            if len(found) >= MAX_PROJECTOR_FILES:
                return found
            if "mmproj" in path.name.lower() or ("lora" not in path.name.lower() and is_projector(path)):
                found.append(str(path))
    return found


def _local_entry(name: str, entry: dict, running: dict, status: dict) -> dict:
    gguf = str(entry.get("gguf") or "")
    draft = entry.get("draft") if isinstance(entry.get("draft"), dict) else {}
    values = {key: _model_value(entry, key) for key in PER_MODEL}
    in_use = {key: _model_value(running, key) for key in PER_MODEL} if running else {}
    return {"name": name, "gguf": gguf, "values": values,
            "pending": sorted(key for key in PER_MODEL if not running or in_use[key] != values[key]),
            "adapters": list((entry.get("adapters") or {}).keys()), "draft_path": str(draft.get("path") or ""),
            "projectors": projector_files(gguf) if gguf else [], "running": bool(status.get("running")),
            "gpu_layers": status.get("gpu_layers"), "readable": bool(status.get("readable", os.path.isfile(
                os.path.expanduser(gguf)))), "projector_loaded": status.get("projector")}


def page_state(saved: dict, running: Any, features: ServerFeatures, binary: str | None, version: str,
               local_status: list[dict]) -> dict:
    """saved: the merged llamacpp section of the files; running: the engine's LlamaCppSettings."""
    from types import SimpleNamespace

    defaults = _defaults()
    merged = {**defaults, **{key: value for key, value in saved.items() if key in defaults}}
    supported = support(features)
    switches = [{"key": key, "value": merged[key], "running": getattr(running, key, defaults[key]),
                 "default": defaults[key], **supported.get(key, {"supported": True, "flag": ""})} for key in GLOBAL]
    view = SimpleNamespace(**merged)
    added = switch_args(view, features)
    extra = list(merged.get("extra_args") or [])
    status = {entry.get("name"): entry for entry in local_status or []}
    running_models = getattr(running, "local_models", None) or {}
    models = saved.get("local_models") if isinstance(saved.get("local_models"), dict) else {}
    return {"binary": binary, "version": version, "switches": switches, "added": added, "extra_args": extra,
            "overlap": extra_overlap(extra, added),
            "draft_types": [{"value": kind, "supported": supported["draft"]["supported"] and kind in features.spec_types}
                            for kind in DRAFT_TYPES],
            "adapters_supported": supported["adapters"]["supported"],
            "vision_supported": supported["vision"]["supported"],
            "pending": sorted(s["key"] for s in switches if s["value"] != s["running"]),
            "local_models": [_local_entry(name, entry, running_models.get(name) or {}, status.get(name) or {})
                             for name, entry in models.items() if isinstance(entry, dict)]}
