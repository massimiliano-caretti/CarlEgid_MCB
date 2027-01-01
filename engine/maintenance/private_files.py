"""
SR26-10: the private files of an installation readable by the other users of this computer. Installations made before
SR26-10 kept the umask's modes (data/ 0775, the database 0644, settings.local.yaml 0664): harmless where the home
folder itself is closed (0750), not elsewhere. New installations create data/ 0700 and the database 0600
(engine/core/settings/root.py ensure_directories, engine/storage/database.py); this module is the upgrade's part.

  scan(data_dir, local_settings, config_dir, database_files)
        what is open to others: data/ itself, every entry directly in it (listed, never changed: data/ 0700 covers
        them), the database files (the configured ones inside data/ and the SQLite files at its top level, with their
        -wal / -shm / -journal) and config/settings.local.yaml; plus the preview of the fix (each change with its
        current mode, the new one and the command that puts it back) and the preview's token
  fix(..., token)
        applies exactly the previewed changes (a token from another state is refused: PreviewChanged): data/ -> 0700,
        settings.local.yaml -> 0600, the database files -> 0600. Never recursive, never a symbolic link, never a path
        outside data/ or the configuration folder, never a file of another user

POSIX only: on Windows the modes say nothing about who reads a file (supported: false).
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

PRIVATE_DIR, PRIVATE_FILE = 0o700, 0o600
OPEN_BITS = 0o077
DATABASE_SUFFIXES = (".sqlite3", ".sqlite", ".db")
SIDE_FILES = ("-wal", "-shm", "-journal")
MAX_LISTED = 50


class PreviewChanged(Exception):
    """The files changed since the preview: show it again."""


def _mode(path: Path) -> int | None:
    try:
        status = path.lstat()
    except OSError:
        return None
    return None if stat.S_ISLNK(status.st_mode) else stat.S_IMODE(status.st_mode)


def _inside(path: Path, root: Path) -> bool:
    try:
        Path(os.path.realpath(path)).relative_to(os.path.realpath(root))
        return True
    except ValueError:
        return False


def database_files(data_dir: Path, configured: list[Path]) -> list[Path]:
    """The database files: the configured ones inside data/ and the SQLite files at its top level, with their
    journals; only those that exist, each once."""
    data_dir = Path(data_dir)
    found: list[Path] = []
    bases = [Path(path) for path in configured if path and _inside(path, data_dir)]
    try:
        bases += sorted(entry for entry in data_dir.iterdir() if entry.name.endswith(DATABASE_SUFFIXES))
    except OSError:
        pass
    for base in bases:
        for path in (base, *(base.with_name(base.name + side) for side in SIDE_FILES)):
            if path not in found and path.is_file() and not path.is_symlink():
                found.append(path)
    return found


def _entry(path: Path, kind: str, mode: int, target: int | None) -> dict:
    return {"path": str(path), "name": path.name, "kind": kind, "mode": f"{mode:04o}",
            "target": f"{target:04o}" if target is not None else "", "fixable": target is not None}


def scan(data_dir: Path, local_settings: Path | None, config_dir: Path | None,
         database_paths: list[Path] | None = None) -> dict:
    """What others can read, and the fix's preview (see the module doc)."""
    data_dir = Path(data_dir)
    if os.name == "nt":
        return {"supported": False, "open": [], "entries_open": 0, "changes": [], "token": ""}
    found: list[dict] = []
    mode = _mode(data_dir)
    if mode is not None and mode & OPEN_BITS:
        found.append(_entry(data_dir, "data_dir", mode, PRIVATE_DIR))
    databases = database_files(data_dir, list(database_paths or []))
    for path in databases:
        mode = _mode(path)
        if mode is not None and mode & OPEN_BITS:
            found.append(_entry(path, "database", mode, PRIVATE_FILE))
    if local_settings is not None and config_dir is not None:
        mode = _mode(Path(local_settings))
        if mode is not None and mode & OPEN_BITS:
            allowed = _inside(local_settings, config_dir) and Path(local_settings).is_file()
            found.append(_entry(Path(local_settings), "settings", mode, PRIVATE_FILE if allowed else None))
    entries: list[dict] = []
    try:
        children = sorted(data_dir.iterdir())
    except OSError:
        children = []
    listed = {Path(item["path"]) for item in found}
    for child in children:
        mode = _mode(child)
        if child not in listed and mode is not None and mode & OPEN_BITS:
            entries.append(_entry(child, "entry", mode, None))
    changes = [{"path": item["path"], "mode": item["mode"], "target": item["target"],
                "rollback": f"chmod {item['mode']} '{item['path']}'"} for item in found if item["fixable"]]
    return {"supported": True, "open": found + entries[:MAX_LISTED], "entries_open": len(entries),
            "changes": changes, "token": token_of(changes)}


def token_of(changes: list[dict]) -> str:
    return hashlib.sha256(json.dumps(changes, sort_keys=True).encode("utf-8")).hexdigest()[:32] if changes else ""


def fix(data_dir: Path, local_settings: Path | None, config_dir: Path | None, database_paths: list[Path] | None,
        token: str) -> dict:
    """The previewed changes applied (PreviewChanged when `token` is not the current preview's)."""
    preview = scan(data_dir, local_settings, config_dir, database_paths)
    if not preview["changes"] or token != preview["token"]:
        from engine.core.i18n import msg

        raise PreviewChanged(msg("The files changed since the preview: check the new one before fixing them"))
    roots = [Path(data_dir), *([Path(config_dir)] if config_dir is not None else [])]
    changed, failed = [], []
    for change in preview["changes"]:
        path = Path(change["path"])
        try:
            status = path.lstat()
            if stat.S_ISLNK(status.st_mode) or not any(path == root or _inside(path, root) for root in roots):
                raise PermissionError("not a file of this installation")
            if hasattr(os, "getuid") and status.st_uid != os.getuid():
                raise PermissionError("owned by another user")
            os.chmod(path, int(change["target"], 8))
            changed.append(change)
        except OSError as exc:
            failed.append({**change, "error": exc.__class__.__name__})
    return {"changed": changed, "failed": failed}


__all__ = ["PreviewChanged", "database_files", "fix", "scan", "token_of"]
