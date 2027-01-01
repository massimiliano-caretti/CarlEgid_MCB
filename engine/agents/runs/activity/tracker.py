"""ActivityTracker: watches the events of a turn and sends the activity events (phase changes and heartbeats)."""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any, Callable

from engine.agents.runs.phase_ledger import PhaseLedger
from engine.core import stream_events
from engine.core.stream_events import StreamEvent

from engine.agents.runs.activity.phases import (
    CONTENTION_LOADING_MARK, CONTENTION_MARK, DONE, EVENT_TYPE, contention_phase, HEARTBEAT_S, LOADING_MODEL, MIN_GAP_S, QUEUED,
    READING_PROMPT, STATUS_PHASES, THINKING, TOOL_PREFIX, WAITING_GPU, WAITING_PERMISSION, WORKING, WRITING, logger,
    normalize_progress, short_label,
)


# --------------------------------------------------------------------------- #
# Tracker
# --------------------------------------------------------------------------- #

class _Segment:
    """Statistics of the assistant message being streamed (thinking time and tokens)."""

    __slots__ = ("thinking_started", "thinking_ended", "thinking_chunks", "content_chunks", "thinking_tokens")

    def __init__(self) -> None:
        self.thinking_started: float | None = None
        self.thinking_ended: float | None = None
        self.thinking_chunks = 0
        self.content_chunks = 0
        self.thinking_tokens: int | None = None             # corrected with eval_count at the end of the step

    def close_thinking(self, now: float) -> None:
        if self.thinking_started is not None and self.thinking_ended is None:
            self.thinking_ended = now

    def thinking_stats(self, now: float) -> dict | None:
        if self.thinking_started is None or not self.thinking_chunks:
            return None
        end = self.thinking_ended if self.thinking_ended is not None else now
        tokens = self.thinking_tokens if self.thinking_tokens is not None else self.thinking_chunks
        return {"seconds": round(max(0.0, end - self.thinking_started), 1), "tokens": int(tokens)}


