"""
The 3-way merge of one text file: the project's current content ("project", what is there now: the user's edits and
the runs merged before), the content the run started from ("base") and the run's content ("run").

  git repository   `git merge-file -p --diff3` on three scratch files: git's own 3-way merge (its diff heuristics),
                   run with the repository's safety overrides (engine/sandbox/git_safety.py: no hook, no filter)
  other folder     the same merge in Python (difflib hunks against the base; changes that overlap or touch conflict)

Both give the merged text with diff3 conflict blocks (<<<<<<< project / ||||||| base / ======= / >>>>>>> run), parsed
into ConflictBlock; splice() puts one resolution per block back, in order. Nothing here writes to the project.
"""

from __future__ import annotations

import difflib
import os
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

OURS, BASE, THEIRS = "project", "base", "run"
OPEN, MIDDLE, SPLIT, CLOSE = "<" * 7, "|" * 7, "=" * 7, ">" * 7
GIT_TIMEOUT_S = 30
GIT, TEXT = "git merge-file", "3-way text merge"


@dataclass
class ConflictBlock:
    line: int                                  # 1-based line of the block's start in the merged text
    ours: list[str] = field(default_factory=list)
    base: list[str] = field(default_factory=list)
    theirs: list[str] = field(default_factory=list)
    before: list[str] = field(default_factory=list)   # a few lines of context around the block (for the model)
    after: list[str] = field(default_factory=list)


@dataclass
class TextMerge:
    text: str                                  # the merged text (with conflict blocks when there are any)
    blocks: list[ConflictBlock] = field(default_factory=list)
    engine: str = TEXT

    @property
    def clean(self) -> bool:
        return not self.blocks


# --------------------------------------------------------------------------- #
# Conflict blocks: parse and splice
# --------------------------------------------------------------------------- #

def _ended(lines: list[str]) -> list[str]:
    """The lines with a final line end (a block's marker always starts on its own line)."""
    return lines[:-1] + [lines[-1] + "\n"] if lines and not lines[-1].endswith(("\n", "\r")) else lines


def _marker(line: str, mark: str) -> bool:
    return line.startswith(mark) and (len(line) == 7 or line[7] in " \r\n")


def has_markers(text: str) -> bool:
    """True when the text still holds a conflict block (a line starting with a full 7-character marker)."""
    return any(_marker(line, OPEN) or _marker(line, CLOSE) for line in text.splitlines())


def parse_blocks(text: str, context: int = 6) -> list[ConflictBlock]:
    """The diff3 conflict blocks of a merged text, in order, with `context` lines around each."""
    lines = text.splitlines(keepends=True)
    blocks: list[ConflictBlock] = []
    index = 0
    while index < len(lines):
        if not _marker(lines[index], OPEN):
            index += 1
            continue
        start, part, block = index, "ours", ConflictBlock(index + 1)
        index += 1
        while index < len(lines) and not _marker(lines[index], CLOSE):
            line = lines[index]
            if _marker(line, MIDDLE):
                part = "base"
            elif _marker(line, SPLIT):
                part = "theirs"
            else:
                getattr(block, part).append(line)
            index += 1
        block.before = [line for line in lines[max(0, start - context):start] if not _marker(line, CLOSE)]
        block.after = lines[index + 1:index + 1 + context]
        blocks.append(block)
        index += 1
    return blocks


def splice(text: str, resolutions: list[str]) -> str:
    """The merged text with each conflict block replaced by its resolution (as many resolutions as blocks)."""
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    chosen = iter(resolutions)
    inside = False
    for line in lines:
        if not inside and _marker(line, OPEN):
            inside = True
            resolution = next(chosen)
            out.append(resolution if not resolution or resolution.endswith("\n") else resolution + "\n")
        elif inside and _marker(line, CLOSE):
            inside = False
        elif not inside:
            out.append(line)
    return "".join(out)


# --------------------------------------------------------------------------- #
# The Python 3-way merge (a folder without git)
# --------------------------------------------------------------------------- #

