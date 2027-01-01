"""
Deprecation warnings caused by the model's own change, found in test / command outputs.

A small model writes the API it saw most in training, often an old one (`datetime.utcnow()`, `pd.append`,
`np.float`, `new Buffer()`): the code works today, prints a warning nobody reads and breaks on the next upgrade.
The runs the agent already does (tests, scripts) print those warnings; this module picks the ones located in the
files the turn changed and turns them into a short note asking for the replacement the warning names.

Formats recognised:
  Python    `path:line: DeprecationWarning: message` (plain warnings and the pytest "warnings summary", where the
            same line is indented under the test id); FutureWarning and PendingDeprecationWarning too; the indented
            source line printed after it is kept as context
  Node      `(node:123) [DEP0005] DeprecationWarning: message`, located by the first stack frame outside
            node_modules / node:internal printed after it (--trace-deprecation); without a frame the warning is kept
            only when a changed file is JS/TS, marked "location unknown"

    note = deprecation_note(output, {"app.py"}, root)    # "" when the change uses nothing deprecated
    note = deprecation_note(output, files, root, changed_lines=changed_line_map(turn_changes, root))
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path, PurePath

logger = logging.getLogger(__name__)

DEFAULT_BUDGET_CHARS = 600
MAX_OUTPUT_CHARS = 2_000_000
MAX_MESSAGE_CHARS = 200
MAX_NODE_UNLOCATED = 2
CATEGORIES = "DeprecationWarning|FutureWarning|PendingDeprecationWarning"
PYTHON_WARNING = re.compile(
    rf"^\s*(?P<file>(?:[A-Za-z]:)?[^:\n]*?\.\w+):(?P<line>\d+):\s*(?P<category>{CATEGORIES}):\s*(?P<message>.*)$")
NODE_WARNING = re.compile(r"^\(node:\d+\)\s*(?:\[(?P<code>DEP\d+)\]\s*)?(?P<category>DeprecationWarning):\s*(?P<message>.*)$")
NODE_FRAME = re.compile(r"^\s+at\s+(?:.*?\()?(?P<file>(?:file://)?(?:[A-Za-z]:)?[^():\s][^():]*):(?P<line>\d+):\d+\)?\s*$")
JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts"}
NOTE_HEAD = "Your change uses deprecated APIs (warnings printed by the run, located in the files you changed):"
NOTE_TAIL = "Replace each call with the replacement the warning names (do not silence the warning)."


@dataclass
class DeprecationHit:
    """One deprecation warning from an output."""
    file: str                       # as printed ("" when unknown)
    line: int
    category: str                   # DeprecationWarning | FutureWarning | PendingDeprecationWarning | DEP0005 ...
    message: str
    source: str = ""                # the code line printed after a Python warning


def _python_hit(match: re.Match, following: str) -> DeprecationHit:
    source = following.strip() if following.startswith((" ", "\t")) and not PYTHON_WARNING.match(following) else ""
    return DeprecationHit(match.group("file").strip(), int(match.group("line")), match.group("category"),
                          match.group("message").strip()[:MAX_MESSAGE_CHARS], source[:120])


def _node_hit(match: re.Match, lines: list[str], index: int) -> DeprecationHit:
    category = match.group("code") or match.group("category")
    hit = DeprecationHit("", 0, category, match.group("message").strip()[:MAX_MESSAGE_CHARS])
    for frame in lines[index + 1:index + 12]:
        located = NODE_FRAME.match(frame)
        if not located:
            if frame.strip() and not frame.strip().startswith("at "):
                break
            continue
        file = located.group("file").removeprefix("file://")
        if "node_modules" in file or file.startswith(("node:", "internal/")):
            continue
        hit.file, hit.line = file, int(located.group("line"))
        break
    return hit


def parse_deprecations(output: str) -> list[DeprecationHit]:
    """All deprecation warnings of an output, deduplicated, in order of appearance."""
    lines = (output or "")[:MAX_OUTPUT_CHARS].splitlines()
    hits: list[DeprecationHit] = []
    seen: set[tuple] = set()
    for index, line in enumerate(lines):
        python = PYTHON_WARNING.match(line)
        if python:
            hit = _python_hit(python, lines[index + 1] if index + 1 < len(lines) else "")
        else:
            node = NODE_WARNING.match(line.strip())
            if not node:
                continue
            hit = _node_hit(node, lines, index)
        key = (hit.file, hit.line, hit.category, hit.message)
        if key not in seen:
            seen.add(key)
            hits.append(hit)
    return hits


def _normalise(path: str | Path, root: Path) -> str:
    text = str(path).replace("\\", "/")
    candidate = Path(text) if os.path.isabs(text) or re.match(r"^[A-Za-z]:/", text) else root / text
    try:
        return os.path.normcase(os.path.realpath(candidate)).replace("\\", "/")
    except (OSError, ValueError):
        return text


def _relative(path: str, root: Path) -> str:
    resolved = _normalise(path, root)
    base = _normalise(root, root).rstrip("/") + "/"
    return resolved[len(base):] if resolved.startswith(base) else str(path).replace("\\", "/")


def changed_file_of(hit_file: str, changed: set[str], root: Path) -> str | None:
    """The changed file (normalised) the warning's file is (absolute / relative paths, or a path suffix), or None."""
    if not hit_file:
        return None
    resolved = _normalise(hit_file, root)
    if resolved in changed:
        return resolved
    printed = PurePath(hit_file.replace("\\", "/")).as_posix()
    if os.path.isabs(printed) or re.match(r"^[A-Za-z]:/", printed):     # printed from another checkout / cwd
        return next((c for c in changed if printed.endswith("/" + _relative(c, root))), None)
    if (root / printed).exists():                                       # a different file of the project
        return None
    # relative to a subfolder (cwd of the run)
    return next((c for c in changed if c.endswith("/" + printed.removeprefix("./"))), None)


