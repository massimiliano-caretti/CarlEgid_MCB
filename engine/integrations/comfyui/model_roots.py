"""
The folders ComfyUI scans for models: <root_dir>/models and every folder its extra_model_paths.yaml adds (plus the
files named by --extra-model-paths-config in comfyui.extra_args). Read only, from the files on disk.

ComfyUI caches the listing of each scanned folder (and of its subfolders) with the folder's modification time: a
folder removed while it runs breaks the validation of every loader node until it restarts (self_heal.py).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import yaml

from engine.core import yaml_fast

logger = logging.getLogger(__name__)

CONFIG_FILE = "extra_model_paths.yaml"
CONFIG_FLAG = "--extra-model-paths-config"
NOT_FOLDERS = {"base_path", "is_default"}         # the keys of an entry that name no model folder


def _expand(path: Any) -> Path:
    return Path(os.path.expanduser(str(path)))


def config_files(settings: Any) -> list[Path]:
    """ComfyUI's own extra_model_paths.yaml and those its command line adds (comfyui.extra_args)."""
    root = _expand(settings.root_dir)
    found = [root / CONFIG_FILE]
    args = [str(arg) for arg in getattr(settings, "extra_args", None) or []]
    for index, arg in enumerate(args):
        if arg == CONFIG_FLAG:
            for value in args[index + 1:]:
                if value.startswith("--"):
                    break
                found.append(_expand(value) if _expand(value).is_absolute() else root / value)
        elif arg.startswith(CONFIG_FLAG + "="):
            found.append(_expand(arg.split("=", 1)[1]))
    return found


def _folders_of(config: Path) -> list[Path]:
    try:
        entries = yaml_fast.safe_load(config.read_text(encoding="utf-8")) if config.is_file() else None
    except (OSError, yaml.YAMLError) as exc:
        logger.warning("Ignoring %s: %s", config, exc)
        return []
    found = []
    for entry in entries.values() if isinstance(entries, dict) else ():
        if not isinstance(entry, dict):
            continue
        base = _expand(entry.get("base_path") or "")
        if not base.is_absolute():
            base = config.parent / base
        for key, value in entry.items():
            if key in NOT_FOLDERS or not isinstance(value, str):
                continue
            found += [base / line.strip() for line in value.splitlines() if line.strip()]    # one folder per line
    return found


def model_roots(settings: Any) -> list[Path]:
    """Every folder ComfyUI scans for models, absolute (missing ones too: the listing may still hold them)."""
    roots = [_expand(settings.root_dir) / "models"]
    for config in config_files(settings):
        roots += _folders_of(config)
    return list(dict.fromkeys(Path(os.path.abspath(root)) for root in roots))


def touches_models(path: Path | str, roots: list[Path]) -> bool:
    """The path is a model folder, lies inside one or holds one (removing it changes what ComfyUI cached)."""
    target = Path(os.path.abspath(_expand(path)))
    return any(target == root or target.is_relative_to(root) or root.is_relative_to(target) for root in roots)
