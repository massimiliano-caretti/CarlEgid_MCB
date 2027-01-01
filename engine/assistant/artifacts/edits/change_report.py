"""
What a publish changed, in one line per file, for the model to verify its own change (docs/ARTIFACTS.md §6
"Targeted edits"): the tool result of artifact_publish ends with it.

    line = describe("index.html", before, after)
        'index.html: lines 12-14 and 40 changed (+3 -1 lines), 2,345 -> 2,410 bytes; the other 118 lines are as they were'
    lines = report({"index.html": before}, files)     # one line per text file of the publish ([] when none)

The diff is computed on the lines between the common head and tail (fast on a large file with a small change);
a middle longer than MAX_DIFF_LINES is named as one range.
"""

from __future__ import annotations

import difflib

MAX_DIFF_LINES = 4000
MAX_RANGES = 5


def _trimmed(a: list[str], b: list[str]) -> tuple[int, int]:
    """(lines equal at the head, lines equal at the tail) of a and b, never overlapping."""
    head = 0
    while head < len(a) and head < len(b) and a[head] == b[head]:
        head += 1
    tail = 0
    while tail < len(a) - head and tail < len(b) - head and a[-1 - tail] == b[-1 - tail]:
        tail += 1
    return head, tail


def _hunks(a: list[str], b: list[str]) -> list[tuple[int, int, int, int]]:
    """(i1, i2, j1, j2) of every change, 0-based, a's lines i1:i2 became b's j1:j2."""
    head, tail = _trimmed(a, b)
    mid_a, mid_b = a[head:len(a) - tail], b[head:len(b) - tail]
    if not mid_a and not mid_b:
        return []
    if max(len(mid_a), len(mid_b)) > MAX_DIFF_LINES:
        return [(head, head + len(mid_a), head, head + len(mid_b))]
    matcher = difflib.SequenceMatcher(None, mid_a, mid_b, autojunk=False)
    return [(head + i1, head + i2, head + j1, head + j2)
            for tag, i1, i2, j1, j2 in matcher.get_opcodes() if tag != "equal"]


def _range(j1: int, j2: int) -> str:
    if j2 <= j1:
        return f"after {j1}" if j1 else "at the start"
    return str(j1 + 1) if j2 == j1 + 1 else f"{j1 + 1}-{j2}"


def describe(path: str, before: str, after: str) -> str:
    """The change of one file in one line (see the module doc)."""
    if before == after:
        return f"{path}: unchanged"
    a, b = before.splitlines(), after.splitlines()
    hunks = _hunks(a, b)
    added = sum(j2 - j1 for _, _, j1, j2 in hunks)
    removed = sum(i2 - i1 for i1, i2, _, _ in hunks)
    ranges = [_range(j1, j2) for _, _, j1, j2 in hunks]
    shown = ", ".join(ranges[:MAX_RANGES]) + (f" and {len(ranges) - MAX_RANGES} more" if len(ranges) > MAX_RANGES
                                               else "")
    kept = len(a) - removed
    size = f"{len(before.encode('utf-8')):,} -> {len(after.encode('utf-8')):,} bytes"
    where = f"lines {shown} changed" if hunks else "only the line endings changed"
    return f"{path}: {where} (+{added} -{removed} lines), {size}; the other {kept} lines are as they were"


def report(before: dict[str, str], files: list[dict]) -> list[str]:
    """One line per text file of `files` ([{path, content}]): changed against `before` {path: text}, or new."""
    lines = []
    for item in files:
        path, content = str(item.get("path") or ""), item.get("content")
        if not path or "content" in item and content is None:
            if path and path in before:
                lines.append(f"{path}: removed")
            continue
        if not isinstance(content, str):
            continue
        if path in before:
            lines.append(describe(path, before[path], content))
        else:
            lines.append(f"{path}: new file, {len(content.splitlines())} lines")
    return lines


__all__ = ["describe", "report"]
