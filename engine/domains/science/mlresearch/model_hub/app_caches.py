"""
PCC-25: the models other apps keep on this computer, READ ONLY, the way hf_cache.py reads the Hugging Face cache: the
ModelScope cache and LM Studio's models folder. The Training page's catalogue (training/page_catalog.py) and the
Model Hub's "On this computer" tab (local_models.py) list them where they are; nothing in them is copied, moved,
written or deleted, and no weight file is opened (config.json only, for the model type).

  modelscope_root()   MODELSCOPE_CACHE, else ~/.cache/modelscope/hub (ModelScope's own order, the same on Linux,
                      macOS and Windows). Layout: <root>/models/<org>/<name>/ (the older <root>/<org>/<name>/ too),
                      a "." of the model's name written "___" (Qwen2___5-7B is Qwen2.5-7B); a download still running
                      or cut sits in <root>/._____temp/ (or <root>/models/._____temp/) and is not an entry.
  lmstudio_root()     CARLEGID_LMSTUDIO_MODELS (CarlEgid's own override: LM Studio has no variable for it), else the
                      downloadsFolder of LM Studio's settings.json, else <home>/models, where <home> is the folder
                      ~/.lmstudio-home-pointer names, else ~/.lmstudio (all systems); else the older
                      ~/.cache/lm-studio/models. Layout: <root>/<publisher>/<model>/ (GGUF files, or an MLX folder).
  entries(origin, root)  one entry per model folder, shaped as hf_cache's: repo, folder, size_bytes (each file once,
                      by device and inode: two names of one file are one), kinds, config, tokenizer, model_type,
                      incomplete (a partial file: *.part, *.download, *.downloading, *.incomplete, *.tmp, or the
                      model's folder in ModelScope's temp folder), offered (config.json + safetensors, not
                      incomplete, not MLX-quantised: what the Training page may use), origin.

Each model folder is read again only when its time changes (kept in memory), like hf_cache.py.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.model_hub import hf_cache

MODELSCOPE, LMSTUDIO = "modelscope_cache", "lmstudio"
SWITCHES = {MODELSCOPE: "modelscope_cache_models", LMSTUDIO: "lmstudio_models"}
FROM = {MODELSCOPE: "modelscope cache", LMSTUDIO: "lm studio"}
MODELSCOPE_TEMP = "._____temp"
DOT = "___"
PARTIAL = (".part", ".download", ".downloading", ".incomplete", ".tmp")
SKIPPED = {"models", "datasets", "hub", MODELSCOPE_TEMP}     # old ModelScope layout: not organisations
MAX_MODELS = 400
_known: dict[str, tuple[tuple, dict[str, Any] | None]] = {}     # model folder -> (its times, its entry)
_lock = threading.Lock()


def enabled(settings: Any, origin: str) -> bool:
    """mlresearch.modelscope_cache_models / lmstudio_models (on when the settings do not say)."""
    return bool(getattr(getattr(settings, "mlresearch", None), SWITCHES[origin], True))


def _home(home: Path | None) -> Path:
    return Path(home) if home is not None else Path.home()


def modelscope_root(environ: dict[str, str] | None = None, home: Path | None = None) -> Path:
    env = os.environ if environ is None else environ
    if env.get("MODELSCOPE_CACHE"):
        return Path(env["MODELSCOPE_CACHE"]).expanduser()
    return _home(home) / ".cache" / "modelscope" / "hub"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def lmstudio_home(home: Path | None = None) -> Path:
    """The folder ~/.lmstudio-home-pointer names (when it is one), else ~/.lmstudio."""
    base = _home(home)
    try:
        pointed = Path((base / ".lmstudio-home-pointer").read_text(encoding="utf-8").strip()).expanduser()
    except (OSError, UnicodeDecodeError, ValueError):
        pointed = None
    return pointed if pointed and pointed.is_dir() else base / ".lmstudio"


def lmstudio_root(environ: dict[str, str] | None = None, home: Path | None = None) -> Path:
    env = os.environ if environ is None else environ
    if env.get("CARLEGID_LMSTUDIO_MODELS"):
        return Path(env["CARLEGID_LMSTUDIO_MODELS"]).expanduser()
    studio = lmstudio_home(home)
    older = _home(home) / ".cache" / "lm-studio"
    for folder in (studio, older):
        chosen = str(_read_json(folder / "settings.json").get("downloadsFolder") or "")
        if chosen and Path(chosen).expanduser().is_dir():
            return Path(chosen).expanduser()
    for candidate in (studio / "models", older / "models"):
        if candidate.is_dir():
            return candidate
    return studio / "models"


def roots(settings: Any) -> list[tuple[str, Path]]:
    """(origin, its folder) of every app cache that is switched on and exists."""
    found = [(origin, root()) for origin, root in ((MODELSCOPE, modelscope_root), (LMSTUDIO, lmstudio_root))
             if enabled(settings, origin)]
    return [(origin, root) for origin, root in found if root.is_dir()]


# --------------------------------------------------------------------------- #
# One model folder
# --------------------------------------------------------------------------- #

def _subfolders(folder: Path) -> list[str]:
    try:
        with os.scandir(folder) as listing:
            return sorted(item.name for item in listing if item.is_dir() and not item.name.startswith("."))
    except OSError:
        return []


def _times(folder: Path, temp: Path | None) -> tuple:
    return tuple(hf_cache._mtime(path) for path in (folder, temp) if path is not None)


def _has_content(folder: Path | None) -> bool:
    if folder is None:
        return False
    try:
        with os.scandir(folder) as listing:
            return any(True for _ in listing)
    except OSError:
        return False


def folder_entry(folder: Path, repo: str, origin: str, temp: Path | None = None) -> dict[str, Any] | None:
    """The entry of one model folder (None: no model file in it). temp: its folder among unfinished downloads."""
    files, truncated = hf_cache._files(folder)
    names = [name for name in files if not Path(name).name.startswith(".")]
    kinds = sorted({Path(name).suffix.lower()[1:] for name in names
                    if Path(name).suffix.lower() in hf_cache.WEIGHT_KINDS})
    top = {name for name in names if os.sep not in name}
    config = "config.json" in top and files.get("config.json") is not None
    if not kinds and not config:
        return None
    seen, size = set(), 0
    for stat in files.values():
        if stat is not None and (stat.st_dev, stat.st_ino) not in seen:
            seen.add((stat.st_dev, stat.st_ino))
            size += stat.st_size
    partial = sorted(name for name in names if name.lower().endswith(PARTIAL))
    missing = sorted(name for name, stat in files.items() if stat is None)
    incomplete = bool(partial or missing) or _has_content(temp)
    mlx = config and "quantization" in _read_json(folder / "config.json")
    safetensors = "safetensors" in kinds
    return {"repo": repo, "commit": "", "ref": "", "folder": str(folder), "size_bytes": size,
            "safetensors": safetensors, "config": config, "tokenizer": bool(top & set(hf_cache.TOKENIZER_FILES)),
            "kinds": kinds, "model_type": hf_cache._model_type(folder) if config else "", "incomplete": incomplete,
            "missing": (partial + missing)[:20], "truncated": truncated,
            "offered": config and safetensors and not incomplete and not mlx, "origin": origin}


def _entry(folder: Path, repo: str, origin: str, temp: Path | None) -> dict[str, Any] | None:
    times = _times(folder, temp)
    with _lock:
        known = _known.get(str(folder))
    if known and known[0] == times:
        return known[1]
    entry = folder_entry(folder, repo, origin, temp)
    with _lock:
        _known[str(folder)] = (times, entry)
    return entry


# --------------------------------------------------------------------------- #
# The two apps
# --------------------------------------------------------------------------- #

def _modelscope_folders(root: Path) -> list[tuple[Path, str, Path | None]]:
    """(model folder, repo id, its temp folder) in both layouts, the newer one first."""
    found, seen = [], set()
    for base in (root / "models", root):
        temp = next((path for path in (base / MODELSCOPE_TEMP, root / MODELSCOPE_TEMP) if path.is_dir()), None)
        for org in _subfolders(base):
            if base == root and org in SKIPPED:
                continue
            for name in _subfolders(base / org):
                repo = f"{org}/{name}".replace(DOT, ".")
                if repo not in seen:
                    seen.add(repo)
                    pending = [temp / org / name, temp / repo] if temp else []      # as stored, or by its id
                    found.append((base / org / name, repo, next((p for p in pending if p.is_dir()), None)))
    return found


def _lmstudio_folders(root: Path) -> list[tuple[Path, str, Path | None]]:
    return [(root / publisher / name, f"{publisher}/{name}", None)
            for publisher in _subfolders(root) for name in _subfolders(root / publisher)]


def entries(origin: str, root: Path | None = None) -> list[dict[str, Any]]:
    """Every model folder of that app's cache, by repo id (incomplete ones included, flagged)."""
    root = Path(root) if root is not None else (modelscope_root() if origin == MODELSCOPE else lmstudio_root())
    folders = (_modelscope_folders if origin == MODELSCOPE else _lmstudio_folders)(root)[:MAX_MODELS]
    found = [entry for folder, repo, temp in folders if (entry := _entry(folder, repo, origin, temp)) is not None]
    return sorted(found, key=lambda entry: entry["repo"].lower())


def forget() -> None:
    """Drops what was kept (tests)."""
    with _lock:
        _known.clear()
