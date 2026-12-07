"""
"What is missing and how to resume" (launch report point 6): the section of a coding turn that ended without
finishing (step or time limit, a stop, a refused permission, failing tests left, an error).

Pure reading of what the turn recorded (run status, task state, timeline events, the delivery report's tests), never
a model call, never from what the model says:
  reason        why the turn is not finished: its run status (engine/agents/runs/task_store STATUSES), or, for a run
                that ended normally, "tests_failing" / "requirements_unmet" / "permission_denied"
  requirements  the requirements not met or not checked (engine/agents/modes/requirements.py)
  todos         the todo items left (pending / in progress, engine/agents/review/todos.py)
  failing       the last test run when it failed, else the last failing command not run again with success
  denied        the tool calls the permission system refused in this turn
  pending       side-effecting calls whose outcome is unknown (the engine stopped while they ran)
  next_step     the exact message to send in the same chat to go on (English, like the interface's CONTINUE_PROMPT;
                a plain "Continue from where you stopped." is what the crash-safe resume recognises,
                engine/agents/runs/turn_journal.py is_continue_message)

Shape (None when the turn completed):
{ "status", "reason", "detail", "latest": bool,
  "requirements": [{"id", "text", "status"}], "todos": [{"id", "text", "status"}],
  "failing": {"kind": "test" | "command", "command", "failing": [...], "output"} | None,
  "denied": [{"tool", "arguments"}], "pending": [{"tool", "arguments", "started_at"}],
  "next_step": {"action": "continue" | "resume" | "allow_and_continue", "message"} }
Labels are translated by the interface (interface/js/components/resume_section.js).
"""

from __future__ import annotations

import logging
from typing import Any

from engine.agents.runs import task_store as runs

logger = logging.getLogger(__name__)

CONTINUE_MESSAGE = "Continue from where you stopped."          # = interface/js/chat_controller.js CONTINUE_PROMPT
INTERRUPTED = {runs.CRASH, runs.INTERRUPTED, runs.IMPORTED}     # the crash-safe resume restores their state
UNFINISHED = {runs.STEP_LIMIT, runs.USER_STOP, runs.STUCK, runs.STRATEGY_STOP, runs.ERROR} | INTERRUPTED
NEW_APPROACH = {runs.STUCK, runs.STRATEGY_STOP}
OPEN_TODOS = {"pending", "in_progress"}
MAX_ITEMS = 8
MAX_MESSAGE = 700


def _text(value: Any, limit: int = 300) -> str:
    return str(value or "").strip()[:limit]


def _requirements(state: dict) -> list[dict]:
    items = (state.get("requirements") or {}).get("items") if isinstance(state.get("requirements"), dict) else None
    return [{"id": _text(item.get("id"), 20), "text": _text(item.get("text")), "status": _text(item.get("status"), 20)}
            for item in items or [] if isinstance(item, dict) and item.get("text") and item.get("status") != "met"]


def _todos(state: dict) -> list[dict]:
    return [{"id": _text(item.get("id"), 20), "text": _text(item.get("text")), "status": _text(item.get("status"), 20)}
            for item in state.get("todos") or [] if isinstance(item, dict) and item.get("status") in OPEN_TODOS
            and item.get("text")][:MAX_ITEMS]


def _failing(timeline: list[dict], tests: dict | None) -> dict | None:
    """The last test run when it failed; else the last failing command that no later identical call fixed."""
    from engine.agents.strategy.attempts import COMMAND_TOOLS

    test_events = [e for e in timeline if e.get("kind") == "test"]
    last_test = test_events[-1] if test_events else None
    report_failed = (tests or {}).get("status") == "failed"
    if (last_test is not None and last_test.get("ok") is False) or report_failed:
        run = ((tests or {}).get("runs") or [{}])[-1] if report_failed else {}
        source = last_test if last_test is not None and last_test.get("ok") is False else {}
        return {"kind": "test", "command": _text(source.get("command") or run.get("source"), 300),
                "failing": [_text(name, 200) for name in (source.get("failing") or run.get("failing") or [])][:MAX_ITEMS],
                "output": _text(source.get("summary"), 300)}
    fixed: set[tuple[str, str]] = set()
    for event in reversed([e for e in timeline if e.get("kind") == "tool" and e.get("name") in COMMAND_TOOLS]):
        key = (event.get("name") or "", str(event.get("arguments") or ""))
        if event.get("ok"):
            fixed.add(key)
        elif not event.get("denied") and key not in fixed:
            return {"kind": "command", "command": _text(f"{key[0]} {key[1]}", 400), "failing": [],
                    "output": _text(event.get("output_head"), 300)}
    return None


