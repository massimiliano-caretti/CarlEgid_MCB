"""
The song generator chosen in Settings (I76, owner 2026-10-20: both kept, ACE-Step v1 the default, the choice in a form).

Two generators, both run by ComfyUI (engine/integrations/comfyui/music.py builds their graphs):
  - ace_step_v1: ACE-Step v1 3.5B, one all-in-one checkpoint (models/checkpoints). The default.
  - ace_step_15: ACE-Step 1.5 turbo, three split files (models/diffusion_models, text_encoders, vae).

A generator is "installed" when every file it needs is found in ComfyUI's model folders: <root_dir>/models/<folder>
and the folders that ComfyUI's own extra_model_paths.yaml adds (read only, nothing is ever downloaded from here).
Nothing changes until the owner picks one: the choice is saved in <data_dir>/music_model.json and laid over
comfyui.music_model at start (load_saved) and at once when saved (save); without the file the configuration wins.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

import yaml

from engine.core.i18n import msg
from engine.integrations.comfyui.music import ACE_STEP_15, ACE_STEP_V1, ace_step_15_settings, music_family
from engine.core import yaml_fast

logger = logging.getLogger(__name__)

FILE_NAME = "music_model.json"
GENERATORS = (ACE_STEP_V1, ACE_STEP_15)
DEFAULT_CHECKPOINTS = {ACE_STEP_V1: "ace_step_v1_3.5b.safetensors", ACE_STEP_15: "acestep_v1.5_turbo.safetensors"}
INSTALL_DOCS = {ACE_STEP_V1: "TO_DO_INSTAL/TO_DO_INSTAL.md (ComfyUI row: ACE-Step v1 3.5B all-in-one checkpoint)",
                ACE_STEP_15: "TO_DO_INSTAL/TO_DO_INSTAL.md (ACE-Step 1.5 turbo for ComfyUI)"}
# ComfyUI reads some folders under two names (folder_paths.py): the old one is still accepted in extra_model_paths
FOLDER_ALIASES = {"checkpoints": ("checkpoints",), "diffusion_models": ("diffusion_models", "unet"),
                  "text_encoders": ("text_encoders", "clip"), "vae": ("vae",)}


class MusicChoiceError(ValueError):
    """A choice that cannot be applied (unknown generator, files missing, music not configured)."""


def settings_file(data_dir: Path) -> Path:
    return Path(data_dir) / FILE_NAME


def checkpoint_of(config: dict[str, Any], generator: str) -> str:
    """The checkpoint file of a generator: the configured one when it belongs to that family, else the known name."""
    configured = str(config.get("checkpoint") or "").strip()
    return configured if configured and music_family(config) == generator else DEFAULT_CHECKPOINTS[generator]


def required_files(config: dict[str, Any], generator: str) -> list[tuple[str, str]]:
    """[(ComfyUI model folder, file name)] that the generator needs (the optional 5 Hz LM of 1.5 included when set)."""
    if generator == ACE_STEP_V1:
        return [("checkpoints", checkpoint_of(config, ACE_STEP_V1))]
    extra = ace_step_15_settings(config)
    files = [("diffusion_models", checkpoint_of(config, ACE_STEP_15)),
             ("text_encoders", str(extra["text_encoder"])), ("vae", str(extra["vae"]))]
    if str(extra.get("lm") or "").strip():
        files.append(("text_encoders", str(extra["lm"]).strip()))
    return files


def model_folders(root_dir: Path, folder: str) -> list[Path]:
    """Where ComfyUI looks for one kind of model: its own models/<folder> and the extra_model_paths.yaml entries."""
    names = FOLDER_ALIASES.get(folder, (folder,))
    root = Path(root_dir).expanduser()
    found = [root / "models" / name for name in names]
    extra = root / "extra_model_paths.yaml"
    try:
        entries = yaml_fast.safe_load(extra.read_text(encoding="utf-8")) if extra.is_file() else None
    except (OSError, yaml.YAMLError) as exc:
        logger.warning("Ignoring %s: %s", extra, exc)
        entries = None
    for entry in (entries or {}).values() if isinstance(entries, dict) else ():
        if not isinstance(entry, dict):
            continue
        base = Path(os.path.expanduser(str(entry.get("base_path") or "")))
        if not base.is_absolute():
            base = extra.parent / base
        for name in names:
            for line in str(entry.get(name) or "").splitlines():      # a value may list several folders, one per line
                if line.strip():
                    found.append(base / line.strip())
    return found


def missing_files(config: dict[str, Any], root_dir: Path, generator: str) -> list[str]:
    """The files of the generator that none of ComfyUI's model folders holds, as "<folder>/<file>"."""
    return [f"{folder}/{name}" for folder, name in required_files(config, generator)
            if not any((place / name).is_file() for place in model_folders(root_dir, folder))]


def view(comfyui: Any) -> dict[str, Any]:
    """The form's data: the generator in force, and each generator with its installed state and missing files."""
    config = comfyui.music_model or {}
    generators = []
    for generator in GENERATORS:
        missing = missing_files(config, comfyui.root_dir, generator)
        generators.append({"id": generator, "checkpoint": checkpoint_of(config, generator), "installed": not missing,
                           "missing": missing, "install_docs": INSTALL_DOCS[generator],
                           "default": generator == ACE_STEP_V1})
    return {"configured": bool(config), "current": music_family(config) if config else None,
            "generators": generators}


def validate(comfyui: Any, generator: Any) -> str:
    """The checked generator id; refused when unknown, not installed, or when music is not configured at all."""
    choice = str(generator or "").strip().lower()
    if choice not in GENERATORS:
        raise MusicChoiceError(msg("Unknown music generator: {name}", name=str(generator)))
    if not comfyui.music_model:
        raise MusicChoiceError(msg("music model not configured (comfyui.music_model)"))
    missing = missing_files(comfyui.music_model, comfyui.root_dir, choice)
    if missing:
        raise MusicChoiceError(msg("{name} is not installed: missing {files}", name=choice, files=", ".join(missing)))
    return choice


def apply(comfyui: Any, generator: str) -> None:
    """The running settings follow the choice: checkpoint and family (the other keys of music_model are kept)."""
    config = comfyui.music_model
    config["checkpoint"] = checkpoint_of(config, generator)
    config["family"] = generator


def save(data_dir: Path, comfyui: Any, generator: Any) -> str:
    """Checks the choice, writes it (atomically) and applies it to the running settings."""
    choice = validate(comfyui, generator)
    target = settings_file(data_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"generator": choice}))
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)          # our own temporary file, never a user file
        raise
    apply(comfyui, choice)
    return choice


def load_saved(settings: Any) -> bool:
    """At start: the generator chosen in Settings over the configuration. False = no (usable) file, nothing changed."""
    path = settings_file(settings.paths.data_dir)
    if not path.exists():
        return False
    try:
        choice = validate(settings.comfyui, json.loads(path.read_text(encoding="utf-8")).get("generator"))
    except (OSError, ValueError, AttributeError) as exc:    # MusicChoiceError is a ValueError (files removed since)
        logger.warning("Ignoring %s: %s", path, exc)
        return False
    apply(settings.comfyui, choice)
    return True
