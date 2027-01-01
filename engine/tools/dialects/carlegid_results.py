"""
Readers of CarlEgid's own result texts, shared by the dialects' renderers. Each one returns None when the text is not
in the shape it knows (a folded result, a PDF page, a new format): the renderer then shows CarlEgid's text unchanged,
never a guess.

  numbered_read(output)   read_file: the numbered lines, "[lines a-b of N]" and the other notes
  shell_result(output)    run_shell: exit code, output body, notes between them
  write_notes(output)     edit_file / multi_edit / write_file: what is left once the header, the numbered excerpt,
                          the diff and a "no errors" check line are taken out (lint problems, formatter notes)
  match_lines(output)     search_code: the result lines without the header, and the "more" trailer
  listing(output)         find_files / list_directory: the entries without the header line
"""

from __future__ import annotations

import re
from dataclasses import dataclass

NUMBERED = re.compile(r"^ *(\d+)(?:  (.*))?$")
LINES_MARK = re.compile(r"^\[lines (\d+)-(\d+) of (\d+)\]$")
CONTINUE_MARK = re.compile(r"^\[Continue with start_line=\d+\]$")
EXIT_LINE = re.compile(r"^Exit code: (-?\d+)$")
OUTPUT_MARK = "--- output ---"
EXCERPT_HEAD = re.compile(r"^Current .+ \(after the edit\):$")
CLEAN_CHECK = "Syntax / undefined-name check: no errors"
RESULTS_HEAD = re.compile(r"^Results in .+ \(\d+ lines(?:, \d+-\d+ shown)?\):$")
MORE_TRAILER = re.compile(r"^\.\.\. (\d+) more(?: results)?:")
MATCH_LINE = re.compile(r"^(.+?):(\d+):(.*)$")
FILES_HEAD = re.compile(r"^(?:over )?\d+ files in .+:$")
FOLDER_HEAD = re.compile(r"^(?:/|[A-Za-z]:[\\/]|~)")       # list_directory: the folder's path first
SIZE_TAIL = re.compile(r"  +[\d.]+ [KMGT]?B$")
ERROR_PREFIX = "ERROR:"


@dataclass(frozen=True)
class NumberedRead:
    lines: list[str]
    start: int
    end: int
    total: int
    notes: list[str]


def numbered_read(output: str) -> NumberedRead | None:
    """The plain lines of a numbered read_file result, or None for any other shape."""
    rows = output.split("\n")
    marks = [index for index, row in enumerate(rows) if LINES_MARK.match(row)]
    if not marks:
        return None
    body, tail = rows[:marks[0]], rows[marks[0]:]
    lines: list[str] = []
    for row in body:
        found = NUMBERED.match(row)
        if found is None:
            return None
        lines.append(found.group(2) or "")
    start, end, total = (int(group) for group in LINES_MARK.match(tail[0]).groups())
    notes = [row for row in tail[1:] if row.strip() and not CONTINUE_MARK.match(row)]
    return NumberedRead(lines, start, end, total, notes)


@dataclass(frozen=True)
class ShellResult:
    code: int
    body: str
    notes: list[str]


def shell_result(output: str) -> ShellResult | None:
    """Exit code, body and notes of a run_shell result, or None for any other shape."""
    head, marker, body = output.partition(OUTPUT_MARK)
    rows = head.strip("\n").split("\n")
    found = EXIT_LINE.match(rows[0]) if rows else None
    if found is None or not marker:
        return None
    return ShellResult(int(found.group(1)), body[1:] if body.startswith("\n") else body,
                       [row for row in rows[1:] if row.strip()])


def write_notes(output: str) -> str | None:
    """The notes of an edit / write result worth keeping, or None when it is not a success text ("File ...")."""
    rows = output.split("\n")
    if not rows or not rows[0].startswith("File "):
        return None
    kept: list[str] = []
    skipping = None                                   # "excerpt" | "diff"
    for row in rows[1:]:
        if skipping == "excerpt" and NUMBERED.match(row):
            continue
        if skipping == "diff" and row.strip():
            continue
        skipping = None
        if EXCERPT_HEAD.match(row):
            skipping = "excerpt"
        elif row.startswith("--- a/"):
            skipping = "diff"
        elif not row.startswith(CLEAN_CHECK):
            kept.append(row)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()


@dataclass(frozen=True)
class Matches:
    lines: list[str]
    more: int                                         # results left after this page (0: none)


def match_lines(output: str) -> Matches | None:
    """The result lines of a content search, or None for any other shape (no results, semantic search...)."""
    rows = output.split("\n")
    if not rows or not RESULTS_HEAD.match(rows[0]):
        return None
    lines, more = [], 0
    for row in rows[1:]:
        found = MORE_TRAILER.match(row)
        if found is not None:
            more = int(found.group(1))
            continue
        lines.append(row)
    return Matches([row for row in lines if row != ""], more)


def listing(output: str, header: re.Pattern | None = None) -> list[str] | None:
    """The entries of a find_files / list_directory result (header line dropped, sizes cut), or None."""
    rows = [row for row in output.split("\n") if row.strip()]
    if not rows or (header is not None and not header.match(rows[0])):
        return None
    return [SIZE_TAIL.sub("", row) for row in rows[1:] if not row.startswith("... and ")]


def is_error(output: str) -> bool:
    return str(output or "").startswith(ERROR_PREFIX)
