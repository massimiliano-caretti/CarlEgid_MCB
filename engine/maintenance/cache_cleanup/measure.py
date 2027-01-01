"""
How much each item takes on the disk: os.scandir, iterative (no recursion limit), links never followed (a link counts
as itself), a hard-linked file counted once, the allocated blocks (what freeing would give back; st_size where the
system has no block count). Read-only: nothing is opened for writing, nothing changes.

Nothing is measured when the engine starts: the page asks (GET /api/cache-cleanup/sizes), one item after the other,
and the last result of each item is remembered for the engine's lifetime (LAST), so opening the page again shows the
numbers at once while the new measurement streams in.
"""

from __future__ import annotations

import os
import stat
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from engine.maintenance.cache_cleanup import targets as targets_module
from engine.maintenance.cache_cleanup.catalog import INFO, TRAINING, Place


@dataclass
class Size:
    bytes: int = 0
    files: int = 0
    exists: bool = True
    ms: float = 0.0
    measured_at: float = 0.0
    stopped: bool = False            # the walk stopped early (stop() said so): a lower bound

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


LAST: dict[str, dict[str, Any]] = {}     # item id -> its last Size.as_dict()


def _used(info: os.stat_result) -> int:
    blocks = getattr(info, "st_blocks", None)
    return int(blocks) * 512 if blocks is not None else int(info.st_size)


def size_of(path: Path, stop: Callable[[], bool] | None = None, seen: set | None = None) -> Size:
    """The disk use of one file or folder (see the module docstring); stop() is asked between folders."""
    started = time.perf_counter()
    seen = set() if seen is None else seen
    result = Size()
    try:
        info = os.lstat(path)
    except OSError:
        return Size(exists=False, measured_at=time.time())
    result.bytes = _used(info)
    if not stat.S_ISDIR(info.st_mode):
        result.files = 1
    else:
        stack = [os.fspath(path)]
        while stack:
            if stop is not None and stop():
                result.stopped = True
                break
            folder = stack.pop()
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        try:
                            entry_info = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if stat.S_ISDIR(entry_info.st_mode):
                            stack.append(entry.path)
                        else:
                            result.files += 1
                            if entry_info.st_nlink > 1:
                                key = (entry_info.st_dev, entry_info.st_ino)
                                if key in seen:
                                    continue
                                seen.add(key)
                        result.bytes += _used(entry_info)
            except OSError:
                continue
    result.ms = round((time.perf_counter() - started) * 1000, 2)
    result.measured_at = time.time()
    return result


def measure_place(place: Place, stop: Callable[[], bool] | None = None) -> Size:
    """One item: its whole root, or (training) only its regenerable parts; a protected item is not walked."""
    if place.item.mode == INFO or place.protected:
        exists = os.path.lexists(place.root)
        return Size(exists=exists, measured_at=time.time())
    if place.item.mode != TRAINING:
        found = size_of(place.root, stop)
    else:
        started = time.perf_counter()
        found = Size(exists=place.root.exists(), measured_at=time.time())
        seen: set = set()
        for target in targets_module.targets(place, recent_s=0)[0]:
            part = size_of(target, stop, seen)
            found.bytes, found.files = found.bytes + part.bytes, found.files + part.files
            found.stopped = found.stopped or part.stopped
        found.ms = round((time.perf_counter() - started) * 1000, 2)
    LAST[place.item.id] = found.as_dict()
    return found
