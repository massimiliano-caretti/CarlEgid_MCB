"""
The live inference metrics of every model call, in memory only (gone at a restart): what the Metrics page shows
(engine/maintenance/live_metrics.py, GET /api/system/metrics-live) and what GET /metrics exports under vLLM's names
(engine/maintenance/metrics_export.py). Never a prompt or an answer: counts and times only.

One Call per model call. engine/llm/backends/call_metering.py opens it around OllamaClient.chat_stream / chat (every
engine: Ollama, CarlEgid's llama-server, colibri, vLLM, an endpoint); the /v1 probe adds the requests forwarded as
they are to llama-server or to Ollama (engine/api/compat/monitor_middleware.py). Per call:

  queue     waiting for the GPU before the engine was asked (GpuCoordinator.shared: a generation holds it)
  load      the model loaded for this call: Ollama's load_duration, a llama-server this call started
  ttft      the call's start to its first streamed piece (text, thinking or a tool call)
  itl       the gaps between two streamed pieces (one piece is about one token)
  prompt    the engine's own prompt-reading time (Ollama prompt_eval_duration, llama-server prompt_ms)
  decode    the engine's own writing time (eval_duration, predicted_ms); without it the first to the last piece
  e2e       the call's start to its end

Prompt tokens are the whole prompt; cached = what the engine's prompt cache already held (llama-server cache_n, an
OpenAI-compatible server's cached_tokens, Ollama's inferred by engine/llm/residency/prefill_cache.py); fresh = the
tokens really read. The prompt-reading speed is fresh / prompt time, only when fresh > 0: a call that read no new
token has no prompt speed. A value an engine does not report stays None ("unknown" on the page), never a guess.

Attribution (RT-3): every record also says what was asked for, from the turn's engine route (engine/llm/engines/
turn_route.py, the selector on): the logical model, the engine requested, whether the request fell back to another
engine and why, and the weights identity of the stable mapping when it was served as requested. "model" and "engine"
are the real model called and the engine that answered. Without a route (the selector off, a background call on
another model) the four are None / False.

Model loads (RT-5, engine/llm/engines/load_profile.py): a server CarlEgid starts adds its load profile (add_load: the
newest LOADS kept) and, once ready, waits for its first request (expect_first): the first answered record of that
engine hands its prompt numbers to the load (the record gains "load_profile": the load's id). One dict lookup per call
while nothing waits.

Everything runs on the event loop (the calls, the probe, the readers): no lock. Per (engine, model) a Series keeps
the totals and the histograms (vLLM's buckets); at most MAX_SERIES of them (then "other").
"""

from __future__ import annotations

import contextvars
import itertools
import logging
import time
from bisect import bisect_left
from collections import deque
from typing import Any, Callable

from engine.llm.residency import model_waits

# vLLM's buckets (vllm/v1/metrics/loggers.py), seconds: dashboards written for vLLM read these unchanged
TTFT_BUCKETS = (0.001, 0.005, 0.01, 0.02, 0.04, 0.06, 0.08, 0.1, 0.25, 0.5, 0.75, 1.0, 2.5, 5.0, 7.5, 10.0, 20.0,
                40.0, 80.0, 160.0, 640.0, 2560.0)
ITL_BUCKETS = (0.01, 0.025, 0.05, 0.075, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.75, 1.0, 2.5, 5.0, 7.5, 10.0, 20.0, 40.0,
               80.0)
REQUEST_BUCKETS = (0.3, 0.5, 0.8, 1.0, 1.5, 2.0, 2.5, 5.0, 10.0, 15.0, 20.0, 30.0, 40.0, 50.0, 60.0, 120.0, 240.0,
                   480.0, 960.0, 1920.0, 7680.0)
HISTOGRAMS = {"ttft": TTFT_BUCKETS, "itl": ITL_BUCKETS, "e2e": REQUEST_BUCKETS, "queue": REQUEST_BUCKETS,
              "prefill": REQUEST_BUCKETS, "decode": REQUEST_BUCKETS, "load": REQUEST_BUCKETS}
COUNTERS = ("requests", "ok", "errors", "stopped", "prompt_tokens", "queried_tokens", "cached_tokens",
            "fresh_tokens", "fresh_ms", "generated", "decode_tokens", "decode_ms", "drafted", "accepted", "loads")
