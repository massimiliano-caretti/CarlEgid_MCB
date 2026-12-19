"""
The chat's own /tmp: inside the task sandbox /tmp and /var/tmp are persistent folders of the chat.

Live 2026-12-19: the model downloaded an archive into /tmp/blender_dl with one run_shell and the next run_shell failed
"cd: /tmp/blender_dl: No such file": every run had a private, empty tmpfs /tmp. Models (and people) use /tmp across
commands, so a run of the chat now gets <working folder>/.tmp/tmp at /tmp and .tmp/var-tmp at /var/tmp
(MOUNTS, mounts.tmp_arguments; the container backend the same): what
one run_shell / run_python / shell_session leaves there, the next one of the SAME chat finds. It stays isolated from
the host's /tmp and from every other chat (each has its own working folder), and goes with the chat: deleting the chat
removes its working folder, a temporary chat's folder goes when it ends. Hidden name: never listed as a produced file,
never walked by the file snapshots of the tools (tools/framework/base.snapshot_files).

Size cap (prune, after a run, at most every CHECK_EVERY_S per chat, in a worker thread): when the two folders hold more
than min(CAP_MB, CAP_SHARE of the disk space they could use) or more than MAX_ENTRIES files, their OLDEST entries
(/tmp/<name>, by the newest change inside) are removed until they fit; the run's note says which.
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from pathlib import Path

FOLDER = ".tmp"                     # under the chat's working folder
MOUNTS = (("tmp", "/tmp"), ("var-tmp", "/var/tmp"))     # sub-folder -> where the sandbox sees it
CAP_MB = 4096
CAP_SHARE = 0.25                    # of (free space + what the folder holds): a full disk never fills further
MAX_ENTRIES = 100_000
CHECK_EVERY_S = 30.0
MAX_NAMED = 5                       # removed entries named in the note

_checked: dict[str, float] = {}
_lock = threading.Lock()


def folder_of(workspace: Path) -> Path:
    """The chat's /tmp root with its MOUNTS sub-folders (created, private to the user, on first use)."""
    folder = Path(workspace) / FOLDER
    if not all((folder / sub).is_dir() for sub, _ in MOUNTS):
        for sub, _ in MOUNTS:
            (folder / sub).mkdir(parents=True, exist_ok=True)
        try:
            folder.chmod(0o700)
        except OSError:
            pass
    return folder


def _top_entries(folder: Path) -> list[tuple[str, os.DirEntry]]:
    """("/tmp/<name>", entry) of every entry the sandbox sees directly in /tmp and /var/tmp."""
    found = []
    for sub, target in MOUNTS:
        try:
            found += [(f"{target}/{entry.name}", entry) for entry in os.scandir(folder / sub)]
        except OSError:
            continue
    return found


def _measure(folder: Path) -> tuple[dict[str, list], bool]:
    """"/tmp/<name>" -> [bytes, files, newest change, path]; True when the walk stopped at MAX_ENTRIES."""
    entries: dict[str, list] = {}
    count = 0
    for name, entry in _top_entries(folder):
        try:
            info = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        record = entries.setdefault(name, [float(info.st_size), 1.0, info.st_mtime, Path(entry.path)])
        count += 1
        if not entry.is_dir(follow_symlinks=False):
            continue
        for root, dirs, files in os.walk(entry.path):
            for name in [*dirs, *files]:
                count += 1
                if count > MAX_ENTRIES:
                    return entries, True
                try:
                    stat = os.lstat(os.path.join(root, name))
                except OSError:
                    continue
                record[0] += stat.st_size
                record[1] += 1
                record[2] = max(record[2], stat.st_mtime)
    return entries, False


def cap_bytes(folder: Path, held: float) -> float:
    """The folder's cap: CAP_MB, less on a disk with little room (CAP_SHARE of its free space plus what it holds)."""
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        free = 0
    return min(CAP_MB * 1024 * 1024, (free + held) * CAP_SHARE)


def due(folder: Path, now: float | None = None) -> bool:
    """Whether the folder's cap is checked again now (at most every CHECK_EVERY_S): no thread for nothing."""
    now = time.monotonic() if now is None else now
    return now - _checked.get(str(folder), -CHECK_EVERY_S) >= CHECK_EVERY_S


def prune(folder: Path, now: float | None = None) -> str:
    """Keeps the folder under its cap (module docstring); a note naming what was removed, "" when nothing was."""
    now = time.monotonic() if now is None else now
    key = str(folder)
    with _lock:
        if now - _checked.get(key, -CHECK_EVERY_S) < CHECK_EVERY_S:
            return ""
        _checked[key] = now
    if not folder.is_dir():
        return ""
    entries, truncated = _measure(folder)
    held = sum(record[0] for record in entries.values())
    files = sum(record[1] for record in entries.values())
    cap = cap_bytes(folder, held)
    if held <= cap and files <= MAX_ENTRIES and not truncated:
        return ""
    removed: list[str] = []
    for name, (size, count, _, path) in sorted(entries.items(), key=lambda item: item[1][2]):
        if held <= cap and files <= MAX_ENTRIES and not truncated:
            break
        try:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
        except OSError:
            continue
        held, files = held - size, files - count
        truncated = False                       # a walk cut at MAX_ENTRIES: its oldest entry goes, the next check measures
        removed.append(name)
    if not removed:
        return ""
    named = ", ".join(removed[:MAX_NAMED]) + (f" and {len(removed) - MAX_NAMED} more" if len(removed) > MAX_NAMED else "")
    return (f"[this chat's /tmp was over its {int(cap / (1024 * 1024))} MB / {MAX_ENTRIES} files cap: the oldest "
            f"entries were removed ({named}). Keep what matters in the chat's folder or the project]")


def forget(folder: Path) -> None:
    with _lock:
        _checked.pop(str(folder), None)
