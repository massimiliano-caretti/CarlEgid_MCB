"""
Notes of the last step of a coding turn that edited something. Each is asked at most once a turn, and each costs one
more model step when it fires, so a turn they do not concern is unchanged.

  same pattern   (agent.same_pattern_sweep) an expression the diff removed, still elsewhere in the project
                 (engine/coding/analysis/ripple/same_pattern.py)
  cut write      (agent.cut_write_resume, off) a file whose write_file was cut is still not written (cut_write.py)
  own diff       (agent.finish_diff_note, off) the turn's diff, at most DIFF_CHARS: careful engineers read it, and
                 git_diff was used once in 14 tasks
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)

DIFF_CHARS = 1050                  # about 300 tokens
DIFF_NOTE = ("[Your diff, read it once before finishing] Anything unintended, left over or missing? Fix it; if not, "
             "write the final answer.\n{diff}")


def turn_diff(changes: list) -> str:
    """The changes as one unified diff, cut at DIFF_CHARS on a line."""
    from engine.tools.files.edit import unified_diff

    text = "\n".join(unified_diff(c.before or "", c.after or "", c.path) for c in changes if c.before != c.after)
    if len(text) <= DIFF_CHARS:
        return text
    return text[:DIFF_CHARS].rsplit("\n", 1)[0] + "\n... (diff cut)"


def _changes(loop: Any) -> tuple[Any, list]:
    from engine.coding.analysis.ripple.turn import changes_of_turn
    return changes_of_turn(loop._ctx)


async def _same_pattern(loop: Any, agent: Any) -> bool:
    if loop.__dict__.get("_sweep_done") or not getattr(agent, "same_pattern_sweep", False):
        return False
    loop._sweep_done = True
    from engine.coding.analysis.ripple.same_pattern import sweep
    from engine.coding.analysis.ripple.turn import ripple_enabled

    def run() -> str:
        root, changes = _changes(loop)
        return sweep(root, changes) if root is not None and changes else ""
    if not ripple_enabled(loop._services, getattr(loop._ctx, "project_root", None), loop._ctx.conversation_id):
        return False
    note = await asyncio.to_thread(run)
    if note:
        loop._trace.event("same_pattern", note.splitlines()[0], problem=False)
        loop.add_note(note)
    return bool(note)


async def _own_diff(loop: Any, agent: Any) -> bool:
    if loop.__dict__.get("_diff_done") or not getattr(agent, "finish_diff_note", False):
        return False
    loop._diff_done = True
    _, changes = await asyncio.to_thread(_changes, loop)
    diff = turn_diff(changes)
    if diff:
        loop.add_note(DIFF_NOTE.format(diff=diff))
    return bool(diff)


async def turn_end(loop: Any) -> bool:
    """True when a note was given and the model goes on. Never raises."""
    try:
        from engine.agents.loop import cut_write
        if cut_write.remind(loop):                       # agent.cut_write_resume: a file is still not written
            return True
        if not getattr(loop, "_edits_done", 0) or not getattr(loop._config, "coding", False) \
                or getattr(loop._ctx, "delegation_depth", 0):
            return False
        agent = getattr(getattr(loop._services, "settings", None), "agent", None)
        return await _same_pattern(loop, agent) or await _own_diff(loop, agent)
    except Exception as exc:                             # a help: the turn always finishes
        logger.warning("Finish note skipped: %s", exc)
        return False