RECORDS = 200                   # the newest calls kept for the page's list
MAX_SERIES = 64                 # distinct (engine, model) pairs; more land in (engine, "other")
LIVE_WINDOW_S = 3.0             # the live speed: pieces streamed over the last seconds
LOAD_S = 0.25                   # a load shorter than this was a model already loaded (prefill_cache.LOAD_S)
PIECES_KEPT = 20_000            # timestamps of the last streamed pieces (the live speed's window)
LOADS = 50                      # the newest model loads measured (load_profile.py)
NS = 1_000_000                  # nanoseconds per millisecond
NO_ROUTE = {"requested_model": None, "requested_engine": None, "fallback": False, "fallback_reason": None,
            "weights": None}    # a record's attribution when no turn route covers its model
ROUTE_EXTRAS = ("task_kind", "turn")   # RT-6 (engines.total_time_selector): only in the records of a turn that noted
                                       # them (engine/llm/engines/turn_workload.py reads them)

logger = logging.getLogger(__name__)
CURRENT: contextvars.ContextVar["Call | None"] = contextvars.ContextVar("carlegid_inference_call", default=None)


class Histogram:
    """Per-bucket counts (the last one past the largest bound), their sum and count: Prometheus' shape."""

    __slots__ = ("bounds", "counts", "total", "count")

    def __init__(self, bounds: tuple[float, ...]):
        self.bounds = bounds
        self.counts = [0] * (len(bounds) + 1)
        self.total = 0.0
        self.count = 0

    def observe(self, value: float, times: int = 1) -> None:
        self.counts[bisect_left(self.bounds, value)] += times
        self.total += value * times
        self.count += times

    def merge(self, other: "Histogram") -> None:
        for index, hits in enumerate(other.counts):
            self.counts[index] += hits
        self.total += other.total
        self.count += other.count

    def quantile(self, share: float) -> float | None:
        """The value under which `share` of the samples fall, interpolated inside its bucket (None: no sample)."""
        if not self.count:
            return None
        rank, seen = share * self.count, 0
        for index, hits in enumerate(self.counts):
            if hits and seen + hits >= rank:
                low = self.bounds[index - 1] if index else 0.0
                high = self.bounds[index] if index < len(self.bounds) else low * 2 or 1.0
                return low + (high - low) * max(0.0, rank - seen) / hits
            seen += hits
        return self.bounds[-1]

    def view(self) -> dict[str, Any]:
        def rounded(value: float | None) -> float | None:
            return round(value, 4) if value is not None else None
        return {"bounds": list(self.bounds), "counts": list(self.counts), "sum": round(self.total, 4),
                "count": self.count, "p50": rounded(self.quantile(0.5)), "p90": rounded(self.quantile(0.9)),
                "p99": rounded(self.quantile(0.99))}


class Series:
    """The totals and histograms of one (engine, model) since the engine started."""

    __slots__ = ("engine", "model", "totals", "histograms")

    def __init__(self, engine: str, model: str):
        self.engine, self.model = engine, model
        self.totals = dict.fromkeys(COUNTERS, 0)
        self.histograms = {name: Histogram(bounds) for name, bounds in HISTOGRAMS.items()}


