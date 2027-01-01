"""Collection of the facts, their cache per project, and the environment note of a turn."""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

from engine.coding.workspace.environment.ecosystems import _node, _python, _simple_runtimes, _tests
from engine.coding.workspace.environment.facts import CACHE_TTL_S, EnvironmentFacts, WATCHED_FILES, _system


# --------------------------------------------------------------------------- #
# Collection and cache
# --------------------------------------------------------------------------- #

_cache: dict[str, tuple[tuple, float, EnvironmentFacts]] = {}
_lock = threading.Lock()


def _fingerprint(root: Path, default_python: str) -> tuple:
    stamps = []
    for name in WATCHED_FILES:
        try:
            stamps.append((root / name).stat().st_mtime_ns)
        except OSError:
            stamps.append(0)
    return default_python, tuple(stamps), os.environ.get("PATH", "")


def collect_facts(root: Path, default_python: str = "") -> EnvironmentFacts:
    """Facts of the project (cached while its manifests, lockfiles, interpreter and PATH do not change)."""
    root = Path(root).resolve()
    default_python = default_python or sys.executable
    key = _fingerprint(root, default_python)
    with _lock:
        cached = _cache.get(str(root))
        if cached and cached[0] == key and time.monotonic() - cached[1] < CACHE_TTL_S:
            return cached[2]
    facts = EnvironmentFacts(str(root), system=_system())
    for step in (lambda: _python(root, default_python, facts), lambda: _node(root, facts),
                 lambda: _simple_runtimes(root, facts), lambda: _tests(root, default_python, facts)):
        try:
            step()
        except Exception as exc:                           # facts are a help: one ecosystem failing never breaks them
            facts.warnings.append(f"environment detection incomplete ({type(exc).__name__})")
    with _lock:
        _cache[str(root)] = (key, time.monotonic(), facts)
    return facts


def cached_facts(root: Path) -> EnvironmentFacts | None:
    """The facts already collected for the project (never computes: safe on the event loop)."""
    cached = _cache.get(str(Path(root).resolve()))
    return cached[2] if cached else None


def environment_turn_note(root: Path | None, default_python: str, previous_notes: list[str]) -> str:
    """
    The environment note for this turn: "" when the chat already received the same note (once per chat; it is
    given again only when the environment changed, e.g. a new dependency or another interpreter).
    """
    if root is None:
        return ""
    note = collect_facts(root, default_python).note()
    if not note or any(note in previous for previous in previous_notes):
        return ""
    return note
