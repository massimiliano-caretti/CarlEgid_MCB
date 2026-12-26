"""
The first part of a file whose write_file was cut at the output limit, and how the rest joins it
(agent.cut_write_resume, engine/agents/loop/cut_write.py). The part lives with the refused texts (rejected_edit.py),
never on disk: half a test file cannot pass, half a file cannot replace a good one. It is written only together with
what the model adds to it, by the same tools, permissions and guards as any write.

  kept_part(path, text)          the text up to a clean place: the end of a block near the end, else the last whole line
  anchor(kept)                   its last lines, enough to be found once: the old_text to continue from
  continued(kept, old, new)      an edit whose old_text is the end of the kept part: the two joined at the seam
  resumed(...)                   a write_file that holds only the rest: joined too, instead of losing the first part
  lost_names(before, after)      what an existing file defines and the new text does not have (yet)

THE SEAM. new_text is asked to begin with the lines of old_text. Small models also repeat more lines than that, or none
of them. The longest end of the kept part that new_text begins with is taken once, so no line is doubled; a new_text
that repeats nothing is added after the kept part, so no line is lost. Only a new_text that rewrites the last line
(its first line looks like the old one) is a normal edit. The result shows the lines around the seam.
"""

from __future__ import annotations

import difflib
import re
from pathlib import Path
from typing import Any

MIN_LINES = 10                      # less than this is quickly written again
GIVE_UP_LINES = 40                  # at most this many written lines are given up for a clean place ...
GIVE_UP_SHARE = 0.25                # ... and at most this share of the text
MAX_CHECKS = 8                      # syntax checks to find it
ANCHOR_LINES = 12                   # an anchor longer than this: the same lines over and over, a model that loops
OVERLAP_LINES = 80
HEAD_LINES = 15                     # the lines that tell a file written again from the rest of it
SAME_LINE = 0.8                     # a first line this similar to the old one is that line changed
SEAM_LINES = 3
LEADING = re.compile(r"^\s*(?:@|#|//|/\*|\*)")             # a decorator or comment belongs to the block below it
CLOSING = re.compile(r"^\s*(?:[)\]}]|else\b|elif\b|except\b|finally\b|end\b|catch\b)")
DEFINITION = re.compile(
    r"^[ \t]*(?:(?:export|default|public|private|protected|internal|static|abstract|final|async|pub(?:\([^)]*\))?|"
    r"unsafe|override|open|data|sealed)\s+)*"
    r"(?:def|class|function\*?|func|fn|fun|interface|struct|enum|trait|type|const|let|var)\s+(?:\([^)]*\)\s*)?"
    r"([A-Za-z_$][\w$]*)", re.MULTILINE)


# --------------------------------------------------------------------------- #
# What is kept
# --------------------------------------------------------------------------- #

def _joined(lines: list[str]) -> str:
    while lines and not lines[-1].strip():
        lines = lines[:-1]
    return "\n".join(lines) + "\n" if lines else ""


def _block_starts(lines: list[str]) -> list[int]:
    """Where a block begins near the end, the outermost and latest first."""
    lowest = max(1, len(lines) - GIVE_UP_LINES, int(len(lines) * (1 - GIVE_UP_SHARE)))
    found = []
    for index in range(len(lines) - 1, lowest - 1, -1):
        line = lines[index]
        if not line.strip() or CLOSING.match(line) or LEADING.match(lines[index - 1]):
            continue
        if not lines[index - 1].strip() or not line[0].isspace():
            found.append((len(line) - len(line.lstrip()), -index))
    return [-index for _, index in sorted(found)[:MAX_CHECKS]]


def kept_part(path: Path, text: str) -> str:
    """
    The part of a cut text worth keeping, ending with a newline ("" = none). The last line has no newline: it may be
    half, so it always goes (when it begins a block, the block before it is whole). Then back to the start of the last
    block when what stands before it has no syntax error and little is given up; a language with no parser here, or one
    block that fills the file: the last whole line.
    """
    from engine.coding.workspace.edit_guard import check_syntax

    whole, _, half = text.replace("\r\n", "\n").rpartition("\n")
    if "\ufffd" in whole:                                  # a character lost on the way: nothing from its line on
        whole, half = whole[:whole.index("\ufffd")].rpartition("\n")[0], ""
    lines = whole.split("\n")
    for start in _block_starts([*lines, half]):
        before = _joined(lines[:start])
        checked = check_syntax(path, before)
        if checked is None:
            break
        if not checked.issues:
            return before
    return _joined(lines)


def anchor(kept: str) -> str:
    """The last lines of the kept part, as few as are found once in it ("" = they repeat: not a text to go on from)."""
    lines = kept.rstrip("\n").split("\n")
    for count in range(1, min(ANCHOR_LINES, len(lines)) + 1):
        tail = "\n".join(lines[-count:])
        if lines[-count].strip() and kept.count(tail) == 1:
            return tail
    return ""


