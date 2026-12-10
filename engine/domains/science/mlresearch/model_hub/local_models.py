"""
The models already on this computer, for the Model Hub page's "On this computer" tab (UNS-9 / UNS-23): the entries
of the models folder (paths.models_dir), one level deep, with the file kinds each holds and where it came from (the
Hub page's own record or the Hugging Face cache layout). Nothing is read but the folder listings; the scan of an
entry (security/model_scan) runs only when the owner presses Scan.

With mlresearch.hf_cache_models on (the default), the model repositories of the Hugging Face hub cache follow the
folder's entries, read where they are (hf_cache.py: the snapshot refs/main names, "origin": "hf_cache"); those the
Training page lists are among them (it takes only config.json + safetensors). A repository with an incomplete
download is not an entry: it is named under "hf_cache" -> "incomplete", never offered. PCC-25: the ModelScope cache
(mlresearch.modelscope_cache_models) and LM Studio's models folder (mlresearch.lmstudio_models) follow the same way
(app_caches.py: "origin" "modelscope_cache" or "lmstudio", the incomplete ones under that origin's key).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.model_hub import app_caches, hf_cache

MAX_ENTRIES = 400
MAX_LISTED = 300
WEIGHT_KINDS = (".gguf", ".safetensors", ".bin", ".pt", ".pth", ".ckpt", ".onnx", ".pkl", ".npz", ".h5", ".keras")


def models_root(settings: Any) -> Path:
    return Path(str(getattr(settings.paths, "models_dir", "") or "~/models")).expanduser()


def _kinds(folder: Path) -> tuple[list[str], bool]:
    kinds, config = set(), False
    try:
        with os.scandir(folder) as listing:
            for index, item in enumerate(listing):
                if index >= MAX_LISTED:
                    break
                suffix = Path(item.name).suffix.lower()
                if suffix in WEIGHT_KINDS:
                    kinds.add(suffix[1:])
                config = config or item.name == "config.json"
    except OSError:
        pass
    return sorted(kinds), config


def listing(settings: Any) -> dict[str, Any]:
    from engine.security.model_scan.remote_code import source_of

    root = models_root(settings)
    entries = []
    try:
        names = sorted(os.listdir(root), key=str.lower)[:MAX_ENTRIES]
    except OSError:
        names = []
    for name in names:
        if name.startswith("."):
            continue
        path = root / name
        if path.is_dir():
            kinds, config = _kinds(path)
            source = source_of(path)
            # downloaded by CarlEgid's Hub: the only models it may move to the Trash (local_trash.py)
            entries.append({"name": name, "path": str(path), "folder": True, "kinds": kinds, "config": config,
                            "source": source, "trashable": source.get("from") == ".carlegid_source.json"})
        elif path.suffix.lower() in WEIGHT_KINDS:
            entries.append({"name": name, "path": str(path), "folder": False, "kinds": [path.suffix.lower()[1:]],
                            "config": False, "source": {}})
    result: dict[str, Any] = {"root": str(root), "entries": entries}
    if hf_cache.enabled(settings):
        cache = cache_listing(hf_cache.hub_root(), {entry["path"] for entry in entries})
        entries += cache.pop("entries")
        result["hf_cache"] = cache
    for origin, root in app_caches.roots(settings):
        cache = cache_listing(root, {entry["path"] for entry in entries}, origin)
        entries += cache.pop("entries")
        result[origin] = cache
    return result


def cache_listing(hub: Path, listed: set[str], origin: str = hf_cache.ORIGIN) -> dict[str, Any]:
    """{"root", "entries": the complete model repositories as entries, "incomplete": the others (not offered)}."""
    complete, incomplete = [], []
    found = hf_cache.entries(hub) if origin == hf_cache.ORIGIN else app_caches.entries(origin, hub)
    for entry in found:
        if entry["folder"] in listed:
            continue
        if entry["incomplete"]:
            incomplete.append({"repo": entry["repo"], "commit": entry["commit"], "folder": entry["folder"]})
            continue
        complete.append({"name": entry["repo"], "path": entry["folder"], "folder": True, "kinds": entry["kinds"],
                         "config": entry["config"], "tokenizer": entry["tokenizer"], "size": entry["size_bytes"],
                         "origin": origin, "source": {"repo": entry["repo"], "revision": entry["commit"],
                                                      "from": app_caches.FROM.get(origin, "huggingface cache")}})
    return {"root": str(hub), "entries": complete, "incomplete": incomplete}
