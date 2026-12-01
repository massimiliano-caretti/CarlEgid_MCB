"""
Durable task state of a turn and the record of its run (what the "Run" page shows).

The turn journal (turn_journal.py) knows THAT a turn was running; this store keeps WHAT the agent knew: the
requirements checklist with its statuses, the attempts log, the debugging stage with hypotheses and
instrumentation, the task-state compaction summaries, the evidence of the verification, the todo list, the
restore point, the last tool call with its outcome, the files changed and the actions with side effects already
done. It is written at every step boundary in ONE transaction, and only the parts that changed are written.

Tables (created here, not in database.py: the store owns them):
  task_runs           one row per turn: request, options, status / stop reason, start and end
  task_state          (run, part) -> JSON of one part of the state
  task_events         timeline of the run: model calls, tool calls, decisions, patches, tests, errors, stop
  task_chat_settings  per-chat overrides (trace mode)

Stop reasons: finished | step_limit | user_stop | stuck | strategy_stop | question | error | crash | interrupted.
A run still "running" at the next start of the engine became "crash" (recover).

Crash resume: the "Continue" turn reloads the saved state (requirements, attempts, debug stage, compaction summary,
todos) and the resume note lists the side-effecting actions already done with their results; repeating one of them
exactly needs the user's confirmation (agent_loop._run_tool_safely). A side-effecting call is written durably BEFORE
it runs (part "pending_side_effects": tool, arguments hash, started_at): if the engine dies while it runs, the resume
knows it and an identical call asks again, saying its outcome is unknown. Handoff: export_state() is a JSON a user or
another worker can import (import_state) and continue from the same "Continue" card.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, recorder, resume, store. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import difflib
import hashlib
import json
import logging
import time
import traceback
from pathlib import Path
from typing import Any

from engine.agents.modes.edits import PATH_EDIT_TOOLS
from engine.core.ids import new_id, utc_now_iso

from engine.agents.runs.task_store.common import (
    CRASH,
    EDITING_TOOLS,
    ERROR,
    FINISHED,
    IMPORTED,
    INTERRUPTED,
    MAX_ARGS_CHARS,
    MAX_DIFF_CHARS,
    MAX_EVENTS_PER_RUN,
    MAX_FILE_READ,
    MAX_OUTPUT_HEAD,
    MAX_RUNS_PER_CHAT,
    MAX_SIDE_EFFECTS,
    MAX_SUMMARY_CHARS,
    MAX_TEST_IDS,
    NO_SIDE_EFFECT_TOOLS,
    QUESTION,
    RESUMABLE,
    RUNNING,
    SCHEMA,
    STATE_FORMAT,
    STATE_VERSION,
    STATUSES,
    STEP_LIMIT,
    STRATEGY_STOP,
    STUCK,
    TRACE_MODES,
    USER_STOP,
    _dumps,
    _edit_texts,
    _read,
    _test_results,
    action_key,
    action_signature,
    count_changes,
    equivalent_actions,
    is_side_effect,
    keys_of,
    logger,
    short_json,
    stack_summary,
    unified_diff,
)
from engine.agents.runs.task_store.recorder import (
    TaskRecorder,
)
from engine.agents.runs.task_store.resume import (
    RESUME_HEADER,
    restore_into_loop,
    resume_section,
)
from engine.agents.runs.task_store.store import (
    TaskStore,
    chat_trace_mode,
)
