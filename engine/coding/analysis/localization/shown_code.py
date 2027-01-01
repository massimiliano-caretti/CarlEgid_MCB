"""
The localized code, shown with the localization note (agent.localized_code, off by default).

The localization names the files most likely at fault, but the model still has to open each one: a step and a few
seconds per file, and a small model often probes the behaviour with scripts long before it opens the file that defines
it (review 2026-12-25: nine probes before the 27 lines that held the cause). In a small project the candidate files are
shown whole; in a large one the localized ranges, then the files that still fit. Never more than MAX_CHARS, no model
call. What is shown whole counts as read for the edit tools.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

MAX_CHARS = 6000                     # about 1,700 tokens: less than the calls that would read the same code
MAX_FILE_BYTES = 200_000
TITLE = "## The code of these places (as it is now: no need to read it again before an edit)"


@dataclass(frozen=True)
class Shown:
    path: str
    start: int
    end: int
    text: str


def enabled(settings) -> bool:
    return str(getattr(settings, "localized_code", "off") or "off").strip().lower() in ("auto", "on", "true")


def _read(root: Path, path: str) -> list[str] | None:
    target = (root / path).resolve()
    try:
        if not target.is_relative_to(root.resolve()) or target.stat().st_size > MAX_FILE_BYTES:
            return None
        return target.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None


def _size(lines: list[str]) -> int:
    return sum(len(line) + 1 for line in lines)


def pick(root: Path, localization, max_chars: int = MAX_CHARS) -> list[Shown]:
    """The files of the ranges, then the other candidates, whole while they fit; of a file too long, its ranges."""
    from engine.coding.analysis.localization.frames import is_test_path
    from engine.tools.files.files import SENSITIVE_NAME_PATTERN

    ranges = list(getattr(localization, "ranges", None) or [])
    paths = list(dict.fromkeys([r.path for r in ranges] + [f.path for f in getattr(localization, "files", None) or []]))
    shown: list[Shown] = []
    left = max_chars
    for path in paths:
        if is_test_path(path) or SENSITIVE_NAME_PATTERN.search(path):
            continue
        lines = _read(root, path)
        if not lines or not any(line.strip() for line in lines):
            continue
        spans = [(1, len(lines))] if _size(lines) <= left else sorted(
            {(max(1, r.start), min(len(lines), max(r.start, r.end))) for r in ranges if r.path == path})
        for start, end in spans:
            part = lines[start - 1:end]
            if part and _size(part) <= left:
                left -= _size(part)
                shown.append(Shown(path, start, end, "\n".join(part)))
    return shown


def note(shown: list[Shown]) -> str:
    return "\n".join([TITLE, *(f"{s.path}:{s.start}-{s.end}\n```\n{s.text}\n```" for s in shown)]) if shown else ""


def add(loop, root: Path, localization) -> bool:
    """The note after the localization's; a turn whose failing test was already shown with its code gets none."""
    if not enabled(getattr(loop._services.settings, "agent", None)) or getattr(loop, "failure_reproduced", False):
        return False
    shown = pick(root, localization)
    if not shown:
        return False
    loop.add_note(note(shown))
    reads = getattr(loop._services, "file_reads", None)
    if reads is not None:
        for part in shown:
            reads.record(loop._ctx.conversation_id, root / part.path)
            reads.saw_lines(loop._ctx.conversation_id, root / part.path, part.start, part.end)
    return True
