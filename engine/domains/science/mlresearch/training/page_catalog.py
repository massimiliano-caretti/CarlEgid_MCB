"""
UNS-1: what the Training page offers to pick, read from this computer only (nothing is downloaded):

  models(settings)    local Hugging Face model folders the plan accepts (config.json + *.safetensors): under
                      paths.models_dir and <training_root>/models, a few levels deep, and (mlresearch.hf_cache_models,
                      on) the Hugging Face hub cache read where it is (model_hub/hf_cache.py: one snapshot per
                      repository, refs/main first, incomplete downloads left out, origin "hf_cache"); PCC-25: the
                      ModelScope cache and LM Studio's models folder the same way (model_hub/app_caches.py, origin
                      "modelscope_cache" / "lmstudio", mlresearch.modelscope_cache_models / lmstudio_models)
  datasets(settings)  folders with train.jsonl (and validation.jsonl) under <training_root> (the exported trajectories
                      included), with their row counts
  configs(settings)   the saved YAML configurations (<training_root>/configs, run_config.py)

The walk is bounded (depth, entries) and the row counts are kept per file size and time, so opening the page again
reads nothing that did not change.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.training import run_config, run_record

MODEL_DEPTH = 3
DATA_DEPTH = 3
MAX_FOUND = 200
MAX_VISITED = 5000                 # folders read at most per walk
CHUNK = 1 << 20
_counts: dict[str, tuple[tuple[int, int], int]] = {}       # file -> ((size, mtime), lines)


# --------------------------------------------------------------------------- #
# A bounded walk
# --------------------------------------------------------------------------- #

def _folders(root: Path, depth: int, wanted, skip: tuple[Path, ...] = ()) -> list[Path]:
    """Folders under root (root included) for which wanted(folder, names) is true, breadth first, bounded; linked
    folders are followed (a models folder of links is common), each real folder once; the folders in skip are not
    entered."""
    found, queue, seen = [], [(Path(root).expanduser(), 0)], set()
    while queue and len(found) < MAX_FOUND and len(seen) < MAX_VISITED:
        folder, level = queue.pop(0)
        try:
            real = folder.resolve()
            with os.scandir(folder) as listing:
                items = [(item.name, item.is_dir()) for item in listing]
        except OSError:
            continue
        if real in seen:
            continue
        seen.add(real)
        names = {name for name, _ in items}
        if wanted(folder, names):
            found.append(folder)
            continue
        if level < depth:
            queue += [(folder / name, level + 1) for name, is_dir in sorted(items)
                      if is_dir and not name.startswith(".") and folder / name not in skip]
    return found


# --------------------------------------------------------------------------- #
# Models
# --------------------------------------------------------------------------- #

def _is_model(folder: Path, names: set[str]) -> bool:
    return "config.json" in names and any(name.endswith(".safetensors") for name in names)


def _model_row(folder: Path) -> dict[str, Any]:
    try:
        config = json.loads((folder / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        config = {}
    size = 0
    for weights in folder.glob("*.safetensors"):
        try:
            size += weights.stat().st_size
        except OSError:
            pass
    parts = folder.parts
    name = folder.name
    if "snapshots" in parts:                                 # the HF cache: models--org--name/snapshots/<sha>
        repo = parts[parts.index("snapshots") - 1]
        name = repo.removeprefix("models--").replace("--", "/")
    return {"path": str(folder), "name": name, "model_type": str(config.get("model_type") or ""),
            "size_gb": round(size / 1e9, 2)}


def _hub(settings: Any) -> Path | None:
    """The Hugging Face hub cache when mlresearch.hf_cache_models is on (None: off)."""
    from engine.domains.science.mlresearch.model_hub import hf_cache

    return hf_cache.hub_root() if hf_cache.enabled(settings) else None


def model_roots(settings: Any) -> list[Path]:
    hub = _hub(settings)
    roots = [Path(str(getattr(settings.paths, "models_dir", "") or "~/models")).expanduser(),
             *([hub] if hub else []), run_record.training_root(settings) / "models"]
    return [root for index, root in enumerate(roots) if root.is_dir() and root not in roots[:index]]


def _cache_row(entry: dict[str, Any]) -> dict[str, Any]:
    return {"path": entry["folder"], "name": entry["repo"], "model_type": entry["model_type"],
            "size_gb": round(entry["size_bytes"] / 1e9, 2), "origin": entry["origin"], "commit": entry["commit"],
            "tokenizer": entry["tokenizer"]}


def models(settings: Any) -> list[dict[str, Any]]:
    from engine.domains.science.mlresearch.model_hub import app_caches, hf_cache

    hub, roots, apps = _hub(settings), model_roots(settings), app_caches.roots(settings)
    skip = (*([hub] if hub else []), *(root for _, root in apps))
    rows = [_model_row(folder) for root in roots if root != hub
            for folder in _folders(root, MODEL_DEPTH, _is_model, skip)]
    if hub and hub in roots:                  # read where it is: one snapshot per repository, complete ones only
        rows += [_cache_row(entry) for entry in hf_cache.entries(hub) if entry["offered"]]
    rows += [_cache_row(entry) for origin, root in apps for entry in app_caches.entries(origin, root)
             if entry["offered"]]
    unique = {row["path"]: row for row in rows}
    return sorted(unique.values(), key=lambda row: row["name"].lower())[:MAX_FOUND]


# --------------------------------------------------------------------------- #
# Datasets
# --------------------------------------------------------------------------- #

def lines(path: Path) -> int:
    """The rows of a JSONL file (its lines), kept per size and time."""
    try:
        stat = path.stat()
    except OSError:
        return 0
    key = (stat.st_size, stat.st_mtime_ns)
    known = _counts.get(str(path))
    if known and known[0] == key:
        return known[1]
    count, last = 0, b"\n"
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK):
            count += chunk.count(b"\n")
            last = chunk[-1:]
    count += last != b"\n" and stat.st_size > 0
    _counts[str(path)] = (key, count)
    return count


def _is_dataset(folder: Path, names: set[str]) -> bool:
    return "train.jsonl" in names


def datasets(settings: Any) -> list[dict[str, Any]]:
    root = run_record.training_root(settings)
    found = _folders(root, DATA_DEPTH, _is_dataset, (run_record.runs_root(settings), root / "models"))
    return [{"path": str(folder), "name": str(folder.relative_to(root)) if folder != root else folder.name,
             "train": lines(folder / "train.jsonl"),
             "validation": lines(folder / "validation.jsonl") if (folder / "validation.jsonl").is_file() else 0}
            for folder in found]


def configs(settings: Any) -> list[dict[str, Any]]:
    return run_config.listing(configs_folder(settings))


def configs_folder(settings: Any) -> Path:
    return run_record.training_root(settings) / run_config.CONFIGS