class Call:
    """One model call in progress (opened by InferenceMetrics.begin, ended by end())."""

    __slots__ = ("_store", "id", "model", "client", "stream", "wall", "begun", "first", "last", "pieces", "queue_s",
                 "load_s", "final", "new_tokens", "context", "gaps", "gap_total", "ended")

    def __init__(self, store: "InferenceMetrics", number: int, model: str, client: str, stream: bool,
                 context: int | None):
        self._store, self.id, self.model, self.client, self.stream = store, number, model, client, stream
        self.wall, self.begun = store.wall(), store.clock()
        self.first: float | None = None
        self.last = self.begun
        self.pieces = 0
        self.queue_s: float | None = None             # None: the call never waited for CarlEgid's GPU coordinator
        self.load_s: float | None = None              # set by a backend that knows (a llama-server it started)
        self.final: dict | None = None
        self.new_tokens: int | None = None            # Ollama's fresh prompt tokens (prefill_cache.py)
        self.context = context
        self.gaps = [0] * (len(ITL_BUCKETS) + 1)      # the inter-piece gaps (one histogram row, merged at the end)
        self.gap_total = 0.0
        self.ended = False

    def waited(self, seconds: float) -> None:
        """Time spent waiting for the GPU before the engine was asked (only before the first piece)."""
        if self.first is None:
            self.queue_s = (self.queue_s or 0.0) + max(0.0, seconds)

    def loaded(self, seconds: float) -> None:
        if self.first is None:
            self.load_s = (self.load_s or 0.0) + max(0.0, seconds)

    def piece(self) -> None:
        """A streamed piece (about one token) arrived now."""
        now = self._store.clock()
        if self.first is None:
            self.first = now
        else:
            gap = now - self.last
            self.gaps[bisect_left(ITL_BUCKETS, gap)] += 1
            self.gap_total += gap
        self.last = now
        self.pieces += 1
        self._store.pieces.append(now)

    def end(self, engine: str, outcome: str = "ok", error: str = "", route: dict | None = None) -> dict | None:
        """The call ended ("ok", "error", "stopped"): its record joins the store (once). route: its attribution
        (turn_route.attribution; None = none)."""
        if self.ended:
            return None
        self.ended = True
        self._store.running.pop(self.id, None)
        self._note_engine_load()
        record = self._record(engine, outcome, error)
        if route:
            record.update({key: route.get(key, value) for key, value in NO_ROUTE.items()})
            record.update({key: route[key] for key in ROUTE_EXTRAS if key in route})
        self._note_model_time(record)
        return self._store.add(record, self)

    @staticmethod
    def _note_model_time(record: dict[str, Any]) -> None:
        """The call's model time (its GPU wait and model load left out) for the turn's budget: what a slow model
        took beyond the reference speeds is not the turn's work (model_waits.py model_time)."""
        seconds = ((record["e2e_ms"] or 0.0) - (record["queue_ms"] or 0.0) - (record["load_ms"] or 0.0)) / 1000
        fresh = record["fresh_tokens"]
        model_waits.note_model_time(seconds, fresh if fresh is not None else record["prompt_tokens"],
                                    record["generated_tokens"])

    def _note_engine_load(self) -> None:
        """Ollama's own load of the model for this call (load_duration): the turn's wait for it (model_waits.py),
        placed where it happened, after the GPU wait at the call's start. A load a backend reported already
        (loaded(): a llama-server it started) is not counted twice."""
        if self.load_s is not None or not self.final:
            return
        load = _ms(self.final.get("load_duration"))
        if load is None or load / 1000 < LOAD_S:
            return
        loaded_at = self.begun + (self.queue_s or 0.0) + load / 1000
        model_waits.note(load / 1000, ago=self._store.clock() - loaded_at)

    # ---------------------------------------------------------------- the record
    def _record(self, engine: str, outcome: str, error: str) -> dict[str, Any]:
        final, now = self.final or {}, self._store.clock()
        prompt = _count(final.get("prompt_eval_count")) if final else None
        generated = _count(final.get("eval_count")) if final else None
        if generated is None and self.pieces:
            generated = self.pieces                   # a call cut before its counts: the pieces streamed
        cached = _count(final.get("prompt_cached_tokens"), zero=True)
        fresh = _count(final.get("prompt_new_tokens"), zero=True)
        if fresh is None and self.new_tokens is not None and prompt:
            fresh = max(0, min(prompt, self.new_tokens))
        if cached is None and fresh is not None and prompt:
            cached = max(0, prompt - fresh)
        if fresh is None and cached is not None and prompt:
            fresh = max(0, prompt - cached)
        prompt_ms = _ms(final.get("prompt_eval_duration"))
        decode_ms = _ms(final.get("eval_duration"))
        measured = decode_ms is None and self.first is not None and self.pieces > 1
        if measured:
            decode_ms = (self.last - self.first) * 1000
        load_ms = _ms(final.get("load_duration"))
        if load_ms is None and self.load_s is not None:
            load_ms = self.load_s * 1000
        decoded = generated if not measured else self.pieces - 1
        rate = decoded / (decode_ms / 1000) if decoded and decode_ms and decode_ms > 0 else None
        reading = fresh / (prompt_ms / 1000) if fresh and prompt_ms and prompt_ms > 0 else None
        drafted, accepted = _count(final.get("draft_tokens"), zero=True), _count(final.get("draft_accepted_tokens"),
                                                                                 zero=True)
        used = (prompt or 0) + (generated or 0)
        return {"id": self.id, "started": round(self.wall, 3), "client": self.client, "model": self.model,
                "engine": engine, "stream": self.stream, "status": outcome, "error": error[:160],
                "prompt_tokens": prompt, "cached_tokens": cached, "fresh_tokens": fresh, "generated_tokens": generated,
                "queue_ms": _round(self.queue_s * 1000 if self.queue_s is not None else None),
                "load_ms": _round(load_ms),
                "ttft_ms": _round((self.first - self.begun) * 1000 if self.first is not None else None),
                "prompt_ms": _round(prompt_ms), "decode_ms": _round(decode_ms), "decode_measured": measured,
                "e2e_ms": _round((now - self.begun) * 1000),
                "itl_ms": _round(self.gap_total * 1000 / (self.pieces - 1) if self.pieces > 1 else None, 2),
                "tokens_per_s": _round(rate), "prompt_tokens_per_s": _round(reading),
                "draft_tokens": drafted, "accepted_tokens": accepted,
                "acceptance": _round(accepted / drafted if drafted and accepted is not None else None, 4),
                "drafter": str(final.get("speculation") or "") or None,
                "context": self.context or None,
                "context_fill": _round(used / self.context if self.context and used else None, 4),
                # left this computer (a remote endpoint); the coding turn's cloud step adds its cost (PC-2.1)
                "remote": bool(final.get("remote")), "cost": final.get("cloud_cost"),
                "currency": str(final.get("cloud_currency") or "") or None, **NO_ROUTE}


