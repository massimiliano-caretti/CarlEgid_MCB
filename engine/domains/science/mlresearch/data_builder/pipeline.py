"""
Many rows at once, written in their order. Rows start while fewer than the WINDOW are in flight (four per model slot
the server gives the recipe: the model calls themselves wait in executor.AdaptiveLimit; with no model block, enough
rows for a full batch of sandboxed checks). A row that finishes early waits in memory until every row before it is
written, so the journal is always the rows 0..n-1 of the run: the resume point is its length.

A dedupe compares a row with the EARLIER rows: rows pass it in index order (Turnstile), so the output does not depend
on the timing. The budget (rows, tokens, minutes) stops new rows; the rows in flight end and are kept. A stop cancels
the rows in flight (what their model calls made is in the block cache); a RunStopped (a service not usable) stops the
run with its reason.
"""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable

from engine.domains.science.mlresearch.data_builder.executor import RowResult, RunStopped, Runtime

ROWS_PER_SLOT = 4
WINDOW_WITHOUT_MODELS = 64
REASONS_KEPT = 20                        # drop reasons counted by name (the rest as "other")


class Turnstile:
    """Rows pass in index order: enter(i) returns once every row before i has left (passed or never came)."""

    def __init__(self, start: int) -> None:
        self.next, self._left, self._waiting = start, set(), {}

    async def enter(self, index: int) -> None:
        if index != self.next:
            await self._waiting.setdefault(index, asyncio.Event()).wait()

    def leave(self, index: int) -> None:
        self._left.add(index)
        while self.next in self._left:
            self._left.discard(self.next)
            self.next += 1
        waiting = self._waiting.pop(self.next, None)
        if waiting is not None:
            waiting.set()


@dataclass
class Budget:
    tokens: int = 0                      # 0 = no cap
    seconds: float = 0.0


@dataclass
class Progress:
    total: int
    done: int = 0
    kept: int = 0
    dropped: Counter = field(default_factory=Counter)
    tokens: int = 0
    calls: int = 0
    hits: int = 0
    external_s: float = 0.0
    overhead_s: float = 0.0              # the rows' own time outside model calls, checks and tools
    elapsed_before: float = 0.0          # the run's earlier sessions (before a stop / resume)
    started: float = field(default_factory=time.monotonic)

    def add(self, row: RowResult) -> None:
        self.done += 1
        if row.kept:
            self.kept += 1
        else:
            reason = row.reason.split(":", 1)[0] or "dropped"
            known = reason in self.dropped or len(self.dropped) < REASONS_KEPT
            self.dropped[reason if known else "other"] += 1
        self.tokens += row.tokens
        self.calls += row.calls
        self.hits += row.hits
        self.external_s += row.external_s
        self.overhead_s += max(0.0, row.wall_s - row.external_s)

    def elapsed(self) -> float:
        return self.elapsed_before + time.monotonic() - self.started

    def to_dict(self) -> dict:
        elapsed = self.elapsed()
        made = max(1, self.done)
        rate = self.done / elapsed if elapsed > 0 and self.done else 0.0
        left = max(0, self.total - self.done)
        return {"total": self.total, "done": self.done, "kept": self.kept, "dropped": dict(self.dropped),
                "tokens": self.tokens, "model_calls": self.calls, "cache_hits": self.hits,
                "elapsed_s": round(elapsed, 2), "rows_per_s": round(rate, 3),
                "eta_s": round(left / rate, 1) if rate else None,
                "tokens_per_row": round(self.tokens / made, 1),
                "tokens_estimate": round(self.tokens / made * self.total) if self.done else None,
                "overhead_ms_per_row": round(1000 * self.overhead_s / made, 3)}


# --------------------------------------------------------------------------- #
# The run of a range of rows
# --------------------------------------------------------------------------- #

class Pipeline:
    def __init__(self, runtime: Runtime, sink: Callable[[RowResult], None], progress: Progress,
                 budget: Budget | None = None, stop: asyncio.Event | None = None,
                 on_progress: Callable[[], None] | None = None) -> None:
        self.runtime, self.sink, self.progress = runtime, sink, progress
        self.budget, self.stop = budget or Budget(), stop or asyncio.Event()
        self.on_progress = on_progress or (lambda: None)

    def window(self) -> int:
        models = set(self.runtime.models().values())
        if not models:
            return WINDOW_WITHOUT_MODELS
        return ROWS_PER_SLOT * max(self.runtime.ports.models.concurrency(model) for model in models)

    def _over_budget(self) -> bool:
        budget, progress = self.budget, self.progress
        return bool((budget.tokens and progress.tokens >= budget.tokens)
                    or (budget.seconds and progress.elapsed() >= budget.seconds))

    async def run(self, start: int, end: int) -> tuple[str, str]:
        """(status, reason) once rows start..end-1 are written, or the run stopped: finished | budget | stopped |
        failed."""
        gates = {step.block["id"]: Turnstile(start) for step in self.runtime.steps if step.kind.ordered}
        flight: dict[asyncio.Task, int] = {}
        done: dict[int, RowResult] = {}
        launch = written = start
        status, reason = "finished", ""
        stopped = asyncio.ensure_future(self.stop.wait())
        try:
            while True:
                limit = self.window()
                while (launch < end and len(flight) < limit and not self.stop.is_set() and status == "finished"
                       and not self._over_budget()):
                    flight[asyncio.ensure_future(self.runtime.row(launch, gates))] = launch
                    launch += 1
                if not flight:
                    break
                finished, _ = await asyncio.wait([*flight, stopped], return_when=asyncio.FIRST_COMPLETED)
                for task in finished:
                    if task is stopped:
                        continue
                    index = flight.pop(task)
                    error = task.exception()
                    if isinstance(error, RunStopped):
                        status, reason = "failed", str(error)
                    elif error is not None:
                        status, reason = "failed", f"row {index}: {type(error).__name__}: {error}"
                    else:
                        done[index] = task.result()
                while written in done:                          # in order: what is before a gap waits
                    row = done.pop(written)
                    self.sink(row)
                    self.progress.add(row)
                    written += 1
                self.on_progress()
                if self.stop.is_set() or status == "failed":
                    break
        finally:
            stopped.cancel()
            for task in flight:
                task.cancel()
            if flight:
                await asyncio.gather(*flight, return_exceptions=True)
        if status == "failed":
            return status, reason
        if self.stop.is_set() and written < end:
            return "stopped", f"stopped at row {written} of {end}"
        if written < end:
            return "budget", f"budget reached at row {written} of {end}"
        return "finished", ""
