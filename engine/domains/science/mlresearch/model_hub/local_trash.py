"""
A model downloaded by CarlEgid's Model Hub, moved to the Trash from the Hub page (2026-11-28, owner: "Cestino +
conferma"; TODO OWN-3, UNS-D4).

Only a folder of the models folder that CarlEgid itself downloaded can go: it holds the Hub's record
(.carlegid_source.json, engine/security/model_scan/remote_code.py). Every other model is never offered nor accepted:
the models someone put there by hand, a shared models folder, the Hugging Face cache, Ollama's own store.

  preview(settings, name)          what would go: {name, path, files, bytes} (NotTrashable otherwise)
  to_trash(services, name, size)   moves the folder to the Trash (engine/storage/trash.py), only when `size` is the
                                   byte count the confirmation showed (the folder did not change since); restorable
                                   from the Trash until it expires. A folder too large to keep across file systems is
                                   refused, never deleted.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from engine.core.service_views import SettingsView

MAX_LISTED_FILES = 40


class NotTrashable(LookupError):
    """Not a model CarlEgid downloaded, or it changed since the confirmation."""


def _folder(settings: Any, name: str) -> Path:
    from engine.domains.science.mlresearch.model_hub.local_models import models_root
    from engine.security.model_scan.remote_code import SOURCE_FILE, source_of

    root = models_root(settings).resolve()
    if not name or name.startswith(".") or "/" in name or "\\" in name:
        raise NotTrashable(f"{name}: not a model of the models folder")
    folder = (root / name)
    if folder.is_symlink() or not folder.is_dir() or folder.resolve().parent != root:
        raise NotTrashable(f"{name}: not a model folder of {root}")
    if source_of(folder).get("from") != SOURCE_FILE:
        raise NotTrashable(f"{name}: not downloaded by CarlEgid's Model Hub, so CarlEgid never removes it")
    return folder


def _files(folder: Path) -> tuple[list[str], int]:
    names, total = [], 0
    for base, _dirs, files in os.walk(folder):
        for file in files:
            path = Path(base) / file
            try:
                total += path.stat().st_size
            except OSError:
                continue
            names.append(str(path.relative_to(folder)))
    return sorted(names), total


def preview(settings: Any, name: str) -> dict[str, Any]:
    folder = _folder(settings, name)
    files, total = _files(folder)
    return {"name": name, "path": str(folder), "files": files[:MAX_LISTED_FILES], "file_count": len(files),
            "bytes": total}


def to_trash(services: SettingsView, name: str, size: int) -> dict[str, Any]:
    from engine.storage.trash import Trash

    folder = _folder(services.settings, name)
    _, total = _files(folder)
    if total != int(size):
        raise NotTrashable(f"{name} changed since the confirmation ({total} bytes now): confirm again")
    entry = Trash.for_services(services).keep(folder, reason="a downloaded model the owner removed from the Model Hub",
                                              source="model_hub")
    if entry is None:
        raise NotTrashable(f"{name} cannot be kept in the Trash (too large to copy to another disk): nothing removed")
    return {"name": name, "entry_id": entry.id, "bytes": total}


__all__ = ["NotTrashable", "preview", "to_trash"]
