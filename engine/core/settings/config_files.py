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
# "section.key" of the last local overlay read that this version does not know (written by a newer version, or a
# typo): dropped instead of stopping the engine, logged, and listed by the doctor's settings row
IGNORED_LOCAL_KEYS: list[str] = []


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
    IGNORED_LOCAL_KEYS.clear()
    if overlay is None:
        return raw
    return merge_config(raw, without_unknown(without_retired(overlay, known=raw), base=raw, path=local))


def without_unknown(overlay: dict, base: dict, path: Path) -> dict:
    """The local overlay without the keys of known sections that this version does not know: an overlay written for
    a newer version (the owner went back one version, or set a newer option early) must not stop an older engine
    (docs/UPDATES.md: readable by the previous version). A key the versioned file holds too is kept, so the loader
    still names a typo of settings.yaml itself. Each dropped key: one warning and IGNORED_LOCAL_KEYS."""
    from engine.core.settings.loading import unknown_keys

    _sections, unknown = unknown_keys(overlay)
    drop = [name for name in unknown if name.split(".", 1)[1] not in (base.get(name.split(".", 1)[0]) or {})]
    if not drop:
        return overlay
    import logging

    IGNORED_LOCAL_KEYS.extend(drop)
    logging.getLogger("engine.core.settings").warning(
        "%s: settings this version does not know (a newer version's, or a typo), ignored: %s", path, ", ".join(drop))
    out = dict(overlay)
    for name in drop:
        section, key = name.split(".", 1)
        out[section] = {k: v for k, v in out[section].items() if k != key}
    return out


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
    if found and _store_stub(found):
        found = _python_beside_the_stub(text)
    return Path(found) if found else Path(text)


# Python names whose Windows App Execution Alias may be the Microsoft Store installer instead of a Python
_PYTHON_NAMES = ("python", "python3", "python.exe", "python3.exe")


def _windows() -> bool:
    import sys

    return sys.platform.startswith("win")


def _store_stub(found: str) -> bool:
    """A python / python3 found in %LOCALAPPDATA%\\Microsoft\\WindowsApps that only opens the Microsoft Store (exit
    9009, no Python runs): the alias of a Python really installed from the Store has its
    PythonSoftwareFoundation.Python.3.x folder beside it."""
    if not _windows():
        return False
    path = Path(found)
    if path.parent.name.lower() != "windowsapps" or path.name.lower() not in _PYTHON_NAMES:
        return False
    return not any(path.parent.glob("PythonSoftwareFoundation.Python.*"))


def _python_beside_the_stub(name: str) -> str:
    """The same Python name on the PATH without the WindowsApps folder, then "python", else the Python running
    CarlEgid (an interpreter that runs, instead of a stub that opens the Store)."""
    import shutil
    import sys

    folders = os.pathsep.join(folder for folder in os.environ.get("PATH", "").split(os.pathsep)
                              if Path(folder).name.lower() != "windowsapps")
    for candidate in dict.fromkeys((name, "python")):
        found = shutil.which(candidate, path=folders)
        if found:
            return found
    return sys.executable
