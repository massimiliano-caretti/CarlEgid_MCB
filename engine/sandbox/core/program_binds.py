"""
Programs installed in HOME, seen read-only inside the task sandbox: a program CarlEgid itself can find
(engine/core/platform/program_paths.py: the PATH, then tools.extra_program_dirs, the carlegid_tools conda environment,
~/.local/opt/*/bin, the engine Python's folder) is a program the sandboxed shell finds.

Measured 2026-12-19: `which blender` found nothing in run_shell although Blender is installed: ~/.local/bin is bound,
but ~/.local/bin/blender is a symbolic link to ~/.local/opt/blender/blender-5.3.1-linux-x64/blender, a folder the hidden
HOME covered, so the link dangled (go, gofmt, godot, esphome, osv-scanner the same).

  link_binds(bin_dir)      the install folders of the programs linked into a bin folder (each link's resolved target:
                           the prefix of a <prefix>/bin/<program> target, so GOROOT and a venv's lib work; else the
                           folder holding the program), and one level further for a linked environment (its own
                           bin links: a venv's python). Cached by the folder's modification time: a stat per call
  folder_binds(folder)     what a program folder of program_paths needs (~/.local/opt/<name>/bin -> the prefix)
  search_path(path)        a PATH with program_paths' folders appended (those not on it yet)

Security: a bind is read-only and never HOME, ~/.local, ~/.local/share or a folder that CONTAINS a private place; a
target inside a private place (keys, keyrings, mail, Trash, configuration, caches, the state folder, CarlEgid's data
folder: PRIVATE_PLACES, PRIVATE_NAMES) is not followed. A folder that looks like a project (.git, .env) is never bound
whole: only the program file itself. Targets outside HOME are already visible (the root is bound read-only) or hidden
on purpose (external disks): nothing is added for them.
"""

from __future__ import annotations

import os
from pathlib import Path

# HOME-relative places with keys, credentials, mail or personal state: a link into one of them is never followed
PRIVATE_PLACES = (".ssh", ".gnupg", ".pki", ".password-store", ".config", ".cache", ".local/state",
                  ".local/share/keyrings", ".local/share/Trash", ".local/share/evolution", ".local/share/recently-used.xbel",
                  ".mozilla", ".thunderbird", ".mail", "Mail", "mail", ".aws", ".azure", ".kube", ".docker", ".netrc",
                  ".git-credentials", ".pypirc", ".npmrc", ".gem/credentials", ".cargo/credentials.toml",
                  ".cargo/credentials")
# Folders that hold the private places: never bound whole
CONTAINERS = ("", ".local", ".local/share")
# Names that mark a private place wherever they are
PRIVATE_NAMES = {".ssh", ".gnupg", ".password-store", "keyrings", "Trash"}
# A folder with one of these is a project or a checkout: its files (secrets in .env) stay hidden, the program alone
PROJECT_MARKERS = (".git", ".env")
ENVIRONMENT_MARKERS = ("pyvenv.cfg", "conda-meta")
MAX_LINKS = 512                     # links read per bin folder (a huge bin folder never costs more)

_cache: dict[str, tuple[int, list[Path]]] = {}
_roots: dict[str, list[Path]] = {}
_paths: dict[tuple[str, tuple[str, ...]], str] = {}
MAX_PATHS = 32                      # distinct PATH values remembered (the shims' PATH, the engine's...)


def _under(path: Path, root: Path) -> bool:
    """path is root or inside it (strings: Path.is_relative_to is too slow for a check made on every run)."""
    text, prefix = str(path), str(root)
    return text == prefix or text.startswith(prefix if prefix.endswith(os.sep) else prefix + os.sep)


def _stamp(folder: Path) -> int | None:
    try:
        return folder.stat().st_mtime_ns
    except OSError:
        return None


def _data_dir() -> Path | None:
    """CarlEgid's data folder (never bound by this module); None when the settings cannot be read."""
    try:
        from engine.core.settings import get_settings

        return Path(os.path.realpath(get_settings().paths.data_dir))
    except Exception:                  # a helper or a test without settings
        return None


def private_roots(home: Path) -> list[Path]:
    """The private places of this HOME and the data folder (resolved: a linked ~/.config counts where it points)."""
    data = _data_dir()
    key = f"private:{home}:{data}"
    cached = _roots.get(key)
    if cached is None:
        cached = [*{Path(os.path.realpath(home / place)) for place in PRIVATE_PLACES}, *([data] if data else [])]
        _roots[key] = cached
    return list(cached)


