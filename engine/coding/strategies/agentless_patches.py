"""
Pure helpers of the agentless safe mode (agentless.py): the code shown to the model, the SEARCH/REPLACE blocks of
its answers (parsed, applied with a whitespace-tolerant match), unified and normalized diffs (equal for patches that
do the same thing: the majority vote), and the first code block of an answer (the reproduction test).
"""

from __future__ import annotations

import difflib
import re
from pathlib import Path

CONTEXT_FILES = 3                    # localized files shown to the model
EXTRA_CHARS = 9000                   # further localized files, whole, while the code shown stays within this size
FILE_CHARS = 9000                    # a whole file up to this size, else the localized region
REGION_MARGIN = 40                   # lines around a localized range when the file is too large
COMMENT_LINE = re.compile(r"^\s*(#|//|/\*|\*)")


def code_context(root: Path, localization, max_files: int = CONTEXT_FILES) -> tuple[str, dict[str, str]]:
    """
    Text shown to the model (localized files, whole or the localized regions) and the files' current contents. In a
    small project the other localized files follow while the whole stays within EXTRA_CHARS: the cause is often one
    call away from the named code, and a patch may only change a file shown here. An empty file takes no place.
    """
    paths: list[str] = []
    for location in getattr(localization, "ranges", []) or []:
        if location.path not in paths:
            paths.append(location.path)
    for candidate in getattr(localization, "files", []) or []:
        if candidate.path not in paths:
            paths.append(candidate.path)
    from engine.coding.analysis.localization import is_test_path
    blocks, contents, size = [], {}, 0
    for path in (p for p in paths if not is_test_path(p)):
        try:
            text = (Path(root) / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if not text.strip() or (len(contents) >= max_files and size + len(text) > EXTRA_CHARS):
            continue
        contents[path] = text
        if len(text) <= FILE_CHARS:
            shown = text
        else:
            lines = text.splitlines()
            spans = [(r.start, r.end) for r in localization.ranges if r.path == path] or [(1, 1)]
            keep: set[int] = set()
            for start, end in spans:
                keep.update(range(max(1, start - REGION_MARGIN), min(len(lines), max(end, start) + REGION_MARGIN) + 1))
            shown, previous = [], 0
            for number in sorted(keep):
                if previous and number != previous + 1:
                    shown.append("...")
                shown.append(lines[number - 1])
                previous = number
            shown = "\n".join(shown)[:FILE_CHARS]
        size += len(shown)
        blocks.append(f"{path}\n```\n{shown}\n```")
    return "\n\n".join(blocks), contents


def parse_blocks(answer: str) -> list[tuple[str, str, str]]:
    """(path, search, replace) of every SEARCH/REPLACE block; the path is the last plain line before the block."""
    blocks: list[tuple[str, str, str]] = []
    path, state, search, replace = "", "", [], []
    for line in (answer or "").splitlines():
        marker = line.strip()
        if state == "" and re.match(r"^<{5,9} ?SEARCH$", marker):
            state, search, replace = "search", [], []
        elif state == "search" and re.match(r"^={5,9}$", marker):
            state = "replace"
        elif state == "replace" and re.match(r"^>{5,9} ?REPLACE$", marker):
            if path:
                blocks.append((path, "\n".join(search), "\n".join(replace)))
            state = ""
        elif state == "search":
            search.append(line)
        elif state == "replace":
            replace.append(line)
        elif marker and not marker.startswith("```"):
            candidate = marker.strip("`*#: ").split()[-1] if marker.strip("`*#: ") else ""
            if re.match(r"^[\w./-]+\.\w{1,6}$", candidate):
                path = candidate
    return blocks


def _replace_once(text: str, search: str, replace: str) -> str | None:
    if search and text.count(search) == 1:
        return text.replace(search, replace, 1)
    # Tolerant match: same lines once trailing whitespace is ignored
    lines = text.split("\n")
    wanted = [line.rstrip() for line in search.split("\n")]
    while wanted and not wanted[-1]:
        wanted.pop()
    while wanted and not wanted[0]:
        wanted.pop(0)
    if not wanted:
        return None
    hits = [i for i in range(len(lines) - len(wanted) + 1)
            if [line.rstrip() for line in lines[i:i + len(wanted)]] == wanted]
    if len(hits) != 1:
        return None
    start = hits[0]
    return "\n".join(lines[:start] + replace.split("\n") + lines[start + len(wanted):])


def apply_blocks(contents: dict[str, str], blocks: list[tuple[str, str, str]]) -> tuple[dict[str, str], str]:
    """New contents of the files touched by the blocks; ({}, problem) when a block does not apply."""
    if not blocks:
        return {}, "no SEARCH/REPLACE block"
    result: dict[str, str] = {}
    for path, search, replace in blocks:
        key = path if path in contents else path.removeprefix("./")
        if key not in contents:
            return {}, f"{path} is not one of the localized files"
        current = result.get(key, contents[key])
        updated = _replace_once(current, search, replace)
        if updated is None:
            return {}, f"the SEARCH text was not found exactly once in {key}"
        result[key] = updated
    return {path: text for path, text in result.items() if text != contents[path]}, ""


def unified_diff(contents: dict[str, str], changed: dict[str, str]) -> str:
    lines: list[str] = []
    for path in sorted(changed):
        lines += difflib.unified_diff(contents[path].splitlines(), changed[path].splitlines(), f"a/{path}", f"b/{path}",
                                      lineterm="", n=2)
    return "\n".join(lines)


def normalize_diff(diff: str) -> str:
    """Changed lines without whitespace, blank lines and comments: equal for patches that do the same thing."""
    kept = []
    for line in diff.splitlines():
        if line.startswith(("+++", "---", "@@")) or line[:1] not in "+-":
            continue
        body = line[1:]
        if not body.strip() or COMMENT_LINE.match(body):
            continue
        kept.append(line[0] + re.sub(r"\s+", "", body))
    return "\n".join(kept)


def first_code_block(text: str) -> str:
    match = re.search(r"```[\w.+-]*\n(.*?)```", text or "", re.DOTALL)
    return (match.group(1) if match else (text or "")).strip() + "\n"


def current_text(path: Path) -> str | None:
    """A project file's text as code_context read it (None: unreadable): a patch never overwrites a file edited since."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


__all__ = ["CONTEXT_FILES", "FILE_CHARS", "REGION_MARGIN", "COMMENT_LINE", "code_context", "parse_blocks", "apply_blocks",
           "unified_diff", "normalize_diff", "first_code_block", "current_text"]
