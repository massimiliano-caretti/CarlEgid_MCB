"""The run record's statuses, limits, schema and the helpers of its entries."""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
import traceback
from pathlib import Path
from typing import Any

from engine.agents.modes.edits import PATH_EDIT_TOOLS


logger = logging.getLogger("engine.agents.runs.task_store")

STATE_FORMAT = "carlegid-task-state"
STATE_VERSION = 1

RUNNING, FINISHED, STEP_LIMIT, USER_STOP = "running", "finished", "step_limit", "user_stop"
STUCK, STRATEGY_STOP, QUESTION, ERROR = "stuck", "strategy_stop", "question", "error"
CRASH, INTERRUPTED, IMPORTED = "crash", "interrupted", "imported"
STATUSES = (RUNNING, FINISHED, STEP_LIMIT, USER_STOP, STUCK, STRATEGY_STOP, QUESTION, ERROR, CRASH, INTERRUPTED,
            IMPORTED)
RESUMABLE = (CRASH, INTERRUPTED, IMPORTED, RUNNING)

TRACE_MODES = ("off", "errors", "always")
MAX_EVENTS_PER_RUN = 3000
MAX_RUNS_PER_CHAT = 60
MAX_SIDE_EFFECTS = 40
MAX_DIFF_CHARS = 6000
MAX_OUTPUT_HEAD = 300
MAX_ARGS_CHARS = 400
MAX_SUMMARY_CHARS = 6000
MAX_FILE_READ = 2_000_000
MAX_TEST_IDS = 300               # per-test ids kept per kind in a "test" event

EDITING_TOOLS = PATH_EDIT_TOOLS                          # single-file edit tools (engine/agents/modes/edits.py)
# Tools that are not read-only but change nothing outside CarlEgid's own state: not "side effects" to protect
NO_SIDE_EFFECT_TOOLS = {"update_todos", "ask_user", "find_tools", "load_instructions", "start_debugging",
                        "update_working_memory", "remember", "save_memory", "delegate_task", "explore"}

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS task_runs (
        id                 TEXT PRIMARY KEY,
        conversation_id    TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        user_id            TEXT,
        request_message_id TEXT,
        request_seq        INTEGER,
        request_text       TEXT,
        options            TEXT,              -- JSON: model, effort, persona, verification... of the request
        status             TEXT NOT NULL,
        stop_detail        TEXT,
        model              TEXT,
        coding             INTEGER NOT NULL DEFAULT 0,
        steps              INTEGER NOT NULL DEFAULT 0,
        resumed_from       TEXT,
        trace_files        TEXT,              -- JSON list of trace file names of the turn
        started_at         TEXT NOT NULL,
        updated_at         TEXT NOT NULL,
        ended_at           TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_task_runs_conversation ON task_runs(conversation_id, request_seq)",
    """CREATE TABLE IF NOT EXISTS task_state (
        run_id      TEXT NOT NULL REFERENCES task_runs(id) ON DELETE CASCADE,
        part        TEXT NOT NULL,
        data        TEXT NOT NULL,
        updated_at  TEXT NOT NULL,
        PRIMARY KEY (run_id, part)
    )""",
    """CREATE TABLE IF NOT EXISTS task_events (
        run_id  TEXT NOT NULL REFERENCES task_runs(id) ON DELETE CASCADE,
        seq     INTEGER NOT NULL,
        kind    TEXT NOT NULL,
        at      REAL NOT NULL,
        step    INTEGER NOT NULL DEFAULT 0,
        data    TEXT NOT NULL,
        PRIMARY KEY (run_id, seq)
    )""",
    """CREATE TABLE IF NOT EXISTS task_chat_settings (
        conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
        trace_mode      TEXT
    )""",
)


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, sort_keys=True)


def short_json(value: Any, limit: int = MAX_ARGS_CHARS) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def is_side_effect(name: str, tool) -> bool:
    """A call that changes something outside CarlEgid's own state (not read-only, not bookkeeping)."""
    return bool(tool is not None and not getattr(tool, "read_only", False) and name not in NO_SIDE_EFFECT_TOOLS)


def action_signature(name: str, arguments: Any) -> str:
    """Same tool with the same arguments = the same action."""
    digest = hashlib.sha256(_dumps(arguments or {}).encode("utf-8")).hexdigest()[:20]
    return f"{name}:{digest}"


def stack_summary(exc: BaseException, frames: int = 6) -> str:
    """The last frames of a traceback, compact (shown on the Run page)."""
    lines = traceback.format_exception(type(exc), exc, exc.__traceback__)
    text = "".join(lines).strip().splitlines()
    return "\n".join(text[-(2 * frames + 1):])[:3000]


def count_changes(diff: str) -> tuple[int, int]:
    added = removed = 0
    for line in diff.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return added, removed


def unified_diff(path: str, before: str | None, after: str | None) -> str:
    diff = "\n".join(difflib.unified_diff((before or "").splitlines(), (after or "").splitlines(),
                                         f"a/{path}", f"b/{path}", lineterm="", n=2))
    return diff if len(diff) <= MAX_DIFF_CHARS else diff[:MAX_DIFF_CHARS] + "\n… (diff cut)"


def _test_results(record) -> dict:
    """Per-test ids of a run (VS Code Testing view: engine/api/routes/files/editor.py evidence feed), capped."""
    return {key: [str(item) for item in (getattr(record, key, None) or [])][:MAX_TEST_IDS]
            for key in ("passed", "failed", "errored", "skipped")}


def _edit_texts(result) -> tuple[str, str | None, str | None] | None:
    """(path, before, after) of an edit tool result (ToolResult.edit_texts), None when absent or malformed."""
    edit = getattr(result, "edit_texts", None)
    if not isinstance(edit, (tuple, list)) or len(edit) < 3 or not edit[0]:
        return None
    return str(edit[0]), (None if edit[1] is None else str(edit[1])), (None if edit[2] is None else str(edit[2]))


def _read(path: Path) -> str | None:
    try:
        if not path.is_file() or path.stat().st_size > MAX_FILE_READ:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