def go_on(name: str, kept: str) -> str:
    """How to continue, with the exact lines to continue from."""
    return (f"Continue with edit_file on {name}: old_text = exactly these last lines of the kept part:\n{anchor(kept)}\n"
            "and new_text = the same lines followed by the next part (only the same lines when nothing is missing).")


# --------------------------------------------------------------------------- #
# The rest joins it
# --------------------------------------------------------------------------- #

def _overlap(kept: list[str], new: list[str]) -> int:
    """How many lines at the start of `new` are the last ones of `kept` (which ends with a line that is not blank)."""
    kept, new = [line.rstrip() for line in kept[-OVERLAP_LINES:]], [line.rstrip() for line in new[:OVERLAP_LINES]]
    return next((count for count in range(min(len(kept), len(new)), 0, -1) if kept[-count:] == new[:count]), 0)


def _join(kept: str, new: str) -> tuple[str, str]:
    """(the two texts with the lines they share taken once, the lines around the seam)."""
    first, rest = kept.rstrip("\n").split("\n"), new.replace("\r\n", "\n").split("\n")
    lines = first + rest[_overlap(first, rest):]
    seam = range(max(0, len(first) - SEAM_LINES), min(len(lines), len(first) + SEAM_LINES))
    text = "\n".join(lines)
    return (text if text.endswith("\n") else text + "\n",
            "\nAround the place where the two parts join (check that no line is missing or double):\n"
            + "\n".join(f"{number + 1:>5}  {lines[number]}" for number in seam))


def continued(kept: str, old_text: str, new_text: str) -> tuple[str, str] | None:
    """(the joined text, the seam) of an edit that continues the kept part; None = any other edit."""
    old = [line.strip() for line in old_text.strip("\r\n").splitlines()]
    lines = kept.rstrip("\n").split("\n")
    if not any(old) or [line.strip() for line in lines[-len(old):]] != old:
        return None                                        # not its end
    new = new_text.replace("\r\n", "\n").split("\n")
    if not _overlap(lines, new):
        first = next((line.strip() for line in new if line.strip()), "")
        if not first or difflib.SequenceMatcher(None, first, next(line for line in old if line)).ratio() >= SAME_LINE:
            return None                                    # the last lines changed or removed: a normal edit
    return _join(kept, new_text)


def _is_rewrite(kept: str, content: str) -> bool:
    """The file from its beginning again: its first line, or one of its first lines, is one of the kept part's."""
    def head(text: str) -> set[str]:
        lines = [line.strip() for line in text.splitlines() if line.strip()][:HEAD_LINES]
        return {line for line in lines if len(line) > 3 and any(char.isalpha() for char in line)}
    first, again = (text.strip().split("\n")[0].rstrip() for text in (kept, content))
    return first == again or bool(head(kept) & head(content))


def added(kept: str, content: str) -> tuple[str, str]:
    """(text, seam) of a whole-file write after a cut one: its content, or the kept part and the rest it holds."""
    return (content, "") if not content.strip() or _is_rewrite(kept, content) else _join(kept, content)


def lost_names(before: str | None, after: str) -> list[str]:
    """What the existing file defines and `after` does not (in its order): `after` is not the whole file yet."""
    there = set(DEFINITION.findall(after))
    return list(dict.fromkeys(name for name in DEFINITION.findall(before or "") if name not in there))


def unfinished(context: Any, path: Path, before: str | None, after: str) -> str:
    """The refusal when `after` would replace an existing file it does not cover yet, kept to go on ("" = it covers it)."""
    from engine.tools.files import rejected_edit

    lost = lost_names(before, after)
    if not lost:
        return ""
    rejected_edit.keep_cut(context, path, before, after)
    return (f"{path.name} is unchanged on disk: your part is added to the kept text, which still lacks what the file "
            f"defines: {', '.join(lost[:12])}{', ...' if len(lost) > 12 else ''}. {go_on(path.name, after)} If those are "
            "to be removed, remove them with edits of the file afterwards.")


def resumed(context: Any, path: Path, before: str | None, content: str) -> tuple[str, str, str]:
    """write_file of a file with a kept part: (the content to write, a line for the result, a refusal)."""
    from engine.tools.files import rejected_edit

    kept = rejected_edit.cut_kept(context, path, before)
    if kept is None:
        return content, "", ""
    text, seam = added(kept, content)
    if not seam and content.strip() and (left := lost_names(kept, content)):
        # taken for the file written again (it begins with the same lines, often only the imports), so it stands alone:
        # said, because a rest that repeats the imports looks the same
        return content, (f"\n(this text replaces the kept first part, which also defined: {', '.join(left[:12])}"
                         f"{', ...' if len(left) > 12 else ''}. If they are still needed, add them with edit_file)"), ""
    return (text, f"\n(this is the rest of the file: it was added after its kept first part){seam}",
            unfinished(context, path, before, text)) if seam else (content, "", "")


__all__ = ["MIN_LINES", "added", "anchor", "continued", "go_on", "kept_part", "lost_names", "resumed", "unfinished"]
