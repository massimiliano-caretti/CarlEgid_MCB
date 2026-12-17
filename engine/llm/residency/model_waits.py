"""
The time a turn spends waiting for its model to be READY: not the turn's work (live 2026-12-17: a cold llama-server
took 85 s to start inside the first model call, the chat turn's 300 s budget closed it after 2 of 15 steps before the
model reached the tool asked for, and the phases record showed the start-up as overhead, waiting_s 0.0).

  ModelWaits      one per turn (the chat runner installs it with install() when the turn's clock starts): the union of
                  the turn's model waits, so the main run and parallel delegated runs waiting for the same start-up
                  count it once. add(start, end) returns the seconds newly covered and hands each new piece to
                  on_wait (the activity ledger moves them to "loading_model": engine/agents/runs/activity/tracker.py)
  note(seconds)   a wait of this context that ended now (or `ago` seconds before now): a no-op without a turn's meter
                  or under MIN_WAIT_S. Reported by the meters every backend already feeds
                  (engine/llm/speeds/inference_metrics.py): the GPU coordinator's admission wait (note_wait), a
                  llama-server the call started (note_load), Ollama's own load_duration of the call (Call.end)

A slow model (owner 2026-12-17: inkling-2-mini-base partly in RAM, prefill ~51 tok/s, decode ~14 tok/s, the turn
closed "after 5 of 15 steps" with prefill 204 s and decode 131 s, before the tool was called) is counted at the speed
of a normal one: model_time() / note_model_time() at the end of each call (Call.end, inference_metrics.py)

  counted         min(actual, new prompt tokens / prefill_tps + decoded tokens / decode_tps), the reference speeds of
                  the meter (agent.chat_turn_reference_prefill_tps / _decode_tps; 0 = off, everything counted)
  slow()          the rest, actual - counted, as a span at the end of the call (after its own waits, so never the
                  same seconds twice) in the same union: parallel slow calls are left out once. Not a wait: on_wait
                  is not told (the activity ledger keeps it as prefill / decode)

The chat budget (engine/agents/loop/chat_budget.py) does not count excluded() (waited() + slow()) in the turn's
elapsed time, the way it already leaves out the user's time on a permission dialog, up to its absolute cap
(agent.chat_turn_max_seconds). A few spans per turn, a lock for the delegated runs' worker threads, O(1) arithmetic
per call; nothing is measured here.
"""

from __future__ import annotations

import contextvars
import logging
import threading
import time
from typing import Callable

logger = logging.getLogger(__name__)

MIN_WAIT_S = 0.25              # shorter: a model already loaded, a free GPU (prefill_cache.LOAD_S)
MAX_SPANS = 64                 # merged spans kept per turn (a turn has a handful of loads)


class ModelWaits:
    """The model waits of one turn as merged (start, end) spans of `clock` time."""

    __slots__ = ("clock", "on_wait", "prefill_tps", "decode_tps", "_spans", "_total", "_slow", "_lock")

    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 on_wait: Callable[[float, float], None] | None = None,
                 prefill_tps: float = 0.0, decode_tps: float = 0.0):
        self.clock, self.on_wait = clock, on_wait
        self.prefill_tps, self.decode_tps = _speed(prefill_tps), _speed(decode_tps)
        self._spans: list[tuple[float, float]] = []
        self._total = 0.0
        self._slow = 0.0
        self._lock = threading.Lock()

    def waited(self) -> float:
        """Seconds of the turn spent waiting for a model (overlapping waits counted once)."""
        return self._total - self._slow

    def slow(self) -> float:
        """Seconds of the turn's model calls beyond the reference speeds (not counted, like the waits)."""
        return self._slow

    def excluded(self) -> float:
        """Everything the turn's budget leaves out: waited() + slow()."""
        return self._total

    def model_time(self, seconds: float, prompt_tokens: int | None, decoded_tokens: int | None) -> float:
        """A model call that just ended took `seconds` of model time (its waits left out) for `prompt_tokens` read
        and `decoded_tokens` written: the part beyond the reference speeds, left out as slow (0.0 when off, or
        when the call reported no token count: its speed is unknown, nothing is guessed)."""
        if not (self.prefill_tps and self.decode_tps) or (prompt_tokens is None and decoded_tokens is None):
            return 0.0
        counted = max(0, prompt_tokens or 0) / self.prefill_tps + max(0, decoded_tokens or 0) / self.decode_tps
        extra = seconds - min(seconds, counted)
        if extra < MIN_WAIT_S:
            return 0.0
        end = self.clock()
        return self.add(end - extra, end, slow=True)

    def add(self, start: float, end: float, slow: bool = False) -> float:
        """A wait (slow: time of a slow model) from `start` to `end`: the seconds not already covered by an earlier
        one of the turn."""
        if end - start < MIN_WAIT_S:
            return 0.0
        with self._lock:
            pieces, cursor = [], start
            for low, high in self._spans:               # sorted, disjoint
                if high <= cursor or low >= end:
                    continue
                if low > cursor:
                    pieces.append((cursor, low))
                cursor = max(cursor, high)
                if cursor >= end:
                    break
            if cursor < end:
                pieces.append((cursor, end))
            merged = sorted([*self._spans, (start, end)])
            self._spans = []
            for low, high in merged:
                if self._spans and low <= self._spans[-1][1]:
                    self._spans[-1] = (self._spans[-1][0], max(self._spans[-1][1], high))
                else:
                    self._spans.append((low, high))
            del self._spans[:-MAX_SPANS]
            added = sum(high - low for low, high in pieces)
            self._total += added
            if slow:
                self._slow += added
        if self.on_wait is not None and not slow:
            for low, high in pieces:
                try:
                    self.on_wait(low, high)
                except Exception as exc:                # a measurement never breaks a model call
                    logger.debug("Model wait not passed on: %s", exc)
        return added


def _speed(value: object) -> float:
    """A reference speed in tokens per second (0.0: not a positive number, the slow-model rule off)."""
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else 0.0


_CURRENT: contextvars.ContextVar[ModelWaits | None] = contextvars.ContextVar("carlegid_model_waits", default=None)


def install(meter: ModelWaits | None) -> contextvars.Token:
    """`meter` is the turn's for this context and the tasks it starts (the delegated runs)."""
    return _CURRENT.set(meter)


def current() -> ModelWaits | None:
    return _CURRENT.get()


def note(seconds: float, ago: float = 0.0) -> float:
    """This context waited `seconds` for its model, ending `ago` seconds before now (0.0 without a turn's meter)."""
    meter = _CURRENT.get()
    try:
        seconds, ago = float(seconds), max(0.0, float(ago))
    except (TypeError, ValueError):
        return 0.0
    if meter is None or seconds < MIN_WAIT_S:
        return 0.0
    end = meter.clock() - ago
    return meter.add(end - seconds, end)


def note_model_time(seconds: float, prompt_tokens: int | None, decoded_tokens: int | None) -> float:
    """A model call of this context ended: its time beyond the reference speeds is left out (model_time; 0.0
    without a turn's meter)."""
    meter = _CURRENT.get()
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        return 0.0
    if meter is None or seconds < MIN_WAIT_S:
        return 0.0
    return meter.model_time(seconds, prompt_tokens, decoded_tokens)


__all__ = ["MIN_WAIT_S", "ModelWaits", "current", "install", "note", "note_model_time"]
