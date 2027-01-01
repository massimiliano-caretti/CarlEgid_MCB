"""
The end of a candidate-fixes run (candidate_fixes.py, agent.candidate_fixes): the chosen candidate applied through the
loop's own tool path, the note the model reads next, and the record (trace event and task part "candidate_fixes").
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from engine.coding.strategies.candidate_fixes_plan import Candidate, best_partial, edit_arguments

logger = logging.getLogger(__name__)

NOTE_DIFF_CHARS = 2500

APPLIED_NOTE = (
    "[Candidate fixes] {count} candidate fixes were checked in isolated copies:\n{lines}\n"
    "Candidate {number} passes {target} and keeps the related tests, with the smallest diff: CarlEgid applied it with "
    "the edit above. Run {target} once in the project to confirm, then report the cause and the fix.")
NOT_APPLIED_NOTE = (
    "[Candidate fixes] Candidate {number} ({hypothesis}) passed {target} in an isolated copy, but it was not applied "
    "({why}). Its diff:\n```diff\n{diff}\n```\nApply this change if it is still right, then run {target}.")
NONE_NOTE = (
    "[Candidate fixes] {count} candidate fixes were checked in isolated copies and none passed; the project was not "
    "changed:\n{lines}\n{closest}Use this as evidence: fix the root cause yourself, then run {target}.")
CLOSEST = "The closest (candidate {number}, NOT applied):\n```diff\n{diff}\n```\n"


def _current(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


async def apply_chosen(loop, chosen: Candidate, contents: dict[str, str]) -> tuple[bool, str]:
    """
    The chosen candidate through the loop's own tool path: one edit_file call per file, as an assistant step of the
    turn (permissions, rules, protected paths, restore point, debugging and verification bookkeeping). (applied, why).
    """
    from engine.core import stream_events
    from engine.core.ids import new_id

    root = Path(loop._ctx.project_root)
    if "edit_file" not in getattr(loop, "_tools", {}) and "edit_file" not in getattr(loop, "_hidden_tools", {}):
        return False, "edit_file is not a tool of this turn"
    stale = [path for path in chosen.files if _current(root / path) != contents.get(path)]
    if stale:                                             # changed meanwhile: never overwritten
        return False, f"{', '.join(stale[:3])} changed after the candidates were made"
    session = getattr(loop, "debug", None)
    if session is not None and not session.protocol.hypotheses and chosen.hypothesis:
        session.protocol.record_hypotheses([chosen.hypothesis])   # the cause the fix stands on (no "edit first" note)
    calls = [{"id": new_id(), "name": "edit_file", "arguments": arguments}
             for arguments in edit_arguments(root, contents, chosen.files)]
    model = loop._config.model.name
    message_id = new_id()
    streaming = bool(getattr(loop._config, "stream_to_user", False))
    if streaming:
        await loop._ctx.emit(stream_events.message_start(message_id, model))
    saved = loop._transcript.add_assistant("", "", calls, model, message_id)
    if streaming:
        await loop._ctx.emit(stream_events.message_end(saved))
    await loop._execute_tool_calls(calls)
    loop._persist_step()
    missing = [path for path, text in chosen.files.items() if _current(root / path) != text]
    return (False, f"the edit of {', '.join(missing[:3])} did not go through") if missing else (True, "")


def _diff(candidate: Candidate) -> str:
    text = candidate.diff
    return text if len(text) <= NOTE_DIFF_CHARS else text[:NOTE_DIFF_CHARS] + "\n... (diff truncated)"


def notes(loop, outcome, trigger) -> None:
    lines = "\n".join(f"- {c.summary()}" for c in outcome.candidates)
    chosen = outcome.chosen
    if chosen is not None and outcome.applied:
        loop.add_note(APPLIED_NOTE.format(count=len(outcome.candidates), lines=lines, number=chosen.number,
                                          target=trigger.label))
    elif chosen is not None:
        loop.add_note(NOT_APPLIED_NOTE.format(number=chosen.number, hypothesis=chosen.hypothesis or "no hypothesis",
                                              target=trigger.label, why=outcome.reason, diff=_diff(chosen)))
    elif outcome.candidates:
        closest = best_partial(outcome.candidates)
        loop.add_note(NONE_NOTE.format(count=len(outcome.candidates), lines=lines, target=trigger.label,
                                       closest=CLOSEST.format(number=closest.number, diff=_diff(closest))
                                       if closest is not None else ""))


def trace(loop, text: str, **data: Any) -> None:
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        try:
            trace.event("candidate_fixes", text, problem=False, **data)
        except Exception as exc:
            logger.debug("Candidate fixes not traced: %s", exc)


def record(loop, outcome, trigger) -> None:
    chosen = outcome.chosen
    text = (f"candidate {chosen.number} of {len(outcome.candidates)} "
            f"{'applied' if outcome.applied else 'passed, not applied: ' + outcome.reason}" if chosen is not None
            else f"{len(outcome.candidates)} candidates, none passed" if outcome.candidates
            else f"no candidate: {outcome.reason}")
    data = {"trigger": trigger.kind, "targets": trigger.targets, "budget": outcome.budget.as_dict(),
            "candidates": [c.as_dict() for c in outcome.candidates], "chosen": chosen.number if chosen else None,
            "applied": outcome.applied, "reason": outcome.reason, "elapsed_s": round(outcome.elapsed_s, 1)}
    trace(loop, text, **data)
    recorder = getattr(loop, "task_recorder", None)
    if recorder is not None:
        try:
            recorder.set_part("candidate_fixes", data)
            recorder.decision("candidate_fixes", text, applied=outcome.applied)
        except Exception as exc:
            logger.debug("Candidate fixes not recorded: %s", exc)



__all__ = ["APPLIED_NOTE", "NONE_NOTE", "NOT_APPLIED_NOTE", "apply_chosen", "notes", "record", "trace"]
