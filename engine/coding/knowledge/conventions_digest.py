"""
Compact digest of the conventions detected on a project's sample files, for projects that document none.

The deterministic detector (detection.py extract_conventions) only reached the prompt through the knowledge file,
which exists after the user confirms an /init proposal; on any other project the model got no convention facts
and the generic rules pulled against "the style of the existing code". This module renders the detector's bullets
as a short block (<= MAX_DIGEST_CHARS) that engine/coding/workspace/project.py appends to the project notes of
coding turns when neither CarlEgid.md nor the knowledge file documents conventions (agent.conventions_digest); the
reviewer's brief and the coder sub-agent take the same digest through conventions_digest(root).

The digest is cached per project behind a stamp of the sampled files (path, size, mtime) and of the linters'
configuration, so a turn costs a walk and a few stats, not a re-parse; the counts of the bullets ("93%", "3 in the
sample") are dropped, so an edit that changes the sample a little does not change the block and the stable prompt
keeps its bytes between the turns of a chat.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from pathlib import Path

from engine.coding.knowledge.base import MAX_SAMPLE_FILES, is_test_path, walk_sources
from engine.coding.knowledge.conventions_langs import other_sampled_files
from engine.coding.knowledge.detection import extract_conventions, sample_files

logger = logging.getLogger(__name__)

DIGEST_TITLE = "### Detected conventions (counted on sample files of the project)"
MAX_DIGEST_CHARS = 600
MAX_CACHED_PROJECTS = 32
PY_SUFFIXES = {".py"}
JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx"}
TEST_SAMPLE_FILES = 25                          # as python_test_conventions samples them
# Configuration files linter_conventions reads: part of the stamp (a changed line length changes the digest)
CONFIG_FILES = ("pyproject.toml", "ruff.toml", ".ruff.toml", ".flake8", "setup.cfg", "tox.ini", ".editorconfig",
                ".prettierrc", ".prettierrc.json", ".prettierrc.yaml", ".prettierrc.yml", "package.json", ".eslintrc",
                ".eslintrc.js", ".eslintrc.json", ".eslintrc.cjs", ".eslintrc.yml", "eslint.config.js",
                "eslint.config.mjs", "eslint.config.cjs", "tsconfig.json", "rustfmt.toml", ".rustfmt.toml", ".clang-format")
# A notes line that documents conventions: a heading or a sentence naming them (the digest is not added then)
DOCUMENTED = re.compile(r"\b(?:conventions?|code style|coding style|style guide|coding standards?)\b", re.IGNORECASE)
# Counts that move with every edit of the sample: not in the digest (its text must stay stable within a chat)
VOLATILE = ((re.compile(r" \(\d+%\)"), ""), (re.compile(r" \(\d+ in the sample\)"), ""),
            (re.compile(r"\b\d+ custom exception classes"), "custom exception classes"))

_lock = threading.Lock()
_cache: dict[str, tuple[str, str]] = {}         # project root -> (stamp, digest)


def documents_conventions(text: str) -> bool:
    """True when the notes already document conventions (a heading or a line naming them: no digest needed)."""
    return bool(text) and DOCUMENTED.search(text) is not None


def sampled_files(root: Path, files: list[Path]) -> list[Path]:
    """The files the detector reads (its own sampling) plus the linter configuration files that exist."""
    py_code = [f for f in files if f.suffix == ".py" and not is_test_path(f)]
    py_tests = [f for f in files if f.suffix == ".py" and is_test_path(f)]
    js_code = [f for f in files if f.suffix in JS_SUFFIXES and not is_test_path(f)]
    picked = (sample_files(root, py_code, PY_SUFFIXES, MAX_SAMPLE_FILES)
              + sample_files(root, py_tests, PY_SUFFIXES, TEST_SAMPLE_FILES)
              + sample_files(root, js_code, JS_SUFFIXES, MAX_SAMPLE_FILES))
    picked += other_sampled_files(root, files)
    return list(dict.fromkeys(picked + [Path(name) for name in CONFIG_FILES if (root / name).is_file()]))


def content_stamp(root: Path, files: list[Path]) -> str:
    """Stamp of the sampled files: relative path, size and mtime of each (a stat per file, no read)."""
    digest = hashlib.sha1()
    for relative in sampled_files(root, files):
        try:
            info = (root / relative).stat()
        except OSError:
            continue
        digest.update(f"{relative.as_posix()}|{info.st_size}|{info.st_mtime_ns}\n".encode())
    return digest.hexdigest()


def render_digest(bullets: list[str], limit: int = MAX_DIGEST_CHARS) -> str:
    """The block: title + "- " bullets without their counts, whole bullets only, within the limit ("" when none)."""
    lines, used = [DIGEST_TITLE], len(DIGEST_TITLE)
    for bullet in bullets:
        text = bullet.strip()
        for pattern, replacement in VOLATILE:
            text = pattern.sub(replacement, text)
        line = f"- {text}"
        if not text or used + 1 + len(line) > limit:
            continue
        lines.append(line)
        used += 1 + len(line)
    return "\n".join(lines) if len(lines) > 1 else ""


def conventions_digest(root: Path | None) -> str:
    """
    The digest of a project ("" when it has no detectable conventions or no root). Cached per project by the content
    stamp of the sampled files; deterministic; never raises. Callers gate it with agent.conventions_digest.
    """
    if root is None:
        return ""
    root = Path(root)
    key = str(root)
    try:
        files = walk_sources(root)
        stamp = content_stamp(root, files)
        with _lock:
            cached = _cache.get(key)
        if cached is not None and cached[0] == stamp:
            return cached[1]
        digest = render_digest(extract_conventions(root, files))
        with _lock:
            if len(_cache) >= MAX_CACHED_PROJECTS and key not in _cache:
                _cache.pop(next(iter(_cache)))
            _cache[key] = (stamp, digest)
        return digest
    except Exception as exc:                    # a help: the notes never fail because of it
        logger.debug("Conventions digest of %s not built: %s", root, exc)
        return ""


def clear_cache() -> None:
    with _lock:
        _cache.clear()
