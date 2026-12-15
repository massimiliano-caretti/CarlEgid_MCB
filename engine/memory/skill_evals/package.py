"""
The .skill archive of a skill folder: a zip whose root holds the folder itself (<name>/SKILL.md, <name>/scripts/...),
the layout the other tools install. The tests (evals/ at the folder's root), caches (__pycache__, node_modules, *.pyc)
and hidden entries stay out; links are never followed; secrets in text files are redacted as in CarlEgid's other skill
exports. Bounded: MAX_FILES files, MAX_BYTES in all.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

MAX_FILES = 500
MAX_BYTES = 50 * 1024 * 1024
SKIP_DIRS = {"__pycache__", "node_modules"}
ROOT_SKIP_DIRS = {"evals"}
SKIP_SUFFIXES = {".pyc"}
TEXT_SUFFIXES = {".md", ".txt", ".py", ".sh", ".json", ".yaml", ".yml", ".toml", ".js", ".ts", ".csv", ".html"}


class PackageError(ValueError):
    """The folder cannot be packaged (too large, no SKILL.md)."""


def included(relative: Path) -> bool:
    parts = relative.parts
    if any(part.startswith(".") for part in parts) or any(part in SKIP_DIRS for part in parts):
        return False
    if len(parts) > 1 and parts[0] in ROOT_SKIP_DIRS:
        return False
    return relative.suffix not in SKIP_SUFFIXES


def build(folder: Path, name: str) -> bytes:
    """The archive's bytes."""
    from engine.coding.verification.security.secret_scan import redact_secrets

    if not (folder / "SKILL.md").is_file():
        raise PackageError("no SKILL.md in the folder")
    buffer = io.BytesIO()
    files = total = 0
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(folder.rglob("*")):
            relative = path.relative_to(folder)
            if path.is_symlink() or not path.is_file() or not included(relative):
                continue
            files += 1
            total += path.stat().st_size
            if files > MAX_FILES or total > MAX_BYTES:
                raise PackageError(f"the folder is larger than {MAX_FILES} files or {MAX_BYTES // (1024 * 1024)} MB")
            target = f"{name}/{relative.as_posix()}"
            if path.suffix.lower() in TEXT_SUFFIXES:
                archive.writestr(target, redact_secrets(path.read_text(encoding="utf-8", errors="replace"))[0])
            else:
                archive.write(path, target)
    return buffer.getvalue()