def _denied(timeline: list[dict]) -> list[dict]:
    rows, seen = [], set()
    for event in timeline:
        if event.get("kind") == "tool" and event.get("denied"):
            row = {"tool": _text(event.get("name"), 80), "arguments": _text(event.get("arguments"), 300)}
            if (row["tool"], row["arguments"]) not in seen:
                seen.add((row["tool"], row["arguments"]))
                rows.append(row)
    return rows[:MAX_ITEMS]


def _detail(run: dict, timeline: list[dict]) -> str:
    """The stop detail of the run, else what the timeline says about the stop (limit notice, last error)."""
    status = run.get("status")
    if _text(run.get("stop_detail")):
        return _text(run.get("stop_detail"), 400)
    for event in reversed(timeline):
        if event.get("kind") == "decision" and event.get("type") == status and event.get("text"):
            return _text(event["text"], 400)
        if status == runs.ERROR and event.get("kind") == "error" and event.get("text"):
            return _text(event["text"], 400)
    return ""


def _next_step(status: str, requirements: list[dict], todos: list[dict], failing: dict | None,
               denied: list[dict]) -> dict:
    if status in INTERRUPTED:                         # the plain words: the resume restores the saved task state
        return {"action": "resume", "message": CONTINUE_MESSAGE}
    parts = ["Continue from where you stopped with a different approach." if status in NEW_APPROACH
             else CONTINUE_MESSAGE]
    if denied:
        tools = ", ".join(dict.fromkeys(row["tool"] for row in denied))
        parts.append(f"I will allow what I refused before ({tools}): ask again.")
    if failing and failing["kind"] == "test":
        names = ", ".join(failing["failing"][:4])
        parts.append(f"First make the failing tests pass{': ' + names if names else ''}.")
    elif failing:
        parts.append(f"The last command failed: {failing['command'][:200]}.")
    unmet = [row for row in requirements if row["status"] == "unmet"] or requirements
    if unmet:
        parts.append("Requirements still open: " + "; ".join(f"{row['id']}. {row['text'][:120]}" for row in unmet[:4]) + ".")
    elif todos:
        parts.append("Todo items left: " + "; ".join(row["text"][:120] for row in todos[:4]) + ".")
    return {"action": "allow_and_continue" if denied else "continue", "message": " ".join(parts)[:MAX_MESSAGE]}


def build(run: dict, state: dict | None, timeline: list[dict] | None, tests: dict | None = None,
          changed: bool | None = None, latest: bool = True) -> dict | None:
    """
    The section for a run (None when it completed, or is still running). run: {"status", "stop_detail"}; tests: the
    delivery report's tests section (evidence) when there is one; changed: files changed in the turn (None = read
    from the state). Never raises: a malformed (imported) state gives None.
    """
    try:
        state, timeline = state or {}, list(timeline or [])
        status = _text(run.get("status"), 40) or runs.FINISHED
        requirements, todos = _requirements(state), _todos(state)
        failing, denied = _failing(timeline, tests), _denied(timeline)
        pending = [{"tool": _text(item.get("tool"), 80), "arguments": _text(item.get("arguments"), 300),
                    "started_at": _text(item.get("started_at"), 40)}
                   for item in state.get("pending_side_effects") or [] if isinstance(item, dict)][:MAX_ITEMS]
        if changed is None:
            changed = bool(state.get("files_changed"))
        if status in UNFINISHED:
            reason = status
        elif status != runs.FINISHED:
            return None                               # running, a question to the user, unknown
        elif failing and failing["kind"] == "test" and changed and (tests is None or tests.get("status") == "failed"):
            reason = "tests_failing"
        elif any(row["status"] == "unmet" for row in requirements):
            reason = "requirements_unmet"
        elif denied:
            reason = "permission_denied"
        else:
            return None                               # completed
        if status == runs.FINISHED and failing and failing["kind"] == "command":
            failing = None                            # a finished turn moved past it: not "missing"
        return {"status": status, "reason": reason, "detail": _detail(run, timeline), "latest": bool(latest),
                "requirements": requirements[:MAX_ITEMS], "todos": todos, "failing": failing, "denied": denied,
                "pending": pending, "next_step": _next_step(status, requirements, todos, failing, denied)}
    except Exception as exc:
        logger.warning("Resume section not built: %s", exc)
        return None


def for_turn(loop, recorder, tests: dict | None = None) -> dict | None:
    """At the end of a turn (delivery report): the recorder's state and events written now, then read back."""
    store = getattr(recorder, "store", None)
    if store is None:
        return None
    try:
        recorder.checkpoint(loop)
        state, events = store.state(recorder.run_id), store.events(recorder.run_id)
    except Exception as exc:
        logger.debug("Run record not read for the resume section: %s", exc)
        return None
    status = getattr(loop, "stop_reason", "") or runs.FINISHED
    return build({"status": status, "stop_detail": ""}, state, events, tests,
                 changed=bool(getattr(loop, "modified_files", None)))
