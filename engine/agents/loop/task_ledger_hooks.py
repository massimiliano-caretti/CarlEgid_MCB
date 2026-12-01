"""
The task ledger in the agent loop (agent.task_ledger, off by default; engine/coding/turn/task_ledger.py).

Glue, one line each in the loop:
    create(loop)                      main coding loop, setting on: the chat's ledger from its working memory
    observe(loop, call, result)       every tool result: requirements and their statuses, assumptions of the Intent
                                      Contract, evidence (test / check runs), the model's own ledger edits
                                      (update_working_memory), residual work (the todo list), discarded approaches
                                      (strategy resets), the debugging board, the plan grouped by system boundary
    observe_text(loop, content)       assistant text: the debugging board (predictions, decisions)
    preserve(loop, text)              a compaction summary / restart note + the must-keep entries, verbatim
    persist(services, chat, loop)     end of the turn: the ledger written back into the working memory

What the loop observes is facts it already holds (no model call, no file read). The one read outside the loop is the
repository index for the callers of a broad plan, when its file list changed. With the setting off create() returns
None and every hook returns at once: prompts and requests are byte-identical.
"""

from __future__ import annotations

import hashlib
import logging
import re

from engine.coding.turn.task_ledger import (ASSUMPTION, DECISION, EVIDENCE, INVARIANT, REQUIREMENT, SECTION_NAME,
                                            WORK, TaskLedger, split_ledger, with_ledger)
from engine.core.service_views import MemoryKnowledge
from engine.core.settings.agent_coding import turn_setting

logger = logging.getLogger(__name__)

MUST_KEEP_HEADER = "Task ledger, version "
LEDGER_MAX_CHARS = 3500             # the capped kinds yield beyond this (never a must-keep entry)
INVARIANT_KINDS = {"scope", "protected", "keep_api", "keep_type"}
REQUIREMENT_STATUS = {"pending": "pending", "met": "met", "unmet": "unmet", "unchecked": "pending"}
TODO_STATUS = {"pending": "pending", "in_progress": "in progress", "done": "done", "cancelled": "cancelled"}
CHECK_COMMAND = re.compile(r"\b(pytest|unittest|tox|nox|npm (run )?test|yarn test|pnpm test|go test|cargo test|"
                           r"mvn test|gradle test|jest|vitest|make (test|check)|ruff|mypy|pyright|eslint|tsc)\b")
FAILED = re.compile(r"Traceback \(most recent call last\)|\bFAILED\b|AssertionError|Exit code: [1-9]|THERE ARE FAILURES|"
                    r"\b[1-9]\d* (failed|errors?)\b|^\S+:\d+:\d+: [A-Z]+\d+ ", re.M)
PLAN_TOOLS = {"update_todos", "update_working_memory"}


def enabled(settings) -> bool:
    agent = getattr(settings, "agent", None)
    return bool(getattr(agent, "task_ledger", False)) if agent is not None else False


def create(loop) -> TaskLedger | None:
    config, context = loop._config, loop._ctx
    try:
        if not turn_setting(loop, "task_ledger", False) or not config.coding or config.lean \
                or not config.stream_to_user or getattr(context, "plan_mode", False):
            return None
        memory = loop._services.working_memory.get(context.conversation_id) or ""
        _, section = split_ledger(memory)
        return TaskLedger.parse(section) if section else TaskLedger()
    except Exception as exc:                        # the ledger must never break a turn
        logger.warning("Task ledger not created: %s", exc)
        return None


# --------------------------------------------------------------------------- #
# Observation
# --------------------------------------------------------------------------- #

def _call_label(call: dict) -> str:
    arguments = call.get("arguments") or {}
    for key in ("command", "target", "path", "paths"):
        value = arguments.get(key)
        if value:
            return f"{call['name']} {' '.join(str(value).split())[:140]}"
    return call["name"]


def _is_check(call: dict) -> bool:
    name = call["name"]
    if name == "run_tests":
        return True
    if name in ("run_shell", "shell_session"):
        return bool(CHECK_COMMAND.search(str((call.get("arguments") or {}).get("command") or "")))
    return False


NO_TESTS = "no tests ran"


def _outcome(result) -> str:
    output = str(getattr(result, "output", "") or "")
    # A run that executed no test is no evidence, the one rule of engine/coding/verification/run_counts.py: never a
    # "passed" kept verbatim through compactions, nor a failure for pytest's exit code 5 (merge review 2026-10-29)
    from engine.coding.verification.run_counts import declares_no_tests, executed, run_counts

    counts = run_counts(output)
    if not executed(counts) and (counts or declares_no_tests(output)):
        return NO_TESTS
    if getattr(result, "ok", False) and not FAILED.search(output[:4000]):
        return "passed"
    line = next((line.strip() for line in output.splitlines() if FAILED.search(line) and len(line.strip()) > 5), "")
    return "FAILED" + (f": {line[:120]}" if line else "")


def ledger_text_of(arguments: dict) -> str:
    """The ledger part of an update_working_memory call ("" when the call does not touch the ledger)."""
    content = str(arguments.get("content") or "")
    section = str(arguments.get("section") or "").lstrip("#").strip()
    if section and section.lower().startswith(SECTION_NAME.lower()):
        return content
    return split_ledger(content)[1]


def sync_requirements(ledger: TaskLedger, loop) -> None:
    requirements = getattr(loop, "requirements", None)
    for item in getattr(requirements, "items", None) or []:
        kind = INVARIANT if item.kind in INVARIANT_KINDS else REQUIREMENT
        status = REQUIREMENT_STATUS.get(item.status, item.status)
        entry = ledger.by_key(f"req:{item.id}")
        if entry is None:
            ledger.add(kind, item.text, status, key=f"req:{item.id}")
        elif not entry.closed or status in ("met", "unmet"):
            ledger.set_status(entry.key, status)
    intent = getattr(loop, "intent", None)
    for text in [*(getattr(intent, "unknowns", None) or []), *(getattr(intent, "assumptions", None) or [])]:
        key = "intent:" + hashlib.sha1(str(text).encode("utf-8")).hexdigest()[:10]
        if ledger.by_key(key) is None:
            ledger.add(ASSUMPTION, str(text), key=key)


