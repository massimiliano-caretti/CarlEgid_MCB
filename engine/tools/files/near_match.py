"""
Near-match apply of edit_file / multi_edit (agent.edit_near_match): an old_text the model remembered slightly wrong.

Every measured failure of edit_file is "text to replace not found" (a word changed, a comment dropped, a value
misremembered) and each one costs a model step, often a re-read. When the exact and the indentation-tolerant searches
of engine/tools/files/edit.py both fail, the rule apply_patch already uses to place its hunks (engine/tools/files/patch/)
is applied to old_text as one block:

  - a block of the file with as many lines as old_text, every line at least NEAR_MATCH_LINE_RATIO similar to its line
    of old_text (indentation aside) and the average at least NEAR_MATCH_RATIO;
  - unique: the best block is ahead of the runner-up by NEAR_MATCH_MARGIN, otherwise nothing is applied (two plausible
    places: the window offer, the apply model and the error take over exactly as before);
  - the candidate blocks come from the lines of the file most similar to the first lines of old_text (candidate_starts,
    shared with the line-range window of edit.py), so the search stays linear in the file.

The new text takes the real indentation of the block (edit._reindent) and goes through the normal write path (syntax
guard, restore point, diagnostics, numbered excerpt). The result tells the model what went: "matched approximately
lines a-b (N characters differed)" with the replaced original lines above the diff; the agent loop records the distinct
outcome edit_file_near in the edit statistics (engine/coding/assist/edit_format.py). Tool results only: the prompts of a
turn are unchanged. Setting: off | auto (models of size class small / medium, engine/coding/assist/model_profile.py) | on.
"""

from __future__ import annotations

import difflib
import logging
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

NEAR_MATCH_RATIO = 0.88          # average similarity of the lines of the block at least this (as patch.py)
NEAR_MATCH_LINE_RATIO = 0.6      # ... and every line at least this
NEAR_MATCH_MARGIN = 0.04         # ... and the best block ahead of the runner-up by this much (else: refuse to guess)
ANCHOR_LINES = 3                 # lines of old_text whose most similar lines of the file give the candidate blocks
CANDIDATES_PER_ANCHOR = 8
ANCHOR_MIN_RATIO = 0.4
SHOWN_LINES = 30                 # replaced original lines shown at most (head and tail beyond that)


@dataclass
class NearMatch:
    first: int                   # 1-based lines of the replaced block (of the content the match was made on)
    last: int
    differed: int                # characters of old_text that differed from the block, indentation aside
    original: str                # the replaced original lines, as they were in the file
    after: str                   # the content after the replacement
    edit: int = 0                # multi_edit: the number of the edit (0 = a single edit)


def candidate_starts(lines: list[str], wanted: list[str], size: int) -> set[int]:
    """
    Start indexes (0-based) of the blocks of `lines` (the stripped lines of the file) worth comparing whole with
    `wanted` (the stripped lines searched for): for each of the first ANCHOR_LINES non-empty lines of wanted, the
    CANDIDATES_PER_ANCHOR most similar lines of the file, shifted back by the anchor's offset and kept inside the file.
    """
    anchors = [(offset, line) for offset, line in enumerate(wanted) if line][:ANCHOR_LINES]
    starts: set[int] = set()
    for offset, anchor in anchors:
        scored = sorted(((difflib.SequenceMatcher(None, anchor, line).ratio(), number)
                         for number, line in enumerate(lines)), reverse=True)[:CANDIDATES_PER_ANCHOR]
        starts.update(min(max(0, number - offset), len(lines) - size) for score, number in scored if score > ANCHOR_MIN_RATIO)
    return starts


