"""
Ignored files in the command snapshot of a git project (command_snapshot.py).

The git snapshot stores tracked and untracked files but never the ignored ones (git add -A skips them), so a command
that overwrote or deleted a local config file, a data file or a log of the project could not be undone. Before the
first command of a turn the ignored FILES the project lists individually are copied byte for byte beside the git
snapshot (data/checkpoints/<chat>/commands/<turn>-ignored/), within small caps:

  - whole ignored folders (build/, node_modules/, .venv/ ..., listed by git as one "dir/" entry) are never copied:
    they are rebuilt or reinstalled, and they are what would make a copy slow;
  - sensitive files (.env, keys, tokens: engine/tools/files/files.is_sensitive_in_folder) are never duplicated;
  - symbolic links, sockets and devices are skipped; beyond MAX_FILES / MAX_MB (and the agent.command_snapshot_*
    caps) nothing is copied and the git snapshot is taken as before.

Undo restores only what the copy holds: an ignored file changed or deleted since comes back byte-exact; an ignored file
created since is never deleted (it may belong to a running build or server).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import stat
from pathlib import Path
from typing import Any, Callable

from engine.core import foreign_dirs

logger = logging.getLogger(__name__)

MAX_FILES = 300
MAX_MB = 20.0
MANIFEST = "manifest.json"
FOLDER_SUFFIX = "-ignored"


def listed_ignored(git: Callable, top: Path, pathspec: str) -> list[str]:
    """Ignored files of the project (top-relative), whole ignored folders collapsed by git and left out."""
    done = git(top, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory", "--", pathspec)
    if done.returncode != 0:
        return []
    listed = [path for path in done.stdout.split("\0") if path and not path.endswith("/")]
    return foreign_dirs.outside_foreign(top, listed)          # never a foreign folder's files (foreign_dirs.py)


def _wanted(top: Path, relative: str, ignored_dirs: set[str]) -> os.stat_result | None:
    from engine.tools.files.files import is_sensitive_in_folder

    if any(part in ignored_dirs for part in Path(relative).parts[:-1]):
        return None
    full = top / relative
    try:
        info = full.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode) or is_sensitive_in_folder(full, top):
        return None
    return info


def take_ignored_copy(git: Callable, top: Path, pathspec: str, folder: Path, ignored_dirs: set[str],
                      max_mb: float = MAX_MB, max_files: int = MAX_FILES) -> dict[str, Any] | None:
    """
    Copies the project's individually ignored files into `folder`: {"dir", "files", "bytes"}, {"skipped": reason}
    beyond the caps, None when there is nothing to copy or the folder already exists (this turn has its copy).
    """
    if folder.exists() or max_mb <= 0 or max_files <= 0:
        return None
    chosen: dict[str, dict[str, int]] = {}
    total = 0
    for relative in listed_ignored(git, top, pathspec):
        info = _wanted(top, relative, ignored_dirs)
        if info is None:
            continue
        chosen[relative] = {"size": info.st_size, "mode": stat.S_IMODE(info.st_mode)}
        total += info.st_size
        if len(chosen) > max_files or total > max_mb * 1024 * 1024:
            return {"skipped": f"ignored files beyond {max_files} files / {max_mb:g} MB"}
    if not chosen:
        return None
    partial = folder.with_name(folder.name + ".partial")
    shutil.rmtree(partial, ignore_errors=True)
    copied: dict[str, dict[str, int]] = {}
    try:
        for relative, info in chosen.items():
            target = partial / "files" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copyfile(top / relative, target, follow_symlinks=False)
            except OSError as exc:                 # vanished or unreadable: not part of the copy
                logger.debug("Ignored file not copied in the command snapshot: %s (%s)", relative, exc)
                continue
            copied[relative] = info
        (partial / MANIFEST).write_text(json.dumps({"top": str(top), "files": copied}), encoding="utf-8")
        partial.rename(folder)                     # complete or absent
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    return {"dir": str(folder), "files": len(copied), "bytes": sum(info["size"] for info in copied.values())}


def _manifest(copy: dict) -> dict[str, Any]:
    try:
        return json.loads((Path(copy["dir"]) / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError):
        return {"files": {}}


def _same(first: Path, second: Path) -> bool:
    try:
        if first.stat().st_size != second.stat().st_size:
            return False
        return first.read_bytes() == second.read_bytes()
    except OSError:
        return False


def saved_paths(copy: dict | None) -> set[str]:
    return set(_manifest(copy)["files"]) if copy else set()


def ignored_differences(copy: dict | None, top: Path) -> list[tuple[str, str]]:
    """(M | D, path) of the copied ignored files that changed or were deleted since the copy."""
    if not copy:
        return []
    saved = Path(copy["dir"]) / "files"
    rows = []
    for relative in _manifest(copy)["files"]:
        current = top / relative
        if not current.is_file() or current.is_symlink():
            rows.append(("D", relative))
        elif not _same(saved / relative, current):
            rows.append(("M", relative))
    return rows


def ignored_restore(copy: dict, top: Path, paths: list[str]) -> list[str]:
    """Puts the copied ignored files among `paths` back (temporary file swapped in); returns the restored paths."""
    files = _manifest(copy)["files"]
    saved = Path(copy["dir"]) / "files"
    restored = []
    for relative in paths:
        if relative not in files:
            continue
        target = top / relative
        if target.is_dir() and not target.is_symlink():
            logger.warning("Ignored file not restored: a folder is there now: %s", target)
            continue                               # a folder made since is never removed for it
        try:
            if target.is_symlink():
                target.unlink()
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(f".{target.name}.carlegid-restore")
            shutil.copyfile(saved / relative, temporary)
            os.chmod(temporary, files[relative].get("mode", 0o644))
            os.replace(temporary, target)
            restored.append(str(target))
        except OSError as exc:
            logger.warning("Ignored file not restored from the command snapshot: %s (%s)", target, exc)
    return restored


def drop_ignored_copy(copy: dict | None) -> None:
    if copy and copy.get("dir"):
        shutil.rmtree(copy["dir"], ignore_errors=True)
