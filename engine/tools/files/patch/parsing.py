"""Unified diffs parsed into file patches and hunks."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.tools.files.patch.tool import _Planned


MAX_SUMMARY_CHARS = 3000
MAX_FILES = 40
FAST_APPLY_NOTE = "merged by the apply model "

HUNK_HEADER = re.compile(r"^@@+(?:\s*-(\d+)(?:,(\d+))?\s*(?:\+(\d+)(?:,(\d+))?)?\s*@@+)?")
FENCE = re.compile(r"^\s*```")
NOT_HUNK_LINE = ("diff ", "index ", "--- ", "+++ ", "@@", "new file mode", "deleted file mode", "similarity index",
                 "rename from", "rename to", "old mode", "new mode", "Binary files", "*** Begin Patch", "*** End Patch")
DEV_NULL = "/dev/null"


class PatchError(ValueError):
    """The patch cannot be parsed or applied (nothing is written)."""


class HunkMismatch(PatchError):
    """A hunk does not match an existing file that may be edited: the apply model may merge the patch instead."""

    def __init__(self, message: str, planned: "_Planned", patch: "FilePatch"):
        super().__init__(message)
        self.planned, self.patch = planned, patch


@dataclass
class Hunk:
    old_start: int | None = None                  # line of the @@ header (1-based), None when absent
    lines: list[tuple[str, str]] = field(default_factory=list)    # (" " | "-" | "+", text)
    blank_tail: int = 0                           # trailing context lines that were really empty lines (dropped)
    newline_at_end: bool | None = None            # what "\\ No newline at end of file" says of the new text (None: nothing)

    @property
    def old_lines(self) -> list[str]:
        return [text for op, text in self.lines if op in " -"]

    @property
    def new_lines(self) -> list[str]:
        return [text for op, text in self.lines if op in " +"]

    @property
    def changes(self) -> bool:
        return any(op != " " for op, _ in self.lines)


@dataclass
class FilePatch:
    old_path: str = ""
    new_path: str = ""
    hunks: list[Hunk] = field(default_factory=list)

    @property
    def creates(self) -> bool:
        return self.old_path == DEV_NULL

    @property
    def deletes(self) -> bool:
        return self.new_path == DEV_NULL

    @property
    def path(self) -> str:
        return self.old_path if self.deletes or not self.new_path else self.new_path


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def _header_path(raw: str) -> str:
    """Path of a ---/+++ line: timestamps dropped, quotes removed, a/ b/ prefixes stripped."""
    text = raw.split("\t", 1)[0].strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        text = text[1:-1]
    if text == DEV_NULL:
        return DEV_NULL
    if text.startswith(("a/", "b/")) and len(text) > 2:
        text = text[2:]
    return text


def parse_patch(text: str, default_path: str = "") -> list[FilePatch]:
    """
    Files and hunks of a unified diff. Tolerant: code fences, missing headers (default_path), "@@" without line
    numbers, context lines without their leading space, wrong line counts. Raises PatchError when nothing usable.
    """
    lines = [line for line in (text or "").replace("\r\n", "\n").split("\n") if not FENCE.match(line)]
    files: list[FilePatch] = []
    current: FilePatch | None = None
    hunk: Hunk | None = None
    git_paths: tuple[str, str] | None = None

    def close_hunk() -> None:
        nonlocal hunk
        if hunk is not None:
            while hunk.blank_tail and hunk.lines and hunk.lines[-1] == (" ", ""):
                hunk.lines.pop()                       # empty lines after the hunk (before the next file)
                hunk.blank_tail -= 1
            if hunk.lines and current is not None:
                current.hunks.append(hunk)
        hunk = None

    def start_file(old: str = "", new: str = "") -> FilePatch:
        close_hunk()
        patch = FilePatch(old, new)
        files.append(patch)
        return patch

    index = 0
    while index < len(lines):
        line = lines[index]
        if line.startswith("diff --git "):
            parts = line[len("diff --git "):].split(" ")
            git_paths = (_header_path(parts[0]), _header_path(parts[-1])) if len(parts) >= 2 else None
            current = start_file(*(git_paths or ("", "")))
            index += 1
            continue
        if line.startswith("--- ") and index + 1 < len(lines) and lines[index + 1].startswith("+++ "):
            old, new = _header_path(line[4:]), _header_path(lines[index + 1][4:])
            if current is not None and not current.hunks and hunk is None and git_paths is not None:
                current.old_path, current.new_path = old, new      # headers of the "diff --git" just seen
            else:
                current = start_file(old, new)
            git_paths = None
            index += 2
            continue
        match = HUNK_HEADER.match(line)
        if match:
            close_hunk()
            if current is None:
                if not default_path:
                    raise PatchError("the patch has no file header (--- a/path / +++ b/path) and no path was given")
                current = start_file(default_path, default_path)
            start = match.group(1)
            hunk = Hunk(old_start=int(start) if start is not None else None)
            index += 1
            continue
        if hunk is not None:
            if line.startswith("\\"):                        # "\ No newline at end of file": of the line before it
                if hunk.lines:
                    hunk.newline_at_end = hunk.lines[-1][0] == "-"
                index += 1
                continue
            if line.startswith("--- ") and index + 1 < len(lines) and lines[index + 1].startswith("+++ "):
                close_hunk()
                continue                                     # the header of the next file
            if line[:1] in (" ", "-", "+"):
                hunk.lines.append((line[0], line[1:]))
                hunk.blank_tail = 0
            elif line == "":
                hunk.lines.append((" ", ""))                 # an empty context line that lost its space
                hunk.blank_tail += 1
            elif line.startswith(NOT_HUNK_LINE):
                close_hunk()
                continue                                     # handled by the branches above at the next pass
            else:
                hunk.lines.append((" ", line))               # a context line without its leading space
                hunk.blank_tail = 0
            index += 1
            continue
        index += 1                                           # text before / between files (comments, index lines)
    close_hunk()
    files = [patch for patch in files if patch.hunks or patch.creates]
    if not files:
        raise PatchError("no hunk found: the patch must be a unified diff (--- a/path, +++ b/path, @@ ... @@, then "
                         "lines starting with ' ', '-' or '+')")
    return files
