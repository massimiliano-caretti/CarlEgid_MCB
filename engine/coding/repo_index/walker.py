"""
Files of a project worth indexing: source files in the supported languages, without vendored / generated code.

In a git work tree the list comes from `git ls-files -co --exclude-standard` (tracked + untracked files not ignored by
.gitignore); elsewhere from a walk that skips the known dependency / build folders and the patterns of the root
.gitignore. Either way vendored and generated files (node_modules, vendor/, *.min.js, *_pb2.py, ...) are skipped.
"""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess
import time
from pathlib import Path, PurePosixPath

from engine.coding.workspace.paths import IGNORED_DIRS
from engine.coding.repo_index.extractors import LANGUAGES
from engine.core import foreign_dirs

VENDORED_DIRS = IGNORED_DIRS | {
    "vendor", "third_party", "third-party", "thirdparty", "bower_components", "jspm_packages", "Pods", ".yarn",
    "__generated__", "htmlcov", ".eggs", ".ipynb_checkpoints", ".gradle", ".terraform", "coverage", ".nuxt",
    ".svelte-kit", ".angular", "out", "obj", "bin", ".dart_tool", "elm-stuff", "_build", "deps", ".stack-work",
}
GENERATED_FILES = re.compile(
    r"(\.min\.(js|css)|\.bundle\.js|-bundle\.js|_pb2(_grpc)?\.pyi?|\.pb\.(go|cc|h)|\.pb\.gw\.go|_grpc\.pb\.go|\.g\.dart"
    r"|\.generated\.\w+|\.designer\.cs|\.freezed\.dart|_generated\.\w+|\.chunk\.js)$", re.IGNORECASE)
GIT_TIMEOUT_S = 30
WALK_MAX_S = 30.0                 # a walk of a huge folder (e.g. a home directory) stops here: the list is truncated


def is_source(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in LANGUAGES


def is_vendored(path: str) -> bool:
    parts = PurePosixPath(path).parts
    if any(part in VENDORED_DIRS or part.endswith(".egg-info") for part in parts[:-1]):
        return True
    return bool(GENERATED_FILES.search(parts[-1])) if parts else False


def git_toplevel(root: Path) -> bool:
    """True when root is inside a git work tree and git is available."""
    if shutil.which("git") is None:
        return False
    folder = root
    for candidate in (folder, *folder.parents):
        if (candidate / ".git").exists():
            return True
    return False


def _git_files(root: Path) -> list[str] | None:
    from engine.sandbox.git_safety import git_argv   # the repository's own config never runs programs (fsmonitor)

    try:
        completed = subprocess.run(
            git_argv(root, "-c", "core.quotepath=off", "ls-files", "-co", "--exclude-standard", "-z", cwd_option=False),
            cwd=root,
            capture_output=True, timeout=GIT_TIMEOUT_S,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return [p for p in completed.stdout.decode("utf-8", errors="replace").split("\0") if p]


def _gitignore_patterns(root: Path) -> list[str]:
    try:
        lines = (root / ".gitignore").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return [line.strip() for line in lines if line.strip() and not line.startswith(("#", "!"))]


def _ignored(relative: str, patterns: list[str]) -> bool:
    name = relative.rsplit("/", 1)[-1]
    for pattern in patterns:
        clean = pattern.rstrip("/")
        if clean.startswith("/"):
            clean = clean[1:]
            if fnmatch.fnmatch(relative, clean) or relative.startswith(clean + "/"):
                return True
            continue
        if "/" in clean:
            if fnmatch.fnmatch(relative, clean) or relative.startswith(clean + "/") or fnmatch.fnmatch(relative, f"*/{clean}"):
                return True
            continue
        if fnmatch.fnmatch(name, clean) or any(fnmatch.fnmatch(part, clean) for part in relative.split("/")[:-1]):
            return True
    return False


def _walk_files(root: Path, limit: int, max_s: float = WALK_MAX_S) -> list[str]:
    patterns = _gitignore_patterns(root)
    found: list[str] = []
    deadline = time.monotonic() + max_s
    for directory, subdirs, files in foreign_dirs.walk(root, followlinks=False):
        if time.monotonic() > deadline:
            found.append("")                    # marker: truncated by time
            return found
        current = Path(directory)
        relative_dir = current.relative_to(root).as_posix()
        relative_dir = "" if relative_dir == "." else relative_dir
        subdirs[:] = sorted(d for d in subdirs if d not in VENDORED_DIRS and not d.startswith(".")
                            and not d.endswith(".egg-info") and not (current / d).is_symlink()
                            and not (patterns and _ignored(f"{relative_dir}/{d}".lstrip("/"), patterns)))
        for name in sorted(files):
            relative = f"{relative_dir}/{name}".lstrip("/")
            if not is_source(relative) or is_vendored(relative) or (patterns and _ignored(relative, patterns)):
                continue
            if (current / name).is_symlink():
                continue
            found.append(relative)
            if len(found) >= limit:
                return found
    return found


def _on_disk(root: Path, files: list[str]) -> list[str]:
    """git-listed paths that are regular files inside the project: tracked files deleted from disk (git still lists
    them until the deletion is staged) and tracked symbolic links (possibly pointing outside) are dropped."""
    real_root = os.path.realpath(root)
    kept: list[str] = []
    for relative in files:
        full = os.path.join(root, relative)
        if os.path.islink(full) or not os.path.isfile(full):
            continue
        real = os.path.realpath(full)                     # a symlinked parent folder may lead outside the project
        if real != os.path.join(real_root, relative) and not real.startswith(real_root + os.sep):
            continue
        kept.append(relative)
    return kept


def list_source_files(root: Path, limit: int) -> tuple[list[str], bool]:
    """(relative posix paths, truncated) of the source files to index, at most `limit`."""
    root = Path(root)
    listed = _git_files(root) if git_toplevel(root) else None
    if listed is None:
        files = _walk_files(root, limit + 1)
        if files and files[-1] == "":                       # the walk ran out of time
            return files[:-1][:limit], True
    else:
        files = sorted(p for p in listed if is_source(p) and not is_vendored(p)
                       and not any(part.startswith(".") for part in PurePosixPath(p).parts[:-1]))
        files = foreign_dirs.outside_foreign(root, _on_disk(root, files))   # never a foreign folder's files
    truncated = len(files) > limit
    return files[:limit], truncated