def _count(value: Any, zero: bool = False) -> int | None:
    """A token count the engine reported (None: not reported; 0 only where a zero means something)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = int(value)
    return number if number > 0 or (zero and number == 0) else None


def _ms(nanoseconds: Any) -> float | None:
    return nanoseconds / NS if isinstance(nanoseconds, (int, float)) and nanoseconds >= 0 else None


def _round(value: float | None, digits: int = 1) -> float | None:
    return round(value, digits) if value is not None else None


class InferenceMetrics:
    """The store (one per engine process: metrics() below)."""

    def __init__(self, clock: Callable[[], float] = time.perf_counter, wall: Callable[[], float] = time.time):
        self.clock, self.wall = clock, wall
        self.since = wall()
        self.running: dict[int, Call] = {}
        self.records: deque[dict] = deque(maxlen=RECORDS)
        self.series: dict[tuple[str, str], Series] = {}
        self.drafters: dict[tuple[str, str, str], dict[str, float]] = {}
        self.pieces: deque[float] = deque(maxlen=PIECES_KEPT)
        self.loads: deque[dict] = deque(maxlen=LOADS)
        self.first_pending: dict[str, Any] = {}   # engine -> the LoadWatch of its last load, until its first request
        self._numbers = itertools.count(1)

    # ---------------------------------------------------------------- writing
    def begin(self, model: str, client: str = "", stream: bool = True, context: int | None = None) -> Call:
        call = Call(self, next(self._numbers), str(model or ""), client, stream, context)
        self.running[call.id] = call
        return call

    def _series(self, engine: str, model: str) -> Series:
        key = (engine, model)
        found = self.series.get(key)
        if found is None:
            if len(self.series) >= MAX_SERIES:
                key = (engine, "other")
                found = self.series.get(key)
            if found is None:
                found = self.series[key] = Series(*key)
        return found

    def add(self, record: dict[str, Any], call: Call | None = None) -> dict[str, Any]:
        """One finished call (from Call.end, or a forwarded /v1 request): totals, histograms, the list."""
        series = self._series(record["engine"], record["model"])
        totals, histograms = series.totals, series.histograms
        totals["requests"] += 1
        totals[{"ok": "ok", "stopped": "stopped"}.get(record["status"], "errors")] += 1
        prompt, cached, fresh = record["prompt_tokens"], record["cached_tokens"], record["fresh_tokens"]
        totals["prompt_tokens"] += prompt or 0
        if prompt and cached is not None:             # the prefix cache was asked and answered for these tokens
            totals["queried_tokens"] += prompt
            totals["cached_tokens"] += min(cached, prompt)
        if fresh and record["prompt_ms"]:
            totals["fresh_tokens"] += fresh
            totals["fresh_ms"] += record["prompt_ms"]
        totals["generated"] += record["generated_tokens"] or 0
        if record["tokens_per_s"] and record["decode_ms"]:
            totals["decode_tokens"] += round(record["tokens_per_s"] * record["decode_ms"] / 1000)
            totals["decode_ms"] += record["decode_ms"]
        totals["drafted"] += record["draft_tokens"] or 0
        totals["accepted"] += record["accepted_tokens"] or 0
        for name, key in (("ttft", "ttft_ms"), ("e2e", "e2e_ms"), ("queue", "queue_ms"), ("prefill", "prompt_ms"),
                          ("decode", "decode_ms")):
            if record[key] is not None:
                histograms[name].observe(record[key] / 1000)
        if record["load_ms"] is not None and record["load_ms"] >= LOAD_S * 1000:
            histograms["load"].observe(record["load_ms"] / 1000)
            totals["loads"] += 1
        if call is not None and call.pieces > 1:
            gaps = histograms["itl"]
            for index, hits in enumerate(call.gaps):
                gaps.counts[index] += hits
            gaps.total += call.gap_total
            gaps.count += call.pieces - 1
        elif record["itl_ms"] is not None and record["generated_tokens"] and record["generated_tokens"] > 1:
            histograms["itl"].observe(record["itl_ms"] / 1000, record["generated_tokens"] - 1)
        self._drafter(record)
        if self.first_pending and record["status"] == "ok" and record["engine"] in self.first_pending:
            self._first_after_load(record)
        self.records.append(record)
        return record

    def add_load(self, profile: dict[str, Any]) -> None:
        """A model load measured (load_profile.py); the same dict is completed by its first request."""
        self.loads.append(profile)

    def expect_first(self, engine: str, watch: Any) -> None:
        """The next answered request of `engine` is the first after the load `watch` measured."""
        self.first_pending[engine] = watch

    def _first_after_load(self, record: dict[str, Any]) -> None:
        watch = self.first_pending.pop(record["engine"])
        try:
            if watch.awaiting_first(record["model"]):
                record["load_profile"] = watch.first_request(record).get("id")
        except Exception:                             # a measure never breaks the call's record
            logger.warning("First request after a load not measured", exc_info=True)

    def add_forwarded(self, *, started: float, client: str, model: str, engine: str, stream: bool, status: str,
                      error: str, ttft_ms: float | None, total_ms: float, prompt: int | None, completion: int | None,
                      timings: dict[str, float]) -> dict[str, Any]:
        """A /v1 request forwarded as it is (no Call measured it): what the probe saw, plus llama-server's timings
        when its answer carried them (prompt_n, cache_n, prompt_ms, predicted_n, predicted_ms, draft_n...)."""
        fresh, cached = _count(timings.get("prompt_n"), zero=True), _count(timings.get("cache_n"), zero=True)
        if prompt is None and fresh is not None:
            prompt = fresh + (cached or 0)
        written = _count(timings.get("predicted_n")) or completion
        prompt_ms, decode_ms = timings.get("prompt_ms"), timings.get("predicted_ms")
        measured = decode_ms is None and ttft_ms is not None and (written or 0) > 1
        if measured:
            decode_ms = max(0.0, total_ms - ttft_ms)
        rate = (written - 1 if measured else written) / (decode_ms / 1000) if written and decode_ms else None
        drafted = _count(timings.get("draft_n"), zero=True)
        accepted = _count(timings.get("draft_n_accepted"), zero=True)
        record = {"id": next(self._numbers), "started": round(started, 3), "client": f"API {client}".strip(),
                  "model": model, "engine": engine, "stream": stream, "status": status, "error": error[:160],
                  "prompt_tokens": prompt, "cached_tokens": cached, "fresh_tokens": fresh, "generated_tokens": written,
                  "queue_ms": None, "load_ms": None, "ttft_ms": _round(ttft_ms), "prompt_ms": _round(prompt_ms),
                  "decode_ms": _round(decode_ms), "decode_measured": measured, "e2e_ms": _round(total_ms),
                  "itl_ms": _round(decode_ms / (written - 1) if decode_ms and written and written > 1 else None, 2),
                  "tokens_per_s": _round(rate),
                  "prompt_tokens_per_s": _round(fresh / (prompt_ms / 1000) if fresh and prompt_ms else None),
                  "draft_tokens": drafted, "accepted_tokens": accepted,
                  "acceptance": _round(accepted / drafted if drafted and accepted is not None else None, 4),
                  "drafter": None, "context": None, "context_fill": None, **NO_ROUTE}
        return self.add(record)

    def _drafter(self, record: dict) -> None:
        """Per (engine, model, drafter): drafted / accepted and the writing speed (the no-drafter rows too)."""
        if record["status"] != "ok" or not record["decode_ms"] or not record["tokens_per_s"]:
            return
        mode = record["drafter"] or ("none" if record["draft_tokens"] is None else "draft")
        row = self.drafters.setdefault((record["engine"], record["model"], mode),
                                       {"requests": 0, "drafted": 0, "accepted": 0, "tokens": 0, "decode_ms": 0.0})
        row["requests"] += 1
        row["drafted"] += record["draft_tokens"] or 0
        row["accepted"] += record["accepted_tokens"] or 0
        row["tokens"] += round(record["tokens_per_s"] * record["decode_ms"] / 1000)
        row["decode_ms"] += record["decode_ms"]

    # ---------------------------------------------------------------- reading
    def live_rate(self) -> float | None:
        """Pieces streamed per second over the last LIVE_WINDOW_S (None: nothing ran in that window)."""
        if not self.running and (not self.pieces or self.clock() - self.pieces[-1] > LIVE_WINDOW_S):
            return None
        start, count = self.clock() - LIVE_WINDOW_S, 0
        for stamp in reversed(self.pieces):
            if stamp < start:
                break
            count += 1
        return round(count / LIVE_WINDOW_S, 1)

    def running_view(self) -> list[dict[str, Any]]:
        now, rows = self.clock(), []
        for call in list(self.running.values()):
            span = call.last - call.first if call.first is not None else 0.0
            rows.append({"id": call.id, "model": call.model, "client": call.client,
                         "elapsed_s": round(now - call.begun, 1),
                         "phase": "waiting" if call.first is None else "writing", "pieces": call.pieces,
                         "ttft_ms": _round((call.first - call.begun) * 1000) if call.first is not None else None,
                         "tokens_per_s": _round((call.pieces - 1) / span) if call.pieces > 1 and span >= 0.2 else None,
                         "context": call.context})
        return rows

    def totals(self, engine: str | None = None) -> dict[str, Any]:
        """The counters summed over every series (or one engine's), with the derived rates."""
        summed = dict.fromkeys(COUNTERS, 0)
        for series in self.series.values():
            if engine is None or series.engine == engine:
                for name, value in series.totals.items():
                    summed[name] += value
        return derived(summed)

    def histograms(self) -> dict[str, dict[str, Any]]:
        merged = {name: Histogram(bounds) for name, bounds in HISTOGRAMS.items()}
        for series in self.series.values():
            for name, histogram in series.histograms.items():
                merged[name].merge(histogram)
        return {name: histogram.view() for name, histogram in merged.items()}

    def drafter_rows(self) -> list[dict[str, Any]]:
        """Per (engine, model, drafter), with the speed against the same model's calls without a drafter."""
        rows = []
        for (engine, model, mode), row in sorted(self.drafters.items()):
            rate = row["tokens"] / (row["decode_ms"] / 1000) if row["decode_ms"] else None
            base = self.drafters.get((engine, model, "none"))
            base_rate = base["tokens"] / (base["decode_ms"] / 1000) if base and base["decode_ms"] else None
            rows.append({"engine": engine, "model": model, "drafter": mode, "requests": row["requests"],
                         "drafted": row["drafted"], "accepted": row["accepted"],
                         "acceptance": _round(row["accepted"] / row["drafted"], 4) if row["drafted"] else None,
                         "tokens_per_s": _round(rate), "baseline_tokens_per_s": _round(base_rate),
                         "speedup": _round(rate / base_rate, 3) if rate and base_rate and mode != "none" else None})
        return rows

    def speed_now(self) -> dict[str, Any]:
        """The top bar's meter (GET /api/system/token-speed, polled every second or so): the live writing speed, the
        newest measured reading speed (an engine reports it only when a call ends) and the phase now: "reading" while
        a call waits for its first piece, "writing" while pieces stream, "idle" otherwise."""
        writing = self.live_rate()
        waiting = [call for call in self.running.values() if call.first is None]
        streaming = [call for call in self.running.values() if call.first is not None]
        phase = "writing" if streaming and writing else "reading" if waiting else "idle"
        read = next((r for r in reversed(self.records) if r.get("prompt_tokens_per_s")), None)
        wrote = next((r for r in reversed(self.records) if r.get("tokens_per_s")), None)
        active = (streaming or waiting)[-1:] or []
        newest = self.records[-1] if self.records else None
        ended = (newest["started"] + (newest.get("e2e_ms") or 0) / 1000) if newest else None
        return {"phase": phase, "running": len(self.running), "writing_tokens_per_s": writing,
                "reading_tokens_per_s": read["prompt_tokens_per_s"] if read else None,
                "reading_tokens": read.get("fresh_tokens") if read else None,
                "last_writing_tokens_per_s": wrote["tokens_per_s"] if wrote else None,
                "model": active[0].model if active else (newest or {}).get("model") or None,
                "idle_s": round(max(0.0, self.wall() - ended), 1) if ended and not self.running else None,
                "calls": len(self.records)}

    def snapshot(self, limit: int = 50) -> dict[str, Any]:
        """The page's part: live, running, totals (overall and per engine), histograms, drafters, newest records."""
        engines = sorted({series.engine for series in self.series.values()})
        newest = list(itertools.islice(reversed(self.records), max(0, int(limit))))
        return {"since": round(self.since, 3), "live_tokens_per_s": self.live_rate(), "running": self.running_view(),
                "totals": self.totals(), "engines": {name: self.totals(name) for name in engines},
                "histograms": self.histograms(), "drafters": self.drafter_rows(), "records": newest,
                "loads": list(reversed(self.loads))}


def derived(totals: dict[str, Any]) -> dict[str, Any]:
    """The counters plus their rates (None where nothing was measured)."""
    out = dict(totals)
    ended = totals["requests"] - totals["stopped"]        # a call the user (or a guard) stopped is not a failure
    out["success_rate"] = _round(totals["ok"] / ended, 4) if ended > 0 else None
    out["cache_hit_rate"] = (_round(totals["cached_tokens"] / totals["queried_tokens"], 4)
                             if totals["queried_tokens"] else None)
    out["prompt_tokens_per_s"] = (_round(totals["fresh_tokens"] / (totals["fresh_ms"] / 1000))
                                  if totals["fresh_ms"] else None)
    out["tokens_per_s"] = (_round(totals["decode_tokens"] / (totals["decode_ms"] / 1000))
                           if totals["decode_ms"] else None)
    out["acceptance"] = _round(totals["accepted"] / totals["drafted"], 4) if totals["drafted"] else None
    out["fresh_ms"], out["decode_ms"] = round(totals["fresh_ms"], 1), round(totals["decode_ms"], 1)
    return out


_STORE = InferenceMetrics()


def metrics() -> InferenceMetrics:
    """The engine's one store."""
    return _STORE


def reset() -> InferenceMetrics:
    """A new empty store (tests, and create_app: a fresh application starts with its own)."""
    global _STORE
    _STORE = InferenceMetrics()
    return _STORE


def note_wait(seconds: float) -> None:
    """The call of this context waited `seconds` for the GPU (GpuCoordinator.shared)."""
    call = CURRENT.get()
    if call is not None:
        call.waited(seconds)
    model_waits.note(seconds)                         # not the turn's work: its time budget leaves it out


def note_load(seconds: float) -> None:
    """The call of this context loaded its model for `seconds` (a llama-server it started)."""
    call = CURRENT.get()
    if call is not None:
        call.loaded(seconds)
    model_waits.note(seconds)


__all__ = ["CURRENT", "Call", "HISTOGRAMS", "Histogram", "ITL_BUCKETS", "InferenceMetrics", "REQUEST_BUCKETS",
           "TTFT_BUCKETS", "derived", "metrics", "note_load", "note_wait", "reset"]
