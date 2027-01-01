"""
The exact paths an item frees, and the check every one of them passes before it moves to the Trash.

check_target() refuses (with the reason) anything that is:
  - a link (the link itself would move, or worse, what it points to would be walked);
  - not its item's root or inside it, once resolved (a forged or a linked path leading elsewhere);
  - inside a models folder, or holding one, or holding the data folder, the home folder or "/";
  - for a data-folder item, outside that item's own store.
Nothing else ever reaches Trash.keep: the page names items, never paths.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from engine.core.i18n import mark
from engine.maintenance.cache_cleanup import catalog
from engine.maintenance.cache_cleanup.catalog import CHILDREN, INFO, TRAINING, WHOLE, Place

TRAINING_DEPTH = 6                   # how deep data/training is searched for checkpoints / merged / gguf


def _inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def check_target(target: Path, place: Place, settings: Any) -> str:
    """'' when `target` may move to the Trash for `place`, otherwise why not."""
    if place.protected or place.item.mode == INFO:
        return place.protected or mark("Models are never freed here")
    if not os.path.isabs(target):
        return mark("Not an absolute path")
    if os.path.islink(target) or os.path.islink(place.root):
        return mark("A link: left where it is")
    if not os.path.lexists(target):
        return mark("No longer there")
    try:
        resolved, root = Path(target).resolve(), place.root.resolve()
        data_dir, home = Path(settings.paths.data_dir).resolve(), Path.home().resolve()
    except (OSError, RuntimeError):
        return mark("The path cannot be read")
    if not _inside(resolved, root):
        return mark("Outside the place this item frees")
    if place.item.store and (resolved == data_dir or data_dir not in resolved.parents
                             or resolved.relative_to(data_dir).parts[0] != place.item.store):
        return mark("Outside the place this item frees")
    if any(_inside(resolved, folder) or _inside(folder, resolved) for folder in catalog.protected_roots(settings)):
        return mark("Inside a models folder: never freed here")
    if resolved in (Path("/"), home) or _inside(data_dir, resolved) or _inside(home, resolved):
        return mark("Holds the data folder or the home folder")
    return ""


def _recent(path: Path, now: float, recent_s: float) -> bool:
    try:
        return now - os.lstat(path).st_mtime < recent_s
    except OSError:
        return False


def _training(root: Path) -> list[Path]:
    """The regenerable parts of data/training (the manifest's skip_any folders and skip_suffixes files)."""
    names, suffixes = catalog.training_skips()
    found: list[Path] = []
    stack = [(root, 0)]
    while stack:
        folder, depth = stack.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name in names:
                            found.append(Path(entry.path))
                        elif depth < TRAINING_DEPTH:
                            stack.append((Path(entry.path), depth + 1))
                    elif entry.name.endswith(suffixes):
                        found.append(Path(entry.path))
        except OSError:
            continue
    return sorted(found)


def targets(place: Place, now: float | None = None, recent_s: float = catalog.RECENT_S) -> tuple[list[Path], int]:
    """(the paths this item would move, how many were left because they are in use: written in the last recent_s)."""
    root, mode = place.root, place.item.mode
    if mode == INFO or place.protected or not os.path.lexists(root) or os.path.islink(root):
        return [], 0
    now = time.time() if now is None else now
    if mode == WHOLE:
        if root.is_file() and _recent(root, now, recent_s):
            return [], 1
        return [root], 0
    if mode == CHILDREN:
        try:
            found = sorted(root.iterdir())
        except OSError:
            return [], 0
    elif mode == TRAINING:
        found = _training(root)
    else:
        return [], 0
    kept = [path for path in found if _recent(path, now, recent_s)]
    return [path for path in found if path not in kept], len(kept)
