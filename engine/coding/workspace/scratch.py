"""
Scratch experiments: a per-chat folder OUTSIDE the project for throwaway scripts and probes.

  scratch_dir(context)     <working folder of the chat>/scratch: writable in every sandbox profile, exported to the
                           sandboxed code as $CARLEGID_SCRATCH; the tool descriptions of run_python / run_shell /
                           write_file steer quick experiments there. The ripple check and the code verification
                           ignore it (is_scratch_path).
  begin_turn / probe_files files the agent created IN THE PROJECT during a turn that look like throwaway probes
                           (tmp_*.py, scratch*, debug_*.py, probe_*.py, ...) and that nothing else in the project
                           references are flagged at the end of the turn with a non-blocking card
                           ("move them to the scratch folder or delete them?"): nothing is moved or deleted
                           automatically, the user chooses with one click (a normal chat message).
"""

from __future__ import annotations

import fnmatch
import logging
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.ids import new_id
from engine.core.service_views import ConversationStorage
from engine.sandbox.core.plan import SCRATCH_FOLDER
from engine.core import foreign_dirs

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

CARD_KIND = "scratch"
PROBE_PATTERNS = ("tmp_*.py", "tmp_*.js", "tmp_*.ts", "tmp_*.sh", "temp_*.py", "scratch*", "_scratch*", "debug_*.py",
                  "debug_*.js", "probe_*.py", "probe_*.js", "try_*.py", "experiment_*.py", "test_tmp*.py", "quick_test*.py")
SKIPPED_DIRS = {".git", "node_modules", ".venv", "venv", "env", "__pycache__", ".mypy_cache", ".pytest_cache", "build",
                "dist", "target", ".tox", ".idea", ".vscode", ".next", ".cache", "site-packages"}
MAX_WALK_FILES = 20000
MAX_REFERENCE_FILES = 4000
MAX_REFERENCE_BYTES = 1_000_000
MAX_FLAGGED = 20
TEXT_SUFFIXES = {".py", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".cjs", ".json", ".toml", ".cfg", ".ini", ".yaml", ".yml",
                 ".md", ".rst", ".txt", ".sh", ".mk", ".html", ".css", ".c", ".h", ".cpp", ".hpp", ".rs", ".go", ".java",
                 ".kt", ".rb", ".php", ".cs", ".lua", ".r", ".jl", ".swift", ".scala", ""}

# conversation id -> (project root, probe-like files present at the start of the turn, start time)
_TURNS: dict[str, tuple[Path, set[str], float]] = {}


def scratch_dir(context: "ToolContext") -> Path:
    """The chat's scratch folder (created on demand)."""
    folder = context.workspace / SCRATCH_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def run_hint(path: Path, context: "ToolContext") -> str:
    """
    What to do with a Python file just written in the chat's folder while a project is open: without this line task 03
    wrote runner scripts around its tests ("" for any other file).
    """
    workspace = Path(os.path.realpath(context.workspace))
    real = Path(os.path.realpath(path))
    if context.project_root is None or real.suffix != ".py" or not real.is_relative_to(workspace):
        return ""
    relative = real.relative_to(workspace).as_posix()
    if real.name.startswith("test_") or real.name.endswith("_test.py"):
        return f"\nThis test runs with run_tests target={relative} (the project is on its import path)."
    return f"\nThis script runs with run_python path={relative} (do not type it again)."


def is_scratch_path(path: Path | str, context: "ToolContext") -> bool:
    try:
        real = Path(os.path.realpath(path))
        return real.is_relative_to(Path(os.path.realpath(context.workspace / SCRATCH_FOLDER)))
    except Exception:
        return False


def _is_probe_name(name: str) -> bool:
    lowered = name.lower()
    return any(fnmatch.fnmatch(lowered, pattern) for pattern in PROBE_PATTERNS)


def _walk(root: Path, limit: int = MAX_WALK_FILES):
    count = 0
    for folder, dirs, files in foreign_dirs.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIPPED_DIRS and not d.startswith(".")]
        for name in files:
            count += 1
            if count > limit:
                return
            yield Path(folder) / name


def probe_like_files(root: Path) -> set[str]:
    """Relative paths of the probe-looking files of the project (bounded walk, ignored folders skipped)."""
    return {path.relative_to(root).as_posix() for path in _walk(root) if _is_probe_name(path.name)}


def begin_turn(context: "ToolContext") -> None:
    """Remembers the probe-looking files already in the project: only the new ones are flagged."""
    root = context.project_root
    if root is None:
        _TURNS.pop(context.conversation_id, None)
        return
    try:
        _TURNS[context.conversation_id] = (Path(root), probe_like_files(Path(root)), time.time())
    except OSError as exc:
        logger.debug("Scratch watch not started: %s", exc)


def _referenced(root: Path, candidate: str, others: set[str]) -> bool:
    """True when another file of the project mentions the file (by name or module name)."""
    name = Path(candidate).name
    stem = Path(candidate).stem
    needles = {name.encode(), stem.encode()} if len(stem) > 3 else {name.encode()}
    checked = 0
    for path in _walk(root):
        relative = path.relative_to(root).as_posix()
        if relative == candidate or relative in others or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        checked += 1
        if checked > MAX_REFERENCE_FILES:
            return True                                   # cannot tell: never flag what may be used
        try:
            if path.stat().st_size > MAX_REFERENCE_BYTES:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        if any(needle in data for needle in needles):
            return True
    return False


def probe_files(context: "ToolContext") -> list[str]:
    """New probe-looking files of the turn that nothing else references (relative to the project)."""
    state = _TURNS.pop(context.conversation_id, None)
    if state is None or context.project_root is None:
        return []
    root, before, started = state
    if Path(root) != Path(context.project_root):
        return []
    try:
        new = sorted(probe_like_files(root) - before)
    except OSError:
        return []
    fresh = []
    for relative in new:
        try:
            if (root / relative).stat().st_mtime >= started - 1:
                fresh.append(relative)
        except OSError:
            continue
    flagged = [relative for relative in fresh if not _referenced(root, relative, set(fresh))]
    return flagged[:MAX_FLAGGED]


def scratch_card(files: list[str], context: "ToolContext") -> dict[str, Any]:
    """Non-blocking card: the files, where the scratch folder is, two one-click answers."""
    return {"id": new_id(), "kind": CARD_KIND, "name": "scratch", "files": files,
            "project": str(context.project_root), "scratch": str(scratch_dir(context))}


async def flag_probe_files(services: ConversationStorage, context: "ToolContext", emit) -> dict | None:
    """At the end of a turn: attaches the card to the last answer when probes were left in the project. Never raises."""
    try:
        import asyncio

        from engine.core import stream_events

        if context.project_root is None or context.conversation_id not in _TURNS:
            _TURNS.pop(context.conversation_id, None)
            return None                                   # nothing watched: no thread at all
        files = await asyncio.to_thread(probe_files, context)
        if not files:
            return None
        card = scratch_card(files, context)
        messages = services.conversations.list_messages(context.conversation_id)
        last_assistant = next((m for m in reversed(messages) if m["role"] == "assistant"), None)
        if last_assistant:
            services.conversations.append_attachment(last_assistant["id"], card)
        await emit(stream_events.attachment(card))
        return card
    except Exception as exc:
        logger.warning("Probe files not checked: %s", exc)
        return None
