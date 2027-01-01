"""Phases of a turn, timing constants of the activity events, the label / progress helpers and the report event."""

from __future__ import annotations

import contextvars
import logging
import os
from typing import TYPE_CHECKING, Any

from engine.core.stream_events import StreamEvent

if TYPE_CHECKING:
    from engine.agents.runs.activity.tracker import ActivityTracker


logger = logging.getLogger("engine.agents.runs.activity")

EVENT_TYPE = "activity"
HEARTBEAT_S = 1.0               # at most one heartbeat per second while a phase lasts
MIN_GAP_S = 0.15                # phase changes closer than this are merged into one event
LABEL_CHARS = 48

QUEUED, LOADING_MODEL, READING_PROMPT = "queued", "loading_model", "reading_prompt"
THINKING, WRITING, WORKING = "thinking", "writing", "working"
WAITING_PERMISSION, WAITING_GPU = "waiting_permission", "waiting_gpu"
COMPACTING, VERIFYING, REVIEWING, DONE = "compacting", "verifying", "reviewing", "done"
TOOL_PREFIX = "tool:"

# Status texts of code that does not report its phase directly (template prefix -> phase)
STATUS_PHASES = (
    ("In the queue", QUEUED),
    ("Waiting for the GPU", WAITING_GPU),
    ("Compacting the context", COMPACTING),
    ("Checking the code changes", VERIFYING),
    ("Checking the result", REVIEWING),
    ("The check found something to fix", WORKING),
    ("I found something to fix", WORKING),
)
# contention.describe(): the model did not answer yet ("...is still loading" = the model is being loaded)
CONTENTION_MARK = "has not answered for"
CONTENTION_LOADING_MARK = "still loading"



def contention_phase(loading: bool, contended: bool) -> str:
    """Phase of a slow first token: loading the model, waiting for a GPU that something else holds, or (nothing
    else on the GPU) still reading a long prompt (2026-12-10: a 6k-token prompt read on the CPU showed "waiting_gpu")."""
    return LOADING_MODEL if loading else WAITING_GPU if contended else READING_PROMPT


_current: contextvars.ContextVar["ActivityTracker | None"] = contextvars.ContextVar("carlegid_activity", default=None)


def normalize_progress(progress: Any) -> dict | None:
    """(3, 7), [3, 7], {"done": 3, "total": 7} -> {"done": 3, "total": 7}; anything else -> None."""
    try:
        if isinstance(progress, dict):
            done, total = progress.get("done"), progress.get("total")
        elif isinstance(progress, (tuple, list)) and len(progress) == 2:
            done, total = progress
        else:
            return None
        done, total = int(done), int(total)
    except (TypeError, ValueError):
        return None
    return {"done": max(0, done), "total": max(0, total)} if total > 0 else None


def short_label(name: str, arguments: Any) -> str:
    """A few words about a tool call: the file, command, query or URL it works on."""
    args = arguments if isinstance(arguments, dict) else {}
    for key in ("path", "file_path", "file", "command", "query", "pattern", "url", "target", "name", "task"):
        value = args.get(key)
        if value and isinstance(value, (str, int, float)):
            text = " ".join(str(value).split())
            if key in ("path", "file_path", "file") and len(text) > LABEL_CHARS:
                text = os.path.basename(text.rstrip("/")) or text
            return text if len(text) <= LABEL_CHARS else text[:LABEL_CHARS - 1] + "…"
    return ""


def report_event(phase: str, detail: str = "", progress: Any = None, label: str = "") -> StreamEvent:
    """The same report as an event for code that only has the emit of the turn (intercepted by the broadcast)."""
    return StreamEvent(EVENT_TYPE, {"report": True, "phase": phase, "detail": detail, "label": label,
                                    "progress": normalize_progress(progress)})
