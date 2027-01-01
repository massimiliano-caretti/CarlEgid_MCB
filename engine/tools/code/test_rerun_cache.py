"""
Cache of the last run_tests result of a turn (agent.test_rerun_cache).

In the recorded benchmark runs the model re-ran the same tests with no change in between 28 times (393 s): the result
cannot differ, the time is lost. run_tests keeps, per chat, the result of its last run together with a fingerprint of
the project tree (relative path, size and modification time of every file, caches / VCS / virtual environments left
out); the same command and target with the same fingerprint is answered from the cache with one line saying so,
without running the tests. Anything that changes a file (an edit, a script, a command, the tests themselves writing
something) changes the fingerprint, so the next run is a real one. The first repeat gets a pointer (the summary, the
failing names, one line) instead of the whole text, which the model already has; a second repeat gets the whole text,
in case a trim took it away (G11). The cache lasts one turn (the agent loop forgets it
when a new turn starts) and is never used for trees too large to fingerprint cheaply (MAX_FILES) or runs that timed out.
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

SKIP_DIRS = frozenset({".git", ".hg", ".svn", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
                       ".hypothesis", "node_modules", ".venv", "venv", ".tox", ".nox", "dist", "build", ".eggs",
                       "target", ".gradle", "htmlcov", ".idea", ".vscode", ".cache"})
SKIP_SUFFIXES = (".pyc", ".pyo", ".log", ".egg-info")
MAX_FILES = 20000                     # larger trees are not fingerprinted (no caching: every run is real)
MAX_CONVERSATIONS = 200
UNCHANGED_LINE = ("\n(unchanged since the last run: no file of the project changed, so the result above is the "
                  "previous one, served without running the tests again)")
POINTER_LINE = ("\n(no file changed since your last run_tests, so this is its result, not a new run; the details are "
                "in that result: read the code or edit it next)")
POINTER_KEPT = re.compile(r"^(?:Tests \(|Target: |\[\d+\] )")     # what evidence_port.py reads back


@dataclass
class CachedRun:
    key: tuple
    fingerprint: str
    output: str
    ok: bool
    time: float
    repeats: int = 0


_CACHE: dict[str, CachedRun] = {}     # conversation id -> the last run of its current turn


def enabled(settings) -> bool:
    return bool(getattr(settings, "test_rerun_cache", False))


def fingerprint(root: Path, max_files: int = MAX_FILES) -> str | None:
    """
    Digest of (relative path, size, mtime_ns) of every file under root, caches / VCS / environments skipped, in a
    deterministic order. None when the tree is larger than max_files or cannot be read: no caching then.
    """
    digest = hashlib.sha1()
    count = 0
    stack = [Path(root)]
    try:
        while stack:
            folder = stack.pop()
            with os.scandir(folder) as entries:
                for entry in sorted(entries, key=lambda item: item.name):
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name not in SKIP_DIRS and not entry.name.endswith(".egg-info"):
                            stack.append(Path(entry.path))
                        continue
                    if entry.name.endswith(SKIP_SUFFIXES):
                        continue
                    stat = entry.stat(follow_symlinks=False)
                    relative = os.path.relpath(entry.path, root)
                    digest.update(f"{relative}|{stat.st_size}|{stat.st_mtime_ns}\n".encode("utf-8", "replace"))
                    count += 1
                    if count > max_files:
                        return None
    except OSError:
        return None
    return digest.hexdigest()


def lookup(conversation_id: str, key: tuple, root: Path) -> CachedRun | None:
    """The cached run of this chat for `key` when the project tree is exactly as it was after that run."""
    cached = _CACHE.get(conversation_id or "")
    if cached is None or cached.key != key:
        return None
    current = fingerprint(root)
    return cached if current is not None and current == cached.fingerprint else None


def repeat_output(cached: CachedRun) -> str:
    """What a repeated run_tests returns: the pointer the first time, the whole previous result after that."""
    cached.repeats += 1
    if cached.repeats > 1:
        return cached.output + UNCHANGED_LINE
    return "\n".join(line for line in cached.output.splitlines() if POINTER_KEPT.match(line)) + POINTER_LINE


def store(conversation_id: str, key: tuple, root: Path, output: str, ok: bool) -> None:
    """Remembers a finished run (its tree fingerprint taken now, after the run); a tree too large is not remembered."""
    current = fingerprint(root)
    if current is None:
        _CACHE.pop(conversation_id or "", None)
        return
    if len(_CACHE) >= MAX_CONVERSATIONS and (conversation_id or "") not in _CACHE:
        oldest = min(_CACHE, key=lambda cid: _CACHE[cid].time)
        _CACHE.pop(oldest, None)
    _CACHE[conversation_id or ""] = CachedRun(key, current, output, ok, time.time())


def forget(conversation_id: str) -> None:
    """A new turn of the chat: its previous turn's run is never served."""
    _CACHE.pop(conversation_id or "", None)