def forbidden(path: Path, home: Path, private: list[Path]) -> bool:
    """A path never bound: inside a private place, or HOME / ~/.local / ~/.local/share / a folder holding a private one."""
    if any(part in PRIVATE_NAMES for part in path.parts):
        return True
    if any(_under(path, root) for root in private):
        return True
    return any(_under(home / place if place else home, path) for place in CONTAINERS) \
        or any(_under(root, path) for root in private)


def _project_like(folder: Path) -> bool:
    return any(os.path.lexists(folder / marker) for marker in PROJECT_MARKERS)


def program_bind(target: Path, home: Path, private: list[Path]) -> Path | None:
    """
    The narrowest read-only bind that makes a resolved program `target` of HOME work: its install prefix
    (<prefix>/bin/<program>), else its folder, else the file alone; None when nothing may be bound.
    """
    if not _under(target, home) or target == home:
        return None
    folder = target.parent
    candidates = [folder.parent, folder] if folder.name == "bin" else [folder]
    for candidate in candidates:                        # outermost first
        if _project_like(candidate):
            break                                       # inside a project or a checkout: the program file alone
        if _under(candidate, home) and not forbidden(candidate, home, private):
            return candidate
    return None if forbidden(target, home, private) else target


def _links(folder: Path) -> list[Path]:
    """The resolved targets of the symbolic links directly in `folder` (at most MAX_LINKS)."""
    found: list[Path] = []
    try:
        with os.scandir(folder) as entries:
            for count, entry in enumerate(entries):
                if count >= MAX_LINKS:
                    break
                if entry.is_symlink():
                    found.append(Path(os.path.realpath(entry.path)))
    except OSError:
        return []
    return found


def link_binds(bin_dir: Path, home: Path, private: list[Path]) -> list[Path]:
    """The binds of the programs linked into `bin_dir` (module docstring), cached by the folder's modification time."""
    stamp, key = _stamp(bin_dir), f"links:{bin_dir}"
    if stamp is None:
        return []
    cached = _cache.get(key)
    if cached and cached[0] == stamp:
        return list(cached[1])
    binds: list[Path] = []
    for target in _links(bin_dir):
        if _under(target, bin_dir):
            continue                                    # python3 -> python: bound with the folder itself
        bind = program_bind(target, home, private)
        if bind is None or bind in binds:
            continue
        binds.append(bind)
        if bind.is_dir() and any((bind / marker).exists() for marker in ENVIRONMENT_MARKERS):
            for inner in _links(bind / "bin"):          # a linked environment's interpreter (one level, never more)
                extra = program_bind(inner, home, private)
                if extra is not None and extra not in binds and not _under(inner, bind):
                    binds.append(extra)
    _cache[key] = (stamp, binds)
    return list(binds)


def folder_binds(folder: Path, home: Path, private: list[Path]) -> list[Path]:
    """A program folder of program_paths in HOME: its prefix (or itself), and the programs linked into it."""
    if not _under(folder, home) or folder == home:
        return []
    stamp, key = _stamp(folder), f"folder:{folder}"
    cached = _cache.get(key)
    if stamp is None or (cached and cached[0] == stamp):
        return list(cached[1]) if cached and stamp is not None else []
    prefix = folder.parent if folder.name == "bin" else folder
    whole = prefix if not forbidden(prefix, home, private) and not _project_like(prefix) else None
    if whole is None and (forbidden(folder, home, private) or _project_like(folder)):
        binds: list[Path] = []
    else:
        binds = [whole or folder, *link_binds(folder, home, private)]
    _cache[key] = (stamp, binds)
    return list(binds)


def program_dirs() -> list[Path]:
    """program_paths' folders searched after the PATH (cached there)."""
    from engine.core.platform import program_paths

    try:
        return program_paths.extra_program_dirs()
    except Exception:                  # a help: the sandbox keeps the PATH's programs
        return []


def search_path(path: str) -> str:
    """`path` with program_paths' folders appended (only those not on it already); cached per PATH and folders."""
    folders = tuple(str(folder) for folder in program_dirs())
    key = (path, folders)
    if key in _paths:
        return _paths[key]
    entries = [entry for entry in (path or "").split(os.pathsep) if entry]
    present = {os.path.realpath(entry) for entry in entries}
    extra = [folder for folder in folders if os.path.realpath(folder) not in present]
    if len(_paths) >= MAX_PATHS:
        _paths.clear()
    _paths[key] = os.pathsep.join([*entries, *extra]) if extra else path
    return _paths[key]


def clear_cache() -> None:
    _cache.clear()
    _roots.clear()
    _paths.clear()
