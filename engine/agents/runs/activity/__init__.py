"""
Live activity indicator of a turn ("✻ Thinking… (34 s · ↓ 1.2k tokens · 9.8k/16k)").

One ActivityTracker per turn, owned by its TurnBroadcast (agents/turn_broadcast.py). It watches the
events of the turn as they are emitted and sends `activity` events to the listeners:

    phase            queued, loading_model, reading_prompt, thinking, writing, tool:<name>,
                     waiting_permission, waiting_gpu, compacting, verifying, reviewing, working, done
    label / detail   short description (tool argument, verification step...)
    progress         {"done": 3, "total": 7} when the phase reports one (e.g. tests run so far)
    elapsed_s        seconds since the start of the turn; phase_elapsed_s since the start of the phase
    output_tokens    tokens written so far (streamed fragments, corrected with eval_count at the end of a step)
    thinking_tokens  thinking fragments of the turn so far (part of output_tokens; absent before any thinking)
    prompt_tokens    last known prompt size, context_used (prompt + current output) and num_ctx (context gauge)
    tokens_per_s     generation speed of the last model step
    think            think decision of the current step {"think": bool, "reason", "mode"} (adaptive thinking)
    turn             (phase "done" only) final statistics, seconds per phase too (phase_ledger.py), kept with the answer

An activity event is sent on every phase change (at most one every MIN_GAP_S) and as a heartbeat at most
every HEARTBEAT_S while a phase lasts. Activity events are NOT stored with the turn and never reach the turn
journal (no database write per heartbeat): a reconnecting client receives only the latest one.
Old clients ignore the unknown event type.

The tracker is inactive (sends nothing) until the agent loop starts (begin) or the turn is queued: plain
broadcasts used without an agent loop stay exactly as before.

API for other modules (no-ops when no turn is running in the current context):

    activity.report("verifying", "tests", progress=(3, 7))   # phase reported by the verification layer
    with activity.phase("reviewing"): ...                     # phase for a block, previous one restored after
    await ctx.emit(activity.report_event("verifying", "lint")) # same, through the emit of the turn
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: phases, tracker, reporting. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import asyncio
import contextlib
import contextvars
import logging
import os
import threading
import time
from typing import Any, Callable, Iterator

from engine.agents.runs.phase_ledger import PhaseLedger
from engine.core import stream_events
from engine.core.stream_events import StreamEvent

from engine.agents.runs.activity.phases import (
    COMPACTING, CONTENTION_LOADING_MARK, CONTENTION_MARK, DONE, EVENT_TYPE, HEARTBEAT_S, LABEL_CHARS, LOADING_MODEL,
    MIN_GAP_S, QUEUED, READING_PROMPT, REVIEWING, STATUS_PHASES, contention_phase, THINKING, TOOL_PREFIX, VERIFYING, WAITING_GPU,
    WAITING_PERMISSION, WORKING, WRITING, logger, normalize_progress, report_event, short_label, _current,
)
from engine.agents.runs.activity.tracker import ActivityTracker, _Segment
from engine.agents.runs.activity.reporting import (
    begin, chunk, current, install, loaded_context, model_loaded, phase, report, step_end, step_start,
)