class ActivityTracker:
    def __init__(self, send: Callable[[StreamEvent], None], clock: Callable[[], float] = time.monotonic,
                 heartbeat_s: float = HEARTBEAT_S, min_gap_s: float = MIN_GAP_S):
        self._send, self._clock = send, clock
        self._heartbeat_s, self._min_gap_s = heartbeat_s, min_gap_s
        self.active, self.closed = False, False
        self._store: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: int | None = None
        self._timer: asyncio.TimerHandle | None = None
        self._last_sent = float("-inf")
        self.started = clock()
        # Phase
        self.phase = WORKING
        self.label = ""
        self.detail = ""
        self.progress: dict | None = None
        self.agent: str | None = None
        self.phase_started = self.started
        self.ledger = PhaseLedger(self.phase, self.started)   # seconds per phase (engine/agents/runs/phase_ledger.py)
        self._before_permission: tuple | None = None
        self._running_tools: dict[str, tuple[str, str, str | None]] = {}   # call_id -> (name, label, agent)
        # Tokens and context
        self.model = ""
        self.steps = 0
        self._confirmed_tokens = 0                          # output of finished steps (eval_count)
        self._step_chunks = 0                               # fragments of the step in progress
        self._eval_tokens = 0
        self._eval_seconds = 0.0
        self.tokens_per_s: float | None = None
        self._first_chunk: float | None = None              # the step in progress: its first and last fragment
        self._last_chunk = 0.0
        self._read_tokens = 0                               # prompt tokens really read (no cache hits) and their time
        self._read_seconds = 0.0
        self.prompt_tokens_per_s: float | None = None       # reading speed of the last step that measured one
        self.prompt_tokens = 0
        self.num_ctx = 0
        self.measured_context: dict | None = None           # {used, window} the model counted at its last main call
        # Messages
        self._segment = _Segment()
        self._thinking_chunks = 0                           # thinking fragments of the whole turn (live count)
        self._message_stats: dict[str, dict] = {}
        self._last_answer_id: str | None = None
        self.final: dict | None = None
        self.turn_extra: dict = {}                          # extra turn statistics (e.g. the automatic effort decision)
        self.think: dict | None = None                      # think decision of the current step (thinking vs writing)

    # ------------------------------------------------------------------ state

    @property
    def output_tokens(self) -> int:
        return self._confirmed_tokens + self._step_chunks

    def activate(self, store: Any = None) -> None:
        if self.closed:
            return
        if store is not None:
            self._store = store
        if self.active:
            return
        self.active = True
        try:
            self._loop = asyncio.get_running_loop()
            self._thread = threading.get_ident()
        except RuntimeError:
            self._loop = None
        self._emit_now()

    def close(self) -> None:
        """End of the broadcast: no more events, no timer left behind."""
        self.closed = True
        self._cancel_timer()

    def call_safely(self, function: Callable, *args) -> None:
        """Runs `function` on the loop of the turn (reports may come from a worker thread)."""
        loop = self._loop
        if loop is not None and self._thread is not None and threading.get_ident() != self._thread:
            try:
                loop.call_soon_threadsafe(function, *args)
            except RuntimeError:
                pass                                        # loop closed: the turn is over
            return
        try:
            function(*args)
        except Exception as exc:                            # the indicator must never break a turn
            logger.debug("Activity report failed: %s", exc)

    def snapshot(self, heartbeat: bool = False) -> dict:
        now = self._clock()
        data: dict[str, Any] = {
            "phase": self.phase, "label": self.label, "detail": self.detail, "progress": self.progress,
            "agent": self.agent, "model": self.model, "step": self.steps,
            "elapsed_s": round(now - self.started, 1), "phase_elapsed_s": round(now - self.phase_started, 1),
            "output_tokens": self.output_tokens, "prompt_tokens": self.prompt_tokens,
            "context_used": self.prompt_tokens + self._step_chunks if self.prompt_tokens else 0,
            "num_ctx": self.num_ctx,
            "tokens_per_s": round(self.tokens_per_s, 1) if self.tokens_per_s else None,
            "running_tools": len(self._running_tools), "heartbeat": heartbeat,
        }
        if self._thinking_chunks:
            data["thinking_tokens"] = self._thinking_chunks  # part of output_tokens: the line shows how much was thinking
        if self.phase.startswith(TOOL_PREFIX):
            data["tool"] = self.phase[len(TOOL_PREFIX):]
        if self.think is not None:
            data["think"] = self.think
        if self.final is not None:
            data["turn"] = self.final
        return data

    def live(self) -> dict:
        """The turn as `carlegid monitor` shows it (never an event): the snapshot plus the speeds of the step in
        progress (its fragments over the time between the first and the last one) and of the prompt reading."""
        data = self.snapshot()
        first, chunks = self._first_chunk, self._step_chunks
        span = self._last_chunk - first if first is not None else 0.0
        data["step_tokens"] = chunks
        data["step_tokens_per_s"] = round((chunks - 1) / span, 1) if chunks > 1 and span >= 0.2 else None
        data["prompt_tokens_per_s"] = round(self.prompt_tokens_per_s, 1) if self.prompt_tokens_per_s else None
        return data

    def speeds(self) -> dict:
        """The whole turn's generation and prompt-reading speeds (tokens/s; None = not measured)."""
        written = self._eval_tokens / self._eval_seconds if self._eval_seconds > 0 else None
        read = self._read_tokens / self._read_seconds if self._read_seconds > 0 else None
        return {"tokens_per_s": round(written, 1) if written else None,
                "prompt_tokens_per_s": round(read, 1) if read else None}

    def phase_state(self) -> tuple:
        return (self.phase, self.label, self.detail, self.progress, self.agent)

    # ------------------------------------------------------------------ phases

    def set_phase(self, phase: str, label: str = "", detail: str = "", progress: dict | None = None,
                  agent: str | None = None) -> None:
        if self.closed or self.phase == DONE:
            return
        changed = phase != self.phase
        same = (not changed and label == self.label and detail == self.detail and progress == self.progress
                and agent == self.agent)
        if same:
            return
        if changed:
            self.phase_started = self.ledger.switch(phase, self._clock())
        self.phase, self.label, self.detail, self.progress, self.agent = phase, label, detail, progress, agent
        if self.active:
            self._emit_soon()

    def report(self, phase: str, detail: str = "", progress: Any = None, label: str = "") -> None:
        if not phase:
            return
        if phase == QUEUED:
            self.activate()
        self.set_phase(str(phase), str(label or ""), str(detail or ""), normalize_progress(progress))

    def restore(self, previous: tuple, replaced: str) -> None:
        """End of a `phase()` block: the previous phase comes back unless something else took over."""
        if self.phase == replaced:
            self.set_phase(*previous)

    def model_waited(self, start: float, end: float) -> None:
        """The turn waited for its model from `start` to `end` (told afterwards, engine/llm/residency/model_waits.py):
        the ledger counts it as loading, not as the phase it showed."""
        if not self.closed:
            self.call_safely(self.ledger.moved_to_waiting, start, end)

    # ------------------------------------------------------------------ model steps

    def step_start(self, model: str, num_ctx: int | None, prompt_tokens: int, main: bool,
                   loaded: bool | None, gpu_busy: bool, think: dict | None = None) -> None:
        if self.closed:
            return
        if main and think is not None:
            self.think = dict(think)
        self.activate()
        self._confirmed_tokens += self._step_chunks          # fragments of streams without a step end
        self._step_chunks, self._first_chunk = 0, None
        self.model = model or self.model
        if main:
            self._segment = _Segment()
            if num_ctx:
                self.num_ctx = int(num_ctx)
            if prompt_tokens:
                self.prompt_tokens = int(prompt_tokens)
        phase = WAITING_GPU if gpu_busy else (LOADING_MODEL if loaded is False else READING_PROMPT)
        detail = ""
        if main and think is not None and think.get("think") is not None:
            detail = f"{'thinking' if think.get('think') else 'no thinking'}: {think.get('reason', '')}"[:120]
        self.set_phase(phase, model if phase == LOADING_MODEL else "", detail=detail, agent=None if main else self.agent)

    def chunk(self, thinking: bool, content: bool) -> None:
        """Fragment of a call not streamed to the user."""
        if self.closed or not self.active:
            return
        self._count_chunk()
        self.set_phase(THINKING if thinking and not content else WRITING, agent=self.agent)

    def _count_chunk(self) -> None:
        self._step_chunks += 1
        self._last_chunk = self._clock()
        if self._first_chunk is None:
            self._first_chunk = self._last_chunk

    def step_end(self, eval_count: int, prompt_eval_count: int, eval_seconds: float, num_ctx: int | None,
                 main: bool, prompt_read: int | None = None, prompt_seconds: float = 0.0) -> None:
        """prompt_read: the prompt tokens the backend really read (not its cache), in prompt_seconds; None = unknown."""
        if self.closed or not self.active:
            return
        eval_count, prompt_eval_count = int(eval_count or 0), int(prompt_eval_count or 0)
        streamed = self._step_chunks
        self._confirmed_tokens += eval_count if eval_count > 0 else streamed
        self._step_chunks, self._first_chunk = 0, None
        self.steps += 1
        if prompt_read and prompt_read > 0 and prompt_seconds and prompt_seconds > 0:
            self._read_tokens += int(prompt_read)
            self._read_seconds += float(prompt_seconds)
            self.prompt_tokens_per_s = int(prompt_read) / float(prompt_seconds)
        if eval_count > 0 and eval_seconds and eval_seconds > 0:
            self._eval_tokens += eval_count
            self._eval_seconds += float(eval_seconds)
            self.tokens_per_s = eval_count / float(eval_seconds)
        if main:
            if num_ctx:
                self.num_ctx = int(num_ctx)
            # With a warm prompt cache some backends count only the new part of the prompt: keep the estimate then
            if prompt_eval_count > 0 and prompt_eval_count * 2 >= self.prompt_tokens:
                self.prompt_tokens = prompt_eval_count
            segment = self._segment
            chunks = segment.thinking_chunks + segment.content_chunks
            if eval_count > 0 and segment.thinking_chunks and chunks:
                segment.thinking_tokens = (eval_count if not segment.content_chunks
                                           else round(eval_count * segment.thinking_chunks / chunks))
        if self.active:
            self._emit_soon()

    # ------------------------------------------------------------------ events of the turn

    def intercept(self, event: StreamEvent) -> bool:
        """True when `event` is a report for the tracker (it is consumed, never forwarded as is)."""
        if event.type != EVENT_TYPE or not event.data.get("report"):
            return False
        data = event.data
        self.report(str(data.get("phase") or ""), str(data.get("detail") or ""), data.get("progress"),
                    str(data.get("label") or ""))
        return True

    def observe(self, event: StreamEvent) -> None:
        """Every event of the turn passes here before reaching the listeners (keep it cheap)."""
        if self.closed:
            return
        kind = event.type
        if kind == "status":
            self._observe_status(event)
            return
        if not self.active:
            return
        try:
            if kind == "thinking" or kind == "token":
                self._observe_text(kind == "thinking")
            elif kind == "message_start":
                self._segment = _Segment()
            elif kind == "tool_call":
                self._observe_tool_call(event.data)
            elif kind == "tool_result":
                self._observe_tool_result(event.data)
            elif kind == "permission_request":
                if self.phase != WAITING_PERMISSION:
                    self._before_permission = self.phase_state()
                self.set_phase(WAITING_PERMISSION, str(event.data.get("tool") or ""))
            elif kind == "permission_resolved":
                previous, self._before_permission = self._before_permission, None
                if self.phase == WAITING_PERMISSION:
                    if previous:
                        self.set_phase(*previous)
                    else:
                        self.set_phase(WORKING)
            elif kind == "context_usage" and event.data.get("measured"):
                if event.data.get("used") and event.data.get("window"):     # kept with the turn (the idle ring)
                    self.measured_context = {"used": int(event.data["used"]), "window": int(event.data["window"])}
            elif kind == "context_usage":
                if event.data.get("window"):
                    self.num_ctx = int(event.data["window"])
                if event.data.get("used"):
                    self.prompt_tokens = int(event.data["used"])
            elif kind == "message_end":
                self._observe_message_end(event.data)
            elif kind == "done":
                self._finish()
        except Exception as exc:                            # the indicator must never break a turn
            logger.debug("Activity tracking failed on %s: %s", kind, exc)

    def _observe_status(self, event: StreamEvent) -> None:
        template = str(event.data.get("key") or event.data.get("text") or "")
        if CONTENTION_MARK in template:
            if self.active:
                params = event.data.get("params") or {}
                self.set_phase(contention_phase(CONTENTION_LOADING_MARK in template, params.get("contended", True)),
                               self.model)
            return
        for prefix, phase in STATUS_PHASES:
            if template.startswith(prefix):
                if phase == QUEUED:
                    self.activate()
                if self.active:
                    self.set_phase(phase)
                return

    def _observe_text(self, thinking: bool) -> None:
        segment = self._segment
        self._count_chunk()
        if thinking:
            segment.thinking_chunks += 1
            self._thinking_chunks += 1
            if segment.thinking_started is None:
                segment.thinking_started = self._clock()
            if self.phase != THINKING:
                self.set_phase(THINKING, detail=self._think_detail())
        else:
            segment.content_chunks += 1
            segment.close_thinking(self._clock())
            if self.phase != WRITING:
                self.set_phase(WRITING, detail=self._think_detail())

    def _think_detail(self) -> str:
        """Why the step thinks or not (adaptive thinking), shown as the detail of the thinking / writing phases."""
        think = self.think or {}
        return str(think.get("reason") or "")[:120] if think.get("think") is not None else ""

    def _observe_tool_call(self, data: dict) -> None:
        self._segment.close_thinking(self._clock())
        name = str(data.get("name") or "tool")
        label = short_label(name, data.get("arguments"))
        agent = data.get("agent") or None
        self._running_tools[str(data.get("call_id") or len(self._running_tools))] = (name, label, agent)
        self.set_phase(TOOL_PREFIX + name, label, agent=agent)

    def _observe_tool_result(self, data: dict) -> None:
        self._running_tools.pop(str(data.get("call_id") or ""), None)
        if self.phase == WAITING_PERMISSION:
            return
        if self._running_tools:
            name, label, agent = next(reversed(self._running_tools.values()))
            self.set_phase(TOOL_PREFIX + name, label, agent=agent)
        else:
            self.set_phase(WORKING)

    def _observe_message_end(self, data: dict) -> None:
        message = data.get("message")
        segment = self._segment
        now = self._clock()
        segment.close_thinking(now)
        if not isinstance(message, dict) or not message.get("id"):
            return
        message_id = str(message["id"])
        thinking = segment.thinking_stats(now)
        if thinking:
            stats = self._message_stats.setdefault(message_id, dict(message.get("stats") or {}))
            stats["thinking"] = thinking
            message["stats"] = dict(stats)                  # the live view gets the numbers with the message
            self._persist(message_id)
        if (message.get("content") or "").strip() and message.get("role", "assistant") == "assistant":
            self._last_answer_id = message_id
        self._segment = _Segment()

    def _finish(self) -> None:
        if self.phase == DONE:
            return
        now = self._clock()
        rate = self._eval_tokens / self._eval_seconds if self._eval_seconds > 0 else None
        self.final = {"elapsed_s": round(now - self.started, 1), "output_tokens": self.output_tokens,
                      "tokens_per_s": round(rate, 1) if rate else None, "steps": self.steps,
                      "phases": self.ledger.summary(now), **self.turn_extra}
        if self.measured_context:
            self.final["context"] = dict(self.measured_context)
        if self._last_answer_id:
            stats = self._message_stats.setdefault(self._last_answer_id, {})
            stats["turn"] = self.final
            self._persist(self._last_answer_id)
        self.phase, self.label, self.detail, self.progress, self.agent = DONE, "", "", None, None
        self.phase_started = self._clock()
        self._cancel_timer()
        self._emit_now()
        self.closed = True

    def _persist(self, message_id: str) -> None:
        """Statistics stored with the message (one write per message, never per heartbeat)."""
        setter = getattr(self._store, "set_message_stats", None)
        if setter is None:
            return
        try:
            setter(message_id, self._message_stats[message_id])
        except Exception as exc:
            logger.warning("Message statistics not saved: %s", exc)

    # ------------------------------------------------------------------ sending

    def _emit_now(self, heartbeat: bool = False) -> None:
        if not self.active:
            return
        self._last_sent = self._clock()
        try:
            self._send(stream_events.activity(self.snapshot(heartbeat)))
        except Exception as exc:
            logger.debug("Activity event not sent: %s", exc)
        if self.phase != DONE:
            self._arm(self._heartbeat_s)

    def _emit_soon(self) -> None:
        """A phase change: sent now, or right after MIN_GAP_S when another event has just gone out."""
        wait = self._last_sent + self._min_gap_s - self._clock()
        if wait <= 0 or self._loop is None:
            self._emit_now()
        else:
            self._arm(wait)

    def _arm(self, delay: float) -> None:
        loop = self._loop
        if loop is None or self.closed:
            return
        self._cancel_timer()
        try:
            self._timer = loop.call_later(max(0.0, delay), self._tick)
        except RuntimeError:                                # loop closed
            self._timer = None

    def _tick(self) -> None:
        self._timer = None
        if self.closed or not self.active:
            return
        heartbeat = self._clock() - self._last_sent >= self._heartbeat_s * 0.9
        self._emit_now(heartbeat=heartbeat)

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
