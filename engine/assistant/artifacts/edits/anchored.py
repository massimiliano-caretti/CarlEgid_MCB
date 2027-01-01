"""
Where an `edits` old text goes in an artifact's source file (docs/ARTIFACTS.md §6 "Targeted edits"): tolerant of the
whitespace a small model gets wrong, never a guess.

    text, how = place(text, old, new, label="edit 2", path="index.html")      # Problem when missing or ambiguous

The levels, in order; each one applies only when its block is UNIQUE, and a level that finds several blocks stops
the search with the list of their lines (an ambiguous edit is refused, never placed on the first candidate):

  exact        old occurs exactly once
  trimmed      old without its own leading / trailing blank space occurs exactly once
  indentation  old is one block of whole lines equal to the file's when each line's edge whitespace is ignored
               (engine/tools/files/edit_match.py, the coding agent's own search: a uniform shift or a few lines off,
               new taking the file's indentation)
  spacing      old's words with any run of whitespace between them (blank lines, wrapped attributes, a tab for spaces)

Scope check: every placement is a splice of one span of the file; the text before and after that span is compared
with the original before the edit is accepted, so an edit never changes anything outside the text it matched.
"""

from __future__ import annotations

import re

from engine.assistant.artifacts.edits.common import Problem
from engine.tools.files import edit_match

EXACT, TRIMMED, INDENTATION, SPACING = "exact", "trimmed", "indentation", "spacing"
MAX_CANDIDATES = 6                          # candidate lines named in an ambiguity
MAX_SPACING_TOKENS = 4000                   # a longer old text is matched only up to the indentation level


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _lines_named(numbers: list[int]) -> str:
    shown = ", ".join(str(number) for number in numbers[:MAX_CANDIDATES])
    return shown + (", ..." if len(numbers) > MAX_CANDIDATES else "")


def _ambiguous(label: str, path: str, numbers: list[int], how: str) -> Problem:
    found = (f"is found {len(numbers)} times in {path}" if not how else
             f"matches {len(numbers)} places in {path}{how}")
    return Problem(f"{label}: the old text {found} (lines {_lines_named(numbers)}): add the words or the line around "
                   f"it so that it names one place; nothing was guessed")


def _within(before: str, after: str, start: int, end: int) -> bool:
    """True when `after` differs from `before` only inside before[start:end] (the scope check)."""
    tail = len(before) - end
    return (len(after) >= start + tail and after[:start] == before[:start]
            and after[len(after) - tail:] == before[end:])


def _checked(label: str, before: str, after: str, start: int, end: int) -> str:
    if not _within(before, after, start, end):
        raise Problem(f"{label}: the change would reach outside the text it matched, so nothing was applied: "
                      f"copy old exactly from the source")
    return after


def _block_span(text: str, first: int, count: int) -> tuple[int, int]:
    """Character span of `count` whole lines from the 0-based line `first`."""
    lines = text.splitlines(keepends=True)
    start = sum(len(line) for line in lines[:first])
    return start, start + sum(len(line) for line in lines[first:first + count])


def _by_indentation(text: str, old: str, new: str, label: str, path: str) -> str | None:
    starts = edit_match.tolerant_starts(text, old)
    if not starts:
        return None
    if len(starts) > 1:
        raise _ambiguous(label, path, [start + 1 for start in starts], " when indentation is ignored")
    core = old.strip("\n")
    new_core = new.strip("\n") if core != old else new
    start, end = _block_span(text, starts[0], len(core.splitlines()))
    after = (edit_match.shifted_replacement(text, core, new_core)
             or edit_match.reindented_replacement(text, core, new_core))
    if after is None:
        block = text[start:end]
        fixed = edit_match._reindent(new, block, old)
        if block.endswith("\n") and not fixed.endswith("\n"):
            fixed += "\n"
        after = text[:start] + fixed + text[end:]
    return _checked(label, text, after, start, end)


def _spacing_pattern(old: str) -> re.Pattern | None:
    words = old.split()
    if not words or len(words) > MAX_SPACING_TOKENS:
        return None
    return re.compile(r"\s+".join(re.escape(word) for word in words))


def _by_spacing(text: str, old: str, new: str, label: str, path: str) -> str | None:
    pattern = _spacing_pattern(old)
    if pattern is None:
        return None
    found = list(pattern.finditer(text))
    if not found:
        return None
    if len(found) > 1:
        raise _ambiguous(label, path, [_line_of(text, match.start()) for match in found],
                         " when spaces and blank lines are ignored")
    start, end = found[0].span()
    line_start = text.rfind("\n", 0, start) + 1
    replacement = new
    if "\n" in new.strip() and not text[line_start:start].strip():     # a block of lines: the file's indentation
        replacement = edit_match._reindent(new.strip("\n"), text[line_start:end], old.strip("\n"))
    if old[:1].isspace():                    # the match starts at old's first word, ends at its last
        replacement = replacement.lstrip()
    if old[-1:].isspace():
        replacement = replacement.rstrip()
    return _checked(label, text, text[:start] + replacement + text[end:], start, end)


def place(text: str, old: str, new: str, label: str = "edit", path: str = "the file") -> tuple[str, str]:
    """(the text with old replaced by new, the level that placed it); Problem with the reason otherwise."""
    if not old.strip():
        raise Problem(f"{label}: old is empty: copy the text to change from the source")
    count = text.count(old)
    if count == 1:
        start = text.index(old)
        return _checked(label, text, text.replace(old, new, 1), start, start + len(old)), EXACT
    if count > 1:
        raise _ambiguous(label, path, edit_match.occurrence_lines(text, old), "")
    stripped = old.strip()
    count = text.count(stripped)
    if count == 1:
        start = text.index(stripped)
        return _checked(label, text, text.replace(stripped, new, 1), start, start + len(stripped)), TRIMMED
    if count > 1:
        raise _ambiguous(label, path, edit_match.occurrence_lines(text, stripped), "")
    placed = _by_indentation(text, old, new, label, path)
    if placed is not None:
        return placed, INDENTATION
    placed = _by_spacing(text, old, new, label, path)
    if placed is not None:
        return placed, SPACING
    raise Problem(f"{label}: the old text is not in {path} (copy it exactly){nearest_hint(text, old)}")


def nearest_hint(text: str, old: str) -> str:
    """'; the nearest line is: "..."' (line N), "" when no line is close."""
    import difflib

    probe = next((line.strip() for line in old.splitlines() if line.strip()), "")
    lines = [(number, line.strip()) for number, line in enumerate(text.splitlines(), 1) if line.strip()]
    found = difflib.get_close_matches(probe, [line for _, line in lines], n=1, cutoff=0.4) if probe and lines else []
    if not found:
        return ""
    number = next(number for number, line in lines if line == found[0])
    return f'; the nearest line is: "{found[0][:120]}" (line {number})'


__all__ = ["EXACT", "INDENTATION", "SPACING", "TRIMMED", "nearest_hint", "place"]
