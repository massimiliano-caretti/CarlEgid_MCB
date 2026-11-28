"""
Shared constants and small helpers of the security gate (levels, severities, limits, tool-output parsing).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Awaitable, Callable

Executor = Callable[[list[str], Path, float, dict[str, str]], Awaitable[tuple[int, str]]]

LIGHT, STANDARD, THOROUGH = "light", "standard", "thorough"
HIGH, MEDIUM, LOW = "high", "medium", "low"
TOOL_TIMEOUT_S = 120.0
MIN_TOOL_S = 3.0
MAX_FILE_BYTES = 1_000_000
MAX_FILES = 60
MAX_ROWS = 40
NO_COLOR_ENV = {"NO_COLOR": "1", "FORCE_COLOR": "0", "TERM": "dumb"}
SKIPPED_DIRS = {"node_modules", ".git", ".venv", "venv", "env", "__pycache__", "dist", "build", "target", "vendor",
                ".next", ".nuxt", ".tox", ".mypy_cache", ".ruff_cache"}


def _json_in(output: str):
    """The JSON value in a tool output (some tools print a line before it, or a summary after it)."""
    text = (output or "").strip()
    decoder = json.JSONDecoder()
    for start in (0, text.find("{"), text.find("[")):
        if start < 0:
            continue
        try:
            return decoder.raw_decode(text, start)[0]      # text after the value is ignored (review 2026-10-29)
        except ValueError:
            continue
    return None


def _clean_name(name) -> str:
    text = str(name or "").replace("\\", "/")
    return text[2:] if text.startswith("./") else text


def _relative_in(name, folder: Path) -> str:
    text = _clean_name(name)
    path = Path(text)
    if path.is_absolute():
        try:
            return path.resolve().relative_to(folder.resolve()).as_posix()
        except (ValueError, OSError):
            return path.as_posix()
    return text


def _read(path: Path) -> str | None:
    try:
        # a latin-1 file is still scanned, not silently skipped; a binary one (NUL bytes) is not (review 2026-10-29)
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return None if "\x00" in text else text
