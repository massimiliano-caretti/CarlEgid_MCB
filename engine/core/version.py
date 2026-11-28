"""
CarlEgid's version (the owner, 2026-11-06): one string in the file config/VERSION, "G:001.0001",
raised by one in its last part with EVERY change (scripts/dev/bump_version.py; the fast gate refuses a change without
it: scripts/ci/check_version.py). The engine serves it (GET /api/version, /api/config), every turn's context carries
it (a person asked "a che versione siamo?" reads it, never guesses), and the interfaces compare it with the version
they were built with (a chat older than the engine says so).

    G:<major, 3 digits>.<minor, 4 digits>     G:001.0001, G:001.0002, ... G:001.9999, G:002.0001
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FILE = ROOT / "config" / "VERSION"
PATTERN = re.compile(r"^G:(\d{3})\.(\d{4})$")
_cache: dict = {}


def parse(text: str) -> tuple[int, int]:
    found = PATTERN.match(str(text or "").strip())
    if not found:
        raise ValueError(f"not a CarlEgid version (G:001.0001): {text!r}")
    return int(found.group(1)), int(found.group(2))


def format_version(major: int, minor: int) -> str:
    return f"G:{major:03d}.{minor:04d}"


def following(text: str) -> str:
    """The next version: the last part raised by one (after .9999 the first part)."""
    major, minor = parse(text)
    return format_version(major + 1, 1) if minor >= 9999 else format_version(major, minor + 1)


def current(path: Path = FILE) -> str:
    """The version in VERSION (read again only when the file changed); "" when it is missing or malformed."""
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return ""
    if _cache.get("stamp") != (str(path), stamp):
        text = path.read_text().strip()
        try:
            parse(text)
        except ValueError:
            text = ""
        _cache.update(stamp=(str(path), stamp), text=text)
    return _cache["text"]


def newer(a: str, b: str) -> bool:
    """a is a later version than b."""
    return parse(a) > parse(b)


__all__ = ["FILE", "current", "following", "format_version", "newer", "parse"]
