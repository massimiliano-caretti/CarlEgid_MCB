"""Module API: reports to the tracker of the turn running in the current context (no-ops without one)."""

from __future__ import annotations

import contextlib
from typing import Any, Iterator

from engine.agents.runs.activity.phases import _current
from engine.agents.runs.activity.tracker import ActivityTracker


# --------------------------------------------------------------------------- #
# Module API (the tracker of the turn running in this context)
# --------------------------------------------------------------------------- #

def install(tracker: "ActivityTracker | None") -> None:
    """Makes `tracker` the one of the current context (TurnBroadcast: the turn task inherits it)."""
    _current.set(tracker)


def current() -> "ActivityTracker | None":
    tracker = _current.get()
    return tracker if tracker is not None and not tracker.closed else None


def begin(store: Any = None) -> None:
    """The agent loop starts: activates the indicator; `store` (main agent) persists the message statistics."""
    tracker = current()
    if tracker is not None:
        tracker.activate(store)


def report(phase: str, detail: str = "", progress: Any = None, label: str = "") -> None:
    """
    Sets the phase of the running turn. Callable from any code of the turn, also from a worker thread that
    runs with the context of the turn (asyncio.to_thread, or contextvars.copy_context().run).
    """
    tracker = current()
    if tracker is not None:
        tracker.call_safely(tracker.report, phase, detail, progress, label)


@contextlib.contextmanager
def phase(name: str, detail: str = "", progress: Any = None, label: str = "") -> Iterator[None]:
    """Phase for the duration of a block; the previous phase comes back afterwards (if nothing replaced it)."""
    tracker = current()
    if tracker is None:
        yield
        return
    previous = tracker.phase_state()
    tracker.call_safely(tracker.report, name, detail, progress, label)
    try:
        yield
    finally:
        tracker.call_safely(tracker.restore, previous, name)


def step_start(model: str, num_ctx: int | None, prompt_tokens: int, main: bool = True,
               loaded: bool | None = None, gpu_busy: bool = False, think: dict | None = None) -> None:
    """think: the adaptive thinking decision of the step ({"think", "reason", "mode"}, agents/adaptive_thinking.py)."""
    tracker = current()
    if tracker is not None:
        tracker.step_start(model, num_ctx, prompt_tokens, main, loaded, gpu_busy, think)


def chunk(message: dict) -> None:
    """A fragment of a model call NOT streamed to the user (specialists): counted, sets thinking/writing."""
    tracker = current()
    if tracker is not None and (message.get("thinking") or message.get("content")):
        tracker.chunk(bool(message.get("thinking")), bool(message.get("content")))


def step_end(eval_count: int, prompt_eval_count: int, eval_seconds: float, num_ctx: int | None,
             main: bool = True, prompt_read: int | None = None, prompt_seconds: float = 0.0) -> None:
    """prompt_read: the prompt tokens really read (prefill_cache.py), in prompt_seconds: the reading speed."""
    tracker = current()
    if tracker is not None:
        tracker.step_end(eval_count, prompt_eval_count, eval_seconds, num_ctx, main, prompt_read, prompt_seconds)


def loaded_context(ollama: Any, model: str) -> int:
    """The context length the loaded `model` really has, from the last /api/ps answer already known; 0 = unknown."""
    try:
        cached = getattr(ollama, "_ps_cache", None)
        if not isinstance(cached, tuple) or len(cached) != 2:
            return 0
        entry = next((m for m in cached[1] if isinstance(m, dict) and model in (m.get("name"), m.get("model"))), None)
        return int((entry or {}).get("context_length") or 0)
    except (TypeError, ValueError, AttributeError):
        return 0


def model_loaded(ollama: Any, model: str) -> bool | None:
    """Is `model` already loaded? Answered only from what is already known (no request); None = unknown."""
    try:
        backends_for = getattr(ollama, "_backends_for", None)
        if backends_for and backends_for(model, []):
            return None                                     # another backend (llama.cpp): unknown
        cached = getattr(ollama, "_ps_cache", None)
        if not isinstance(cached, tuple) or len(cached) != 2:
            return None
        return any(model in (m.get("name"), m.get("model")) for m in cached[1] if isinstance(m, dict))
    except Exception:
        return None
