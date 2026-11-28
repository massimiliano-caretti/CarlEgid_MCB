"""
Structured debugging mode: a protocol for bug fixes, failing tests and tracebacks.

When the request of a coding turn is a bug report (traceback, failing test, "it crashes", "fix the bug"...)
or the model calls start_debugging, the turn follows six stages, kept by a small state machine that watches
the tool calls of the main agent and steers it with short notes (never saved in the chat):

    1. reproduce    a failing test or a minimal script; the exact failure is recorded
    2. hypothesize  2-3 hypotheses about the cause, each with how to test it
    3. instrument   targeted prints/logging (marked "DEBUG") or a probe script in the chat's scratch area;
                    optionally git_bisect when the bug is a regression (optional stage); the notes suggest
                    trace_execution on the failing reproduction first (runtime values block by block, no prints;
                    each run is kept in the protocol state: target, outcome, excerpt)
    4. fix          the root cause (an edit that is not instrumentation)
    5. verify       the reproduction passes now (plus the verification layer of the turn)
    6. cleanup      the diff of the turn must not keep the instrumentation added in stage 3: leftovers are
                    flagged to the model before it finishes

The current stage is shown in the activity line (agents/activity.py) and in the todo panel (a "todos" card,
the same as update_todos; the debug items have ids "debug-N" and live next to the model's own items).
Nothing happens for requests that are not bug tasks: the session stays inactive and its hooks return at once.

Glue for agent_loop.py (one-line hooks):
    create_session(loop)                 every main-agent loop (inactive unless the request is a bug task)
    observe_text(loop, content)          assistant text: hypotheses written as a list
    observe(loop, call, result)          tool calls: reproduction, instrumentation, fix, verification
    turn_end_gate(loop) -> bool          unverified fix / leftover instrumentation: one note, the model goes on
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: detection, protocol, sessions. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import asyncio
import difflib
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.agents.modes.edits import FILE_CHANGING_TOOLS, changed_paths, is_file_change
from engine.coding.analysis.failing_test_reproduced import is_probe_file
from engine.coding.turn.task_detection import TRACEBACK

from engine.agents.modes.debug_mode.detection import (
    ACTIVITY_PHASE, BUG_WORDS, CLEANUP, DONE, EDITING_TOOLS, ERROR_NAME, FAILING_TEST, FAILURE_EXCERPT_CHARS,
    FEATURE_PHRASES, FIX, HUNK, HYPOTHESIS_CONTEXT, HYPOTHESIZE, INSPECTION, INSTRUMENT, LENIENT_DEBUG, LIST_ITEM,
    Leftover, MAX_GATE_ROUNDS, MAX_TRACES, MAX_TRACKED_CHATS, REGISTRY_ATTRIBUTE, REPRODUCE, RUN_FAILURE, RUN_TOOLS,
    STAGES, STAGE_TITLES, STRONG_DEBUG, TEST_FILE, TODO_PREFIX, VERIFY, added_lines, edit_added_lines,
    extract_hypotheses, find_leftover_instrumentation, is_bug_task, is_debug_line, logger, unified_diff,
)
from engine.agents.modes.debug_mode.protocol import (
    DebugProtocol, EDIT_BEFORE_HYPOTHESES_NOTE, EDIT_BEFORE_REPRODUCE_NOTE, LEFTOVER_NOTE, PROTOCOL_NOTE,
    STAGE_NOTES, STILL_FAILING_NOTE, UNVERIFIED_NOTE,
)
from engine.agents.modes.debug_mode.sessions import (
    DebugSession, activate, create_session, observe, observe_text, report_activity, session_for, todos_card_for,
    turn_diff, turn_end_gate, _after_change, _call_label, _display, _is_scratch, _registry, _request_text,
)
