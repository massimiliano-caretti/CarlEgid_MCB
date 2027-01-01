"""
Placing and applying hunks. agent.edit_matching exact (the default, engine/tools/files/edit_match.py): a hunk goes only
where its context and removed lines occur exactly and once; the @@ line number only breaks a tie between several exact
occurrences (the nearest one, never two at the same distance); a hunk whose indentation alone is off, in one regular way,
is placed on the one block it can be (edit_indent.py); a miss names the closest region of the file. tolerant: as
before, exact then whitespace-tolerant, fuzz and near matches (the package docstring).
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass

from engine.tools.files import edit_indent, edit_match
from engine.tools.files.edit import closest_lines

from engine.tools.files.patch.parsing import PatchError
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.tools.files.patch.parsing import Hunk

MAX_FUZZ = 2                     # context lines that may be dropped at each edge of a hunk
NEAR_MATCH_RATIO = 0.88          # near match: average similarity of the lines of the window at least this
NEAR_MATCH_LINE_RATIO = 0.6      # ... and every line at least this
NEAR_MATCH_MARGIN = 0.04         # ... and the best window better than the second by this much
NEAR_MATCH_MAX_LINES = 200_000   # files longer than this skip the near-match search (cost)


# --------------------------------------------------------------------------- #
# Applying the hunks of one file
# --------------------------------------------------------------------------- #

def _indent(text: str) -> str:
    return text[:len(text) - len(text.lstrip())]


def _equal_exact(a: str, b: str) -> bool:
    return a == b


def _equal_rstrip(a: str, b: str) -> bool:
    return a.rstrip() == b.rstrip()


def _equal_strip(a: str, b: str) -> bool:
    return a.strip() == b.strip()


MATCHERS = (("exact", _equal_exact), ("trailing spaces ignored", _equal_rstrip), ("indentation adjusted", _equal_strip))


@dataclass
class Placement:
    start: int                    # 0-based first line of the window in the original file
    lines: list[tuple[str, str]]  # hunk lines actually matched (fuzz may drop edge context)
    how: str = "exact"


def _free(start: int, length: int, taken: list[tuple[int, int]]) -> bool:
    end = start + length
    return all(end <= a or start >= b for a, b in taken) if length else all(not (a < start < b) for a, b in taken)


def _positions(content: list[str], old: list[str], equal, taken: list[tuple[int, int]]) -> list[int]:
    if not old:
        return []
    first = old[0]
    last_start = len(content) - len(old)
    found = []
    for start in range(0, last_start + 1):
        if not equal(content[start], first):
            continue
        if all(equal(content[start + k], old[k]) for k in range(1, len(old))) and _free(start, len(old), taken):
            found.append(start)
    return found


def _pick(found: list[int], hint: int | None, cursor: int) -> int:
    """The match nearest to the header's line (or the first after the previous hunk when there is no header)."""
    if hint is not None:
        return min(found, key=lambda start: (abs(start - hint), start))
    after = [start for start in found if start >= cursor]
    return after[0] if after else found[0]


def _fuzzed(lines: list[tuple[str, str]], head: int, tail: int) -> list[tuple[str, str]] | None:
    """The hunk lines without `head` leading and `tail` trailing CONTEXT lines (None when they are not context)."""
    if head + tail >= len(lines):
        return None
    if any(op != " " for op, _ in lines[:head]) or (tail and any(op != " " for op, _ in lines[len(lines) - tail:])):
        return None
    trimmed = lines[head:len(lines) - tail]
    return trimmed if any(op != " " for op, _ in trimmed) and any(op in " -" for op, _ in trimmed) else None


def _near_match(content: list[str], lines: list[tuple[str, str]], hint: int | None,
                taken: list[tuple[int, int]]) -> int | None:
    """
    Window whose CONTEXT lines are all very similar to the hunk's (a context line remembered slightly wrong); the
    removed lines must be in the file (indentation aside): a patch never removes a line it did not quote.
    """
    old = [(op, text.strip()) for op, text in lines if op in " -"]
    if not old or not any(op == " " for op, _ in old) or len(content) > NEAR_MATCH_MAX_LINES or len(old) > len(content):
        return None
    stripped = [line.strip() for line in content]
    scored: list[tuple[float, int]] = []
    matcher = difflib.SequenceMatcher(autojunk=False)
    for start in range(0, len(content) - len(old) + 1):
        op, first = old[0]
        if op == "-" and stripped[start] != first:
            continue
        matcher.set_seqs(stripped[start], first)
        if op == " " and (matcher.real_quick_ratio() < NEAR_MATCH_LINE_RATIO or matcher.ratio() < NEAR_MATCH_LINE_RATIO):
            continue
        ratios = []
        for k, (op, line) in enumerate(old):
            if stripped[start + k] == line:
                ratio = 1.0
            elif op == "-":
                break
            else:
                matcher.set_seqs(stripped[start + k], line)
                ratio = matcher.ratio()
            if ratio < NEAR_MATCH_LINE_RATIO:
                break
            ratios.append(ratio)
        if len(ratios) == len(old) and _free(start, len(old), taken):
            scored.append((sum(ratios) / len(ratios), start))
    if not scored:
        return None
    scored.sort(key=lambda item: (-item[0], abs(item[1] - hint) if hint is not None else item[1]))
    best_ratio, best = scored[0]
    if best_ratio < NEAR_MATCH_RATIO:
        return None
    if len(scored) > 1 and best_ratio - scored[1][0] < NEAR_MATCH_MARGIN and abs(scored[1][1] - best) >= len(old):
        return None                                           # two windows equally plausible: refuse to guess
    return best