def _hunks(base: list[str], other: list[str], side: int) -> list[tuple[int, int, list[str], int]]:
    matcher = difflib.SequenceMatcher(None, base, other, autojunk=False)
    return [(i1, i2, other[j1:j2], side) for tag, i1, i2, j1, j2 in matcher.get_opcodes() if tag != "equal"]


def _side(base: list[str], group: list[tuple], side: int, lo: int, hi: int) -> list[str]:
    """base[lo:hi] with the hunks of one side applied."""
    out, at = [], lo
    for i1, i2, lines, owner in group:
        if owner == side:
            out += base[at:i1] + lines
            at = i2
    return out + base[at:hi]


def merge_python(base: str, ours: str, theirs: str) -> TextMerge:
    """The diff3 merge in Python: hunks of either side that overlap (or touch) the same base lines conflict, unless
    both sides made the same change there."""
    if ours == theirs or base == theirs:
        return TextMerge(ours)
    if base == ours:
        return TextMerge(theirs)
    o, a, b = (text.splitlines(keepends=True) for text in (base, ours, theirs))
    hunks = sorted(_hunks(o, a, 0) + _hunks(o, b, 1), key=lambda hunk: (hunk[0], hunk[1]))
    out: list[str] = []
    at = index = 0
    conflicted = False
    while index < len(hunks):
        lo, hi = hunks[index][0], hunks[index][1]
        group = [hunks[index]]
        index += 1
        while index < len(hunks) and hunks[index][0] <= hi:
            hi = max(hi, hunks[index][1])
            group.append(hunks[index])
            index += 1
        out += o[at:lo]
        sides = {hunk[3] for hunk in group}
        mine, other = _side(o, group, 0, lo, hi), _side(o, group, 1, lo, hi)
        if len(sides) == 1 or mine == other:
            out += mine if 0 in sides else other
        else:
            conflicted = True
            out += [f"{OPEN} {OURS}\n", *_ended(mine), f"{MIDDLE} {BASE}\n", *_ended(o[lo:hi]), f"{SPLIT}\n",
                    *_ended(other), f"{CLOSE} {THEIRS}\n"]
        at = hi
    out += o[at:]
    text = "".join(out)
    return TextMerge(text, parse_blocks(text) if conflicted else [], TEXT)


# --------------------------------------------------------------------------- #
# git merge-file (a git repository)
# --------------------------------------------------------------------------- #

def merge_git(root: Path, base: str, ours: str, theirs: str) -> TextMerge | None:
    """git's 3-way merge of the three texts (None when git could not run: the caller merges in Python)."""
    from engine.sandbox.git_safety import git_argv

    with tempfile.TemporaryDirectory(prefix="carlegid-merge-") as folder:
        names = []
        for name, text in (("project", ours), ("base", base), ("run", theirs)):
            path = Path(folder) / name
            path.write_bytes(text.encode("utf-8"))
            names.append(str(path))
        argv = git_argv(root, "merge-file", "-p", "--diff3", "-L", OURS, "-L", BASE, "-L", THEIRS, *names,
                        cwd_option=False)
        try:
            done = subprocess.run(argv, cwd=folder, capture_output=True, timeout=GIT_TIMEOUT_S,
                                  env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
        except (OSError, subprocess.SubprocessError):
            return None
    if done.returncode < 0 or done.returncode > 127:           # an error, not a count of conflicts
        return None
    text = done.stdout.decode("utf-8", errors="replace")
    return TextMerge(text, parse_blocks(text) if done.returncode else [], GIT)


def merge_text(base: str, ours: str, theirs: str, git_root: Path | None = None) -> TextMerge:
    """The 3-way merge: git's when git_root (a git repository) is given and git runs, otherwise the Python one."""
    if ours == theirs or base == theirs:
        return TextMerge(ours, engine=GIT if git_root else TEXT)
    if git_root is not None:
        merged = merge_git(git_root, base, ours, theirs)
        if merged is not None:
            return merged
    return merge_python(base, ours, theirs)