def in_changed(hit_file: str, changed: set[str], root: Path) -> bool:
    """True when the warning's file is one of the changed files (absolute / relative paths, or a path suffix)."""
    return changed_file_of(hit_file, changed, root) is not None


def changed_line_map(changes, root: Path | str) -> dict[str, set[int] | None]:
    """
    {normalised path: 1-based lines new or changed in the turn} from (path, original text | None) pairs (the shape
    of CheckpointStore.turn_changes); None = the whole file (created in the turn, or unreadable).
    """
    from engine.coding.assist.api_cards import changed_lines

    root = Path(root)
    lines: dict[str, set[int] | None] = {}
    for path, original in changes or ():
        key = _normalise(path, root)
        try:
            current = Path(key).read_text(encoding="utf-8", errors="replace")
        except OSError:
            lines[key] = None
            continue
        lines[key] = None if original is None else changed_lines(original, current)
    return lines


def changed_hits(output: str, changed_files, root: Path | str,
                 changed_lines: dict[str, set[int] | None] | None = None) -> list[DeprecationHit]:
    """
    Warnings located in the changed files (+ up to 2 unlocated Node ones when a changed file is JS/TS).
    changed_lines (changed_line_map): only warnings on lines the turn wrote count; a file not in the map counts whole.
    """
    root = Path(root)
    changed = {_normalise(path, root) for path in changed_files or ()}
    if not changed:
        return []
    js_changed = any(PurePath(path).suffix.lower() in JS_SUFFIXES for path in changed)
    kept: list[DeprecationHit] = []
    unlocated = 0
    for hit in parse_deprecations(output):
        matched = changed_file_of(hit.file, changed, root) if hit.file else None
        if matched is not None:
            lines = (changed_lines or {}).get(matched)
            if lines is not None and hit.line not in lines:
                continue                              # an untouched line: not caused by this change
            kept.append(hit)
        elif not hit.file and js_changed and unlocated < MAX_NODE_UNLOCATED:
            unlocated += 1
            kept.append(hit)
    return kept


def _hit_line(hit: DeprecationHit, root: Path) -> str:
    where = f"{_relative(hit.file, root)}:{hit.line}" if hit.file else "location unknown (run node with --trace-deprecation)"
    line = f"- {where} {hit.category}: {hit.message}"
    return line + (f" [code: {hit.source}]" if hit.source else "")


def deprecation_note(output: str, changed_files, root: Path | str, budget: int = DEFAULT_BUDGET_CHARS,
                     changed_lines: dict[str, set[int] | None] | None = None) -> str:
    """
    Compact note for the model about deprecated APIs used by the changed files, or "". changed_lines
    (changed_line_map): only the lines the turn wrote. Never raises.
    """
    try:
        root = Path(root)
        hits = changed_hits(output, changed_files, root, changed_lines)
        if not hits:
            return ""
        lines = [NOTE_HEAD]
        used = len(NOTE_HEAD) + len(NOTE_TAIL) + 2
        for hit in hits:
            line = _hit_line(hit, root)
            if used + len(line) + 1 > budget:
                line = line[:max(0, budget - used - 4)].rstrip() + "..."
                if len(line) < 40:
                    break
            lines.append(line)
            used += len(line) + 1
            if used >= budget:
                break
        if len(lines) == 1:
            return ""
        return "\n".join(lines + [NOTE_TAIL])
    except Exception as exc:
        logger.warning("deprecation note failed: %s", exc)
        return ""