def locate(content: list[str], hunk: Hunk, taken: list[tuple[int, int]], cursor: int) -> Placement | None:
    hint = max(0, hunk.old_start - 1) if hunk.old_start else None
    for fuzz in range(0, MAX_FUZZ + 1):
        variants = [(head, fuzz - head) for head in range(fuzz, -1, -1)] if fuzz else [(0, 0)]
        for head, tail in variants:
            lines = hunk.lines if (head, tail) == (0, 0) else _fuzzed(hunk.lines, head, tail)
            if lines is None:
                continue
            old = [text for op, text in lines if op in " -"]
            for how, equal in MATCHERS:
                found = _positions(content, old, equal, taken)
                if found:
                    shift = head if hint is not None else 0
                    start = _pick(found, None if hint is None else hint + shift, cursor)
                    label = how if not fuzz else f"{how}, {fuzz} context line(s) ignored"
                    return Placement(start, lines, label)
    start = _near_match(content, hunk.lines, hint, taken)
    if start is not None:
        return Placement(start, hunk.lines, "near match (context lines differ slightly)")
    return None


def locate_exact(content: list[str], hunk: Hunk, taken: list[tuple[int, int]], where: str,
                 name: str = "") -> Placement:
    """
    The one exact placement of the hunk (exact mode): its lines once in the file, or several times with the @@ line
    nearer to one of them; else the one block it differs from by its indentation alone. Raises PatchError with the occurrences or the closest region (edit_match.not_found).
    """
    found = _positions(content, hunk.old_lines, _equal_exact, taken)
    hint = max(0, hunk.old_start - 1) if hunk.old_start else None
    if len(found) > 1 and hint is not None:
        distances = sorted(abs(start - hint) for start in found)
        if distances[0] != distances[1]:
            found = [min(found, key=lambda start: abs(start - hint))]
    if len(found) == 1:
        return Placement(found[0], hunk.lines)
    if not found and (adapted := edit_indent.hunk(content, hunk.lines, name)) is not None:
        start, lines, how = adapted                        # only its indentation is off, in one regular way
        if _free(start, len(hunk.old_lines), taken):
            return Placement(start, lines, how)
    if found:
        lines = ", ".join(str(start + 1) for start in found[:edit_match.MAX_OCCURRENCES])
        stated = (f"the header's line {hunk.old_start} is as near to two of them" if hint is not None
                  else "the hunk has no @@ line number")
        more = ", ..." if len(found) > edit_match.MAX_OCCURRENCES else ""
        raise PatchError(f"{where} matches the file exactly {len(found)} times (at lines {lines}{more}) and {stated}: "
                         "add context lines or give the right @@ -N line")
    stated = f" (searched the whole file; the header said line {hunk.old_start})" if hunk.old_start else ""
    head = (f"{where} does not match the file{stated}: its context (' ') and removed ('-') lines must be copied as in "
            "the file, every space included.")
    text = "\n".join(content)
    raise PatchError(edit_match.not_found(text, "\n".join(hunk.old_lines), head=head, subject="the hunk",
                                          omitted_hint="read_file them")
                     + "\nRead the file again and repeat the patch with the exact current lines.")