def _differing(a: str, b: str) -> int:
    matches = sum(block.size for block in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
    return len(a) + len(b) - 2 * matches


def find(content: str, old_text: str, new_text: str, replace_all: bool = False, edit: int = 0) -> NearMatch | None:
    """
    The replacement applied to the one block of `content` that old_text almost matches (module docstring), or None:
    anchored ([upto]) and replace_all edits, an old_text longer than the file, no block under the thresholds, or two
    blocks too close to each other to choose.
    """
    from engine.tools.files.edit import UPTO_MARKER, _reindent

    if replace_all or UPTO_MARKER in old_text or not old_text.strip():
        return None
    if "\r\n" not in content:                              # files are edited with "\n" endings (edit.apply_replacement)
        old_text, new_text = old_text.replace("\r\n", "\n"), new_text.replace("\r\n", "\n")
    lines = content.splitlines(keepends=True)
    stripped = [line.strip() for line in lines]
    wanted = [line.strip() for line in old_text.strip("\n").splitlines()]
    size = len(wanted)
    if not size or size > len(lines):
        return None
    matcher = difflib.SequenceMatcher(autojunk=False)
    scored: list[tuple[float, int]] = []
    for start in sorted(candidate_starts(stripped, wanted, size)):
        ratios: list[float] = []
        for offset, line in enumerate(wanted):
            if stripped[start + offset] == line:
                ratio = 1.0
            else:
                matcher.set_seqs(stripped[start + offset], line)
                ratio = matcher.ratio()
            if ratio < NEAR_MATCH_LINE_RATIO:
                break
            ratios.append(ratio)
        if len(ratios) == size:
            scored.append((sum(ratios) / size, start))
    if not scored:
        return None
    scored.sort(key=lambda item: (-item[0], item[1]))
    best_ratio, best = scored[0]
    if best_ratio < NEAR_MATCH_RATIO:
        return None
    if len(scored) > 1 and best_ratio - scored[1][0] < NEAR_MATCH_MARGIN and abs(scored[1][1] - best) >= size:
        return None                                        # two blocks equally plausible: refuse to guess
    begin = sum(len(line) for line in lines[:best])
    block = "".join(lines[best:best + size])
    new = new_text if new_text.endswith("\n") or not block.endswith("\n") else new_text + "\n"
    after = content[:begin] + _reindent(new, block, old_text) + content[begin + len(block):]
    if after == content:
        return None
    differed = sum(_differing(stripped[best + offset], line) for offset, line in enumerate(wanted))
    return NearMatch(best + 1, best + size, differed, block, after, edit)


def _numbered(match: NearMatch) -> str:
    lines = match.original.splitlines()
    numbers = list(range(match.first, match.first + len(lines)))
    if len(lines) > SHOWN_LINES:
        half = SHOWN_LINES // 2
        omitted = len(lines) - 2 * half
        lines = lines[:half] + [None] + lines[-half:]
        numbers = numbers[:half] + [0] + numbers[-half:]
    else:
        omitted = 0
    return "\n".join(f"  ... {omitted} lines omitted ..." if n == 0 else f"{n:>5}  {line}" for n, line in zip(numbers, lines))


def note(matches: list[NearMatch], total: int = 1) -> str:
    """The first lines of the tool result: what was matched approximately and the original lines that went."""
    parts = []
    for match in matches:
        where = f"edit {match.edit} of {total}: " if match.edit else ""
        numbering = " (line numbers at the time of this edit)" if total > 1 else ""
        parts.append(f"Note: {where}old_text did not match exactly; matched approximately lines {match.first}-{match.last}"
                     f"{numbering} ({match.differed} characters differed). Replaced original lines:\n{_numbered(match)}")
    return "\n".join(parts) + "\n"


async def wanted(context: Any) -> bool:
    """agent.edit_near_match for this turn: on, off, or auto = the turn's model is of size class small or medium."""
    from engine.agents.strategy.strategy_overrides import agent_of
    from engine.coding.assist.model_profile import AUTO, MEDIUM, ON, SMALL, mode_setting, profile_of

    agent = agent_of(getattr(context.services, "settings", None))
    mode = mode_setting(agent, "edit_near_match")
    if mode != AUTO:
        return mode == ON
    name = str(getattr(context, "model_name", "") or "")
    if not name:
        return False
    info = None
    try:
        services: ModelAccess = context.services
        info = await services.models.get(name)
    except Exception as exc:                               # a help: the normal error path stays
        logger.debug("Near match: model %s not looked up (%s)", name, exc)
    profile = profile_of(info if info is not None else SimpleNamespace(name=name), agent)
    return profile.size_class in (SMALL, MEDIUM)


async def report(path: Path, before: str, after: str, matches: list[NearMatch], context: Any, action: str,
                 total: int = 1):
    """
    The near-matched edit written through the normal path (syntax guard, restore point, diagnostics, excerpt), its
    note first; None when that path refused it (the caller goes on as if nothing had matched: a refused result is a
    sign of a wrong placement).
    """
    from engine.tools.files.edit import write_and_report

    result = await write_and_report(path, before, after, context, action)
    if not result.ok:
        logger.info("Near-matched edit of %s not written: %s", Path(path).name, result.output[:200])
        return None
    result.output = note(matches, total) + result.output
    result.near_matched = True                             # the edit statistics record edit_file_near (loop/tools.py)
    return result


class Rescue:
    """The near matches of one edit_file / multi_edit call (agent.edit_near_match read once, at the first miss)."""

    def __init__(self, context: Any):
        self.context = context
        self.enabled: bool | None = None
        self.matches: list[NearMatch] = []

    async def apply(self, content: str, replacement: Any, edit: int = 0) -> str | None:
        """
        The content with the edit (edit.Replacement: old_text, new_text, replace_all) applied to the one block its
        old_text almost matches; None: off, or no unique block.
        """
        if self.enabled is None:
            self.enabled = await wanted(self.context)
        match = find(content, replacement.old_text, replacement.new_text, replacement.replace_all, edit) \
            if self.enabled else None
        if match is None:
            return None
        self.matches.append(match)
        return match.after

    async def write(self, path: Path, before: str, after: str, action: str, total: int = 1):
        """
        report() of the matches (no match: the normal write). edit_file: None when refused (the caller goes on as if
        nothing had matched); multi_edit: a failure naming the edit (the other edits cannot be written without it).
        """
        if not self.matches:
            from engine.tools.files.edit import write_and_report

            return await write_and_report(path, before, after, self.context, action)
        result = await report(path, before, after, self.matches, self.context, action, total)
        last = self.matches[-1]
        if result is not None or not last.edit:
            return result
        from engine.tools.framework.base import ToolResult

        return ToolResult.failure(f"edit {last.edit} of {total}: text to replace not found in the file (it matched only "
                                  f"approximately at lines {last.first}-{last.last} and that result was refused): read "
                                  "the file again and copy old_text exactly (no change applied)")
