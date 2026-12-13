"""
Grading at the cap (docs/BENCH_OPENHANDS.md, fairness): when a task's time budget runs out, the arm is told to stop
(CarlEgid: POST /api/chat/<id>/stop; OpenHands: the conversation is paused), but it may still write for a while: a
tool call that was running finishes, OpenHands keeps going until the pause lands (up to 90 s). Those writes come after
the cap and must not be graded. So the working copy is copied when the cap fires, and after the arm has really stopped
every file that differs from that copy is put back as it was (or removed when it did not exist yet). The paths put
back are recorded in the row (writes_after_cap): the work done after the cap is visible, never graded.

The tools' own folders (.carlegid, .openhands) are neither copied nor compared: the bench ignores them anyway.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import threading
import time
from pathlib import Path

TOOL_DIRS = frozenset({".carlegid", ".openhands"})


def _ignored(_folder: str, names: list[str]) -> set[str]:
    return {name for name in names if name in TOOL_DIRS}


def tree_state(root: Path) -> dict[str, tuple]:
    """Relative path -> what it holds (a file's digest, a link's target), the tools' folders left out."""
    found: dict[str, tuple] = {}
    for folder, directories, names in os.walk(root):
        directories[:] = [d for d in directories if d not in TOOL_DIRS and not os.path.islink(os.path.join(folder, d))]
        links = [d for d in os.listdir(folder) if d not in TOOL_DIRS and os.path.islink(os.path.join(folder, d))]
        for name in set(names) | set(links):
            path = os.path.join(folder, name)
            relative = os.path.relpath(path, root)
            try:
                if os.path.islink(path):
                    found[relative] = ("link", os.readlink(path))
                else:
                    with open(path, "rb") as handle:
                        found[relative] = ("file", hashlib.sha1(handle.read()).hexdigest(),
                                           os.stat(path).st_mode & 0o111)
            except OSError:
                found[relative] = ("unreadable",)
    return found


def _remove(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


class CapSnapshot:
    """The working copy at the cap; take() once (thread-safe), then restore() when the arm has stopped."""

    def __init__(self, folder: Path, store: Path, before_take=None):
        self.folder, self.store, self.before_take = Path(folder), Path(store), before_take
        self.taken_at: float | None = None
        self.problem = ""
        self._lock = threading.Lock()

    @property
    def taken(self) -> bool:
        return self.taken_at is not None

    def take(self) -> None:
        """Copies the working copy now (a second call does nothing). Never raises: a failure is kept in problem."""
        with self._lock:
            if self.taken or self.problem:
                return
            try:
                if self.before_take is not None:
                    self.before_take()                   # e.g. the container's files made readable first
                if self.store.exists():
                    shutil.rmtree(self.store)
                self.store.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(self.folder, self.store, symlinks=True, ignore=_ignored)
                self.taken_at = time.time()
            except (OSError, shutil.Error) as exc:
                self.problem = f"the copy at the cap failed: {str(exc)[:300]}"

    def writes_after(self) -> list[str]:
        """Paths that differ from the copy at the cap ([] before take())."""
        if not self.taken:
            return []
        at_cap, now = tree_state(self.store), tree_state(self.folder)
        return sorted(path for path in set(at_cap) | set(now) if at_cap.get(path) != now.get(path))

    def restore(self) -> list[str]:
        """Puts every path written after the cap back as it was; returns them. The copy is removed after."""
        if not self.taken:
            return []
        changed = self.writes_after()
        at_cap = tree_state(self.store)
        for relative in sorted(changed, key=lambda item: -item.count(os.sep)):     # new paths first, deepest first
            if relative not in at_cap:
                _remove(self.folder / relative)
        for relative in sorted(changed):
            if relative in at_cap:
                source, target = self.store / relative, self.folder / relative
                target.parent.mkdir(parents=True, exist_ok=True)     # a new file in its place went in the first pass
                if target.exists() or target.is_symlink():
                    _remove(target)
                shutil.copy2(source, target, follow_symlinks=False)
        _prune_new_folders(self.folder, self.store)
        shutil.rmtree(self.store, ignore_errors=True)
        return changed


def _prune_new_folders(folder: Path, store: Path) -> None:
    """Empty folders created after the cap (their files were removed) go too."""
    for current, _directories, _names in os.walk(folder, topdown=False):      # deepest first
        relative = os.path.relpath(current, folder)
        if relative == "." or any(part in TOOL_DIRS for part in Path(relative).parts):
            continue
        if not os.listdir(current) and not (store / relative).is_dir():
            try:
                os.rmdir(current)
            except OSError:
                pass


__all__ = ["CapSnapshot", "TOOL_DIRS", "tree_state"]