def _render(content: list[str], placement: Placement) -> list[str]:
    """
    New lines of the window: context from the file, removed lines dropped, added lines re-indented when the hunk's
    indentation was off (each added line follows the nearest unchanged/removed line above it, else the one below).
    """
    window = content[placement.start:placement.start + sum(1 for op, _ in placement.lines if op in " -")]
    pairs: list[tuple[str, str] | None] = []           # per hunk line: (file indent, hunk indent) of its anchor
    anchor: tuple[str, str] | None = None
    position = 0
    for op, text in placement.lines:
        if op in " -":
            file_line = window[position]
            position += 1
            if file_line.strip() and text.strip():
                anchor = (_indent(file_line), _indent(text))
        pairs.append(anchor)
    following: tuple[str, str] | None = None
    for number in range(len(placement.lines) - 1, -1, -1):  # added lines before any anchor: the next one below
        if pairs[number] is None:
            pairs[number] = following
        elif placement.lines[number][0] in " -":
            following = pairs[number]
    out: list[str] = []
    position = 0
    for (op, text), pair in zip(placement.lines, pairs):
        if op == " ":
            out.append(window[position])
            position += 1
        elif op == "-":
            position += 1
        else:
            if pair and pair[0] != pair[1] and text.strip() and text.startswith(pair[1]):
                text = pair[0] + text[len(pair[1]):]         # the hunk's indentation was off: the file's one wins
            out.append(text)
    return out


def _hunk_preview(hunk: Hunk, limit: int = 6) -> str:
    shown = [f"{op}{text}" for op, text in hunk.lines if op in " -"][:limit]
    return "\n".join(f"    {line}" for line in shown)


def apply_hunks(content: str, hunks: list[Hunk], name: str = "the file",
                tolerant: bool = False) -> tuple[str, list[str]]:
    """
    (new text, notes on offset or tolerant placements) of `content` ("\n" text) with the hunks applied: exact
    placement unless `tolerant` (agent.edit_matching). Raises PatchError with the nearest lines (tolerant) or the
    closest region (exact) of the file when a hunk cannot be located.
    """
    ends_with_newline = content.endswith("\n") or not content
    lines = content.split("\n") if content else []
    if content.endswith("\n"):
        lines.pop()
    placements: list[tuple[Placement, int]] = []
    taken: list[tuple[int, int]] = []
    notes: list[str] = []
    cursor = 0
    for number, hunk in enumerate(hunks, 1):
        if not hunk.changes:
            continue                                         # a context-only hunk changes nothing
        old = hunk.old_lines
        if not old:                                          # pure insertion: at the header's line
            if hunk.old_start is None and lines:
                raise PatchError(f"hunk {number} of {len(hunks)} for {name} only adds lines and has no line number "
                                 "(@@ -N,0 +M,K @@) nor context lines: add 2-3 unchanged lines around it")
            at = min(len(lines), max(0, hunk.old_start or 0))
            placement = Placement(at, hunk.lines)
        else:
            placement = (locate(lines, hunk, taken, cursor) if tolerant
                         else locate_exact(lines, hunk, taken, f"hunk {number} of {len(hunks)} for {name}", name))
            if placement is None:                            # tolerant only: locate_exact raises its own error
                hint = f" (searched the whole file; the header said line {hunk.old_start})" if hunk.old_start else ""
                nearest = closest_lines(content, "\n".join(old))
                raise PatchError(
                    f"hunk {number} of {len(hunks)} for {name} does not match the file{hint}. Its lines to find "
                    f"(context ' ' and removed '-') must be in the file:\n{_hunk_preview(hunk)}"
                    + (f"\nNearest lines in the file:\n{nearest}" if nearest else "")
                    + "\nRead the file again and repeat the patch with the exact current lines.")
            size = sum(1 for op, _ in placement.lines if op in " -")
            if placement.how != "exact" or (hunk.old_start and abs(placement.start + 1 - hunk.old_start) > 0):
                offset = f", offset {placement.start + 1 - hunk.old_start:+d} lines" if hunk.old_start else ""
                notes.append(f"hunk {number} applied at line {placement.start + 1} ({placement.how}{offset})")
            taken.append((placement.start, placement.start + size))
            cursor = placement.start + size
        placements.append((placement, number))
    sizes = {number: sum(1 for op, _ in placement.lines if op in " -") for placement, number in placements}
    for placement, number in placements:
        if not sizes[number] and any(a < placement.start < b for a, b in taken):
            raise PatchError(f"hunk {number} of {len(hunks)} for {name} inserts lines inside the lines another hunk "
                             "changes: merge the two hunks into one")
    result = list(lines)
    # From the bottom up; at the same line a changed window is applied before the insertions in front of it, and
    # insertions at the same line keep the order of the patch
    for placement, number in sorted(placements, key=lambda item: (item[0].start, sizes[item[1]] > 0, item[1]), reverse=True):
        size = sizes[number]
        result[placement.start:placement.start + size] = _render(lines, placement)
    text = "\n".join(result)
    said = next((hunk.newline_at_end for hunk in reversed(hunks) if hunk.newline_at_end is not None), None)
    if result and (ends_with_newline if said is None else said):
        text += "\n"
    return text, notes
