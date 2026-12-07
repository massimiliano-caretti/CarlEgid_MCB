"""
Where the configuration lives and how it is read: settings.yaml + the local file, merged; path and executable
resolution.
"""

from __future__ import annotations

import os
from pathlib import Path

from engine.core import yaml_fast
from engine.core.legacy_ids import LOCAL_SECTION, enabled_in, migrate_settings


# ---------------------------------------------------------------------------
# Base paths
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "settings.yaml"
# Machine- and person-specific values (paths of models, environments, voices...): a file next to the configuration,
# never versioned, merged over it (CARLEGID_LOCAL_CONFIG names another file)
LOCAL_CONFIG_SUFFIX = ".local"


def local_config_path(config_path: Path) -> Path:
    """The local overlay of a configuration file: settings.yaml -> settings.local.yaml (or CARLEGID_LOCAL_CONFIG)."""
    override = os.environ.get("CARLEGID_LOCAL_CONFIG")
    if override:
        return Path(os.path.expanduser(override))
    return config_path.with_name(f"{config_path.stem}{LOCAL_CONFIG_SUFFIX}{config_path.suffix}")


def merge_config(base: dict, overlay: dict) -> dict:
    """Deep merge: mappings are merged key by key, any other value (lists included) of the overlay replaces the base."""
    merged = dict(base)
    for key, value in (overlay or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_config(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_raw_config(config_path: Path) -> dict:
    """The configuration as a dict: the file (versioned defaults) with its local overlay merged over it. The overlay
    loses the sections and keys nothing reads any more (engine/core/settings/retired.py); with storage.legacy_persons
    on, each file is read as before instead (a legacy section name, engine/core/legacy_ids.py migrate_settings)."""
    from engine.core.settings.retired import without_retired

    raw = yaml_fast.safe_load(config_path.read_text(encoding="utf-8")) if config_path.exists() else {}
    local = local_config_path(config_path)
    overlay = None
    if local.exists():
        overlay = yaml_fast.safe_load(local.read_text(encoding="utf-8")) or {}
        if not isinstance(overlay, dict):
            raise ValueError(f"{local}: the local configuration must be a mapping")
    if enabled_in(raw, overlay):
        raw = migrate_settings(raw)
        return merge_config(raw or {}, migrate_settings(overlay)) if overlay is not None else raw or {}
    raw = {key: value for key, value in raw.items() if key != LOCAL_SECTION} if isinstance(raw, dict) else {}
    return merge_config(raw, without_retired(overlay, known=raw)) if overlay is not None else raw


def resolve_path(raw: str | os.PathLike) -> Path:
    """Expands '~' and makes absolute the paths relative to the project root."""
    path = Path(os.path.expanduser(str(raw)))
    return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()


def resolve_executable(raw: str | os.PathLike) -> Path:
    """
    An executable setting: a bare command name ("python3", "pip") is looked up on the PATH (kept as written when it
    is not found there); anything with a folder in it is a path (resolve_path). A bare name is never a file of the
    project folder: "python3" must not become <project>/python3.
    """
    text = os.path.expanduser(str(raw))
    if os.sep in text or (os.altsep and os.altsep in text):
        return resolve_path(text)
    import shutil

    found = shutil.which(text)
    return Path(found) if found else Path(text)
