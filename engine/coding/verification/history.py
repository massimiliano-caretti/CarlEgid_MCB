"""
Per-project memory of the verification: measured durations and cached baselines.

  durations   seconds per test file / package and of the whole suite (latest measurements, smoothed):
              they make the time budget adaptive (the full suite runs only when its estimate fits)
  baselines   pre-existing test outcomes keyed by a content hash of the source and test files: the
              baseline of an unchanged project is never run twice

Stored as JSON in <data>/verification/history/<hash of the project path>.json (in memory when no folder; a temporary
chat's turn reads it and keeps its own measurements in memory only).

One instance per project file (`ProjectHistory.for_project`): two chats verifying the same project update the same
object, so neither save drops the other's measurements (before, each session had its own copy and the last save won).
The registry holds weak references, so a history no session uses any more is released. `save_async` serialises on
the event loop (a consistent snapshot: the loop is the only writer) and writes the file in a worker thread; a slower
older write never replaces a newer one (generation numbers).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import weakref
from pathlib import Path
from typing import Any

from engine.coding.workspace.worktrees import file_hash, walk_project

logger = logging.getLogger(__name__)

# every file of the project takes part in the content hash except these binaries (images, archives, media, fonts,
# compiled objects): any source, test, fixture, manifest or configuration change must invalidate a cached baseline
BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".tif", ".tiff", ".psd", ".pdf", ".zip",
                   ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".tar", ".whl", ".jar", ".war", ".exe", ".dll",
                   ".dylib", ".so", ".o", ".a", ".lib", ".obj", ".class", ".pyc", ".pyo", ".wasm", ".mp3", ".mp4",
                   ".wav", ".ogg", ".flac", ".mov", ".avi", ".mkv", ".webm", ".woff", ".woff2", ".ttf", ".otf",
                   ".eot", ".bin", ".pt", ".pth", ".onnx", ".safetensors", ".gguf", ".npy", ".npz", ".pkl"}
MAX_HASHED_FILES = 20000            # beyond this no content hash: the baseline cache is disabled for the project
LARGE_FILE_BYTES = 5 * 1024 * 1024  # larger files take part with size and modification time (not read)
MAX_BASELINES = 6
SMOOTHING = 0.5                     # new measurement weight


def _is_binary(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return b"\0" in handle.read(8192)
    except OSError:
        return True


def content_hash(root: Path) -> str:
    """Hash of every non-binary file of the project (paths and contents); "" = too many files, do not cache."""
    digest = hashlib.sha1()
    count = 0
    for relative in walk_project(root):
        if relative.suffix.lower() in BINARY_SUFFIXES:
            continue
        path = root / relative
        try:
            stat = path.stat()
            if stat.st_size > LARGE_FILE_BYTES:
                fingerprint = f"size={stat.st_size},mtime={stat.st_mtime_ns}"
            elif _is_binary(path):
                continue
            else:
                fingerprint = file_hash(path)
            digest.update(f"{relative.as_posix()}\0{fingerprint}\n".encode())
        except OSError:
            continue
        count += 1
        if count > MAX_HASHED_FILES:
            return ""                     # a partial hash would miss changes: no cached baseline at all
    digest.update(str(count).encode())
    return digest.hexdigest()


def _history_file(store_dir: Path, root: Path) -> Path:
    return store_dir / f"{hashlib.sha1(str(root.resolve()).encode()).hexdigest()[:16]}.json"


class ProjectHistory:
    _locks: dict[str, threading.Lock] = {}
    _shared: "weakref.WeakValueDictionary[str, ProjectHistory]" = weakref.WeakValueDictionary()
    _shared_guard = threading.Lock()

    @classmethod
    def for_project(cls, store_dir: Path | None, root: Path, keep: bool = True) -> "ProjectHistory":
        """
        The history every session of this project shares (a private in-memory one without a store folder). keep=False
        (a temporary chat's turn): a private copy of the project's file, read once and never saved.
        """
        if not store_dir:
            return cls(store_dir, root)
        if not keep:
            history = cls(store_dir, root)
            history._path = None                      # save() and save_async() write nothing
            return history
        key = str(_history_file(store_dir, root))
        with cls._shared_guard:
            history = cls._shared.get(key)
            if history is None:
                history = cls(store_dir, root)
                cls._shared[key] = history
            return history

    def __init__(self, store_dir: Path | None, root: Path):
        self.root = root
        self._path = _history_file(store_dir, root) if store_dir else None
        self._lock = self._locks.setdefault(str(self._path), threading.Lock())
        self._generation = 0                          # snapshots taken (on the event loop)
        self._written = 0                             # newest snapshot on disk
        self.data: dict[str, Any] = {"durations": {}, "full": {}, "overhead": {}, "full_timeout": {}, "baselines": {}}
        if self._path and self._path.is_file():
            try:
                loaded = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    for key in self.data:
                        if isinstance(loaded.get(key), dict):
                            self.data[key] = loaded[key]
            except (OSError, ValueError) as exc:
                logger.info("Verification history not read (%s): starting empty", exc)

    def _snapshot(self) -> tuple[str, int]:
        self._generation += 1
        return json.dumps(self.data), self._generation

    def _write(self, text: str, generation: int) -> None:
        with self._lock:
            if generation <= self._written:           # a newer snapshot is already on disk
                return
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                temporary = self._path.with_suffix(".tmp")
                temporary.write_text(text, encoding="utf-8")
                temporary.replace(self._path)
                self._written = generation
            except OSError as exc:
                logger.warning("Verification history not saved: %s", exc)

    def save(self) -> None:
        if self._path:
            self._write(*self._snapshot())

    async def save_async(self) -> None:
        """Same as save() without blocking the event loop on the file write."""
        if self._path:
            await asyncio.to_thread(self._write, *self._snapshot())

    # ------------------------------------------------------------------ #
    # Durations
    # ------------------------------------------------------------------ #

    @staticmethod
    def _smooth(previous: float | None, value: float) -> float:
        return value if previous is None else (1 - SMOOTHING) * previous + SMOOTHING * value

    def record_run(self, framework: str, items: list[str], durations: dict[str, float], wall_s: float,
                   full: bool, timed_out: bool, some_tests: bool = False) -> None:
        """Measurements of a finished run: per item (file/package) and whole-run overhead or suite time.
        some_tests: only some tests of the files ran (a rerun by id): their times are not the files' (review 2026-10-29)."""
        if timed_out:
            if full:
                self.data["full_timeout"][framework] = max(wall_s, self.data["full_timeout"].get(framework, 0))
            return
        per_item = self.data["durations"].setdefault(framework, {})
        for item, seconds in durations.items() if not some_tests else ():
            per_item[item] = round(self._smooth(per_item.get(item), seconds), 3)
        measured = sum(durations.get(item, 0.0) for item in items) if items else sum(durations.values())
        overhead = max(0.2, wall_s - measured)
        self.data["overhead"][framework] = round(self._smooth(self.data["overhead"].get(framework), overhead), 3)
        if not durations and items and not full:          # no per-item times: spread the wall time over the items
            for item in items:
                per_item[item] = round(self._smooth(per_item.get(item), wall_s / len(items)), 3)
        if full:
            self.data["full"][framework] = round(self._smooth(self.data["full"].get(framework), wall_s), 3)
            self.data["full_timeout"].pop(framework, None)

    def estimate(self, framework: str, items: list[str]) -> float | None:
        """Seconds for a selection; None when nothing is known yet."""
        per_item = self.data["durations"].get(framework, {})
        overhead = self.data["overhead"].get(framework)
        if not per_item and overhead is None:
            return None
        known = [per_item[i] for i in items if i in per_item]
        average = (sum(per_item.values()) / len(per_item)) if per_item else 1.0
        return (overhead or 1.0) + sum(known) + average * (len(items) - len(known))

    def estimate_full(self, framework: str, test_files: int) -> float | None:
        """Seconds for the whole suite: measured, else extrapolated from the per-file times; None = unknown."""
        if framework in self.data["full"]:
            return float(self.data["full"][framework])
        if framework in self.data["full_timeout"]:
            return float(self.data["full_timeout"][framework]) * 1.5      # at least that long
        per_item = self.data["durations"].get(framework, {})
        if not per_item:
            return None
        average = sum(per_item.values()) / len(per_item)
        return (self.data["overhead"].get(framework) or 1.0) + average * max(test_files, len(per_item))

    # ------------------------------------------------------------------ #
    # Baselines
    # ------------------------------------------------------------------ #

    def baseline(self, digest: str, framework: str) -> dict[str, Any] | None:
        if not digest:
            return None                                    # content not hashed (too many files): no cache
        entry = self.data["baselines"].get(digest)
        return entry if entry and entry.get("framework") == framework else None

    def store_baseline(self, digest: str, framework: str, statuses: dict[str, str], items: list[str], full: bool,
                       failures: dict[str, str] | None = None,
                       failing_lines: dict[str, list[str] | None] | None = None) -> dict[str, Any]:
        """Adds a baseline run to the entry of this content (selections of the same content accumulate).
        failing_lines: what a run without test names reported (opaque_failures.py)."""
        lines = {label: found for label, found in (failing_lines or {}).items() if found is not None}
        if not digest:
            return {"framework": framework, "statuses": dict(statuses), "items": sorted(items), "full": full,
                    "failures": {}, "failing_lines": lines}        # content not hashed: nothing to key the cache with
        baselines = self.data["baselines"]
        entry = baselines.get(digest) if (baselines.get(digest) or {}).get("framework") == framework else None
        if entry is None:
            entry = {"framework": framework, "statuses": {}, "items": [], "full": False, "failures": {}}
        entry["statuses"].update(statuses)
        entry["items"] = sorted(set(entry["items"]) | set(items))
        entry["full"] = entry["full"] or full
        entry["failures"].update({k: v[:600] for k, v in (failures or {}).items()})
        entry.setdefault("failing_lines", {}).update(lines)
        baselines.pop(digest, None)
        baselines[digest] = entry                          # most recent last
        for old in list(baselines)[:-MAX_BASELINES]:
            baselines.pop(old, None)
        return entry