def sync_work(ledger: TaskLedger, loop) -> None:
    try:
        from engine.agents.review.todos import TODO_STORE
        from engine.agents.modes.debug_mode import TODO_PREFIX
        items = TODO_STORE.board(loop._ctx.conversation_id).items
    except Exception:
        return
    for item in items:
        if not item.id.startswith(TODO_PREFIX):
            ledger.add(WORK, item.text, TODO_STATUS.get(item.status, item.status), key=f"todo:{item.id}")


def sync_attempts(ledger: TaskLedger, loop) -> None:
    attempts = getattr(loop, "attempts", None)
    resets = int(getattr(attempts, "resets", 0) or 0)
    if attempts is None or not resets or ledger.by_key(f"reset:{resets}") is not None:
        return
    tried = "; ".join(attempts.tried_lines(3)) or "the approach of the previous attempts"
    ledger.add(DECISION, f"strategy changed (reset {resets}); discarded: {tried}", key=f"reset:{resets}")


def sync_debug(ledger: TaskLedger, loop) -> None:
    board = getattr(loop, "debug_board", None)
    if board is None:
        return
    for kind, key, status, text in board.ledger_lines():
        ledger.add(kind, text, status, key=key)


def sync_boundaries(ledger: TaskLedger, loop, plan_text: str = "") -> None:
    """The plan's files grouped by system boundary, recomputed only when the planned file list changed."""
    from engine.coding.turn import system_boundaries as sb

    root = getattr(loop._ctx, "project_root", None)
    if plan_text:
        loop._ledger_plan_text = plan_text
    sources = [getattr(loop, "_analysis", "") or "", getattr(loop, "_ledger_plan_text", "") or ""]
    sources += [e.text for e in ledger.of(WORK)]
    planned = sb.relative_paths(sb.paths_in("\n".join(sources)) + [str(p) for p in loop.modified_files or []], root)
    signature = tuple(planned)
    if signature == getattr(loop, "_ledger_plan_signature", None):
        return
    loop._ledger_plan_signature = signature
    index = sb.project_index(root) if sb.is_broad(planned) else None
    ledger.set_boundaries(sb.group(planned, index))


def observe(loop, call: dict, result) -> None:
    ledger: TaskLedger | None = getattr(loop, "task_ledger", None)
    if ledger is None:
        return
    try:
        sync_requirements(ledger, loop)
        plan_text = ""
        if call["name"] == "update_working_memory" and getattr(result, "ok", False):
            written = ledger_text_of(call.get("arguments") or {})
            if written:
                left_out = ledger.merge_text(written)
                for entry_id in left_out:          # kept anyway: the model closes an entry, never drops it
                    logger.debug("Task ledger: %s left out of the model's rewrite, kept", entry_id)
                board = getattr(loop, "debug_board", None)
                if board is not None:
                    for entry in ledger.of("H"):
                        board.apply_ledger_status(entry.key, entry.status)
            plan_text = str((call.get("arguments") or {}).get("content") or "")
        if _is_check(call):
            ledger.add(EVIDENCE, _call_label(call), _outcome(result), key=f"run:{_call_label(call)}")
        sync_attempts(ledger, loop)
        sync_debug(ledger, loop)
        if call["name"] in PLAN_TOOLS or loop.modified_files:
            if call["name"] == "update_todos":
                sync_work(ledger, loop)
            sync_boundaries(ledger, loop, plan_text)
    except Exception as exc:
        logger.warning("Task ledger (tool call) failed: %s", exc)


def observe_text(loop, content: str) -> None:
    ledger = getattr(loop, "task_ledger", None)
    if ledger is not None and getattr(loop, "debug_board", None) is not None:
        try:
            sync_debug(ledger, loop)
        except Exception as exc:
            logger.warning("Task ledger (text) failed: %s", exc)


# --------------------------------------------------------------------------- #
# Preservation and persistence
# --------------------------------------------------------------------------- #

def preserve(loop, text: str) -> str:
    """A compaction summary or a restart note with the must-keep entries appended verbatim (never capped)."""
    ledger: TaskLedger | None = getattr(loop, "task_ledger", None)
    if ledger is None:
        return text
    try:
        sync_requirements(ledger, loop)
        block = ledger.must_keep_text()
    except Exception as exc:
        logger.warning("Task ledger not added to the summary: %s", exc)
        return text
    if not block:
        return text
    earlier = text.find(MUST_KEEP_HEADER)            # a restart note carrying the compaction's block: the newest only
    head = text[:earlier] if earlier >= 0 else text
    return f"{head.rstrip()}\n\n{block}"


def persist(services: MemoryKnowledge, conversation_id: str, loop) -> None:
    """End of the turn: the loop's ledger (with the model's edits merged) written into the chat's working memory."""
    ledger: TaskLedger | None = getattr(loop, "task_ledger", None)
    if ledger is None:
        return
    try:
        sync_requirements(ledger, loop)
        sync_work(ledger, loop)
        if ledger.is_empty():
            return
        memory = services.working_memory.get(conversation_id) or ""     # the model's edits are already merged
        services.working_memory.set(conversation_id, with_ledger(memory, ledger.render(LEDGER_MAX_CHARS)))
    except Exception as exc:
        logger.warning("Task ledger not saved in the working memory: %s", exc)
