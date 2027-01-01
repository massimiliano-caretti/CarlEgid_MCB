"""
The API monitor's memory (UNS-21): the last N requests to /v1 and their totals per endpoint and model, in memory only
(gone at a restart), never the prompt or the answer text: only what a request was (endpoint, client, caller, model),
how it went (status, an error line of at most ERROR_CHARS), how long it took (time to the first token of a stream,
total) and its token counts.

  RequestLog(size)           a deque of `size` records (older ones drop off); size 0 = recording off
  log.add(record)            O(1): the record, the lifetime totals of its (endpoint, model), the listeners woken
  log.snapshot(limit)        {size, kept, total, records newest first, window (per endpoint and model over the kept
                             records: count, errors, TTFT and total p50 / p95, tokens), lifetime totals}
  log.recent(limit)          {enabled, total, records newest first}: no aggregates (`carlegid monitor`, polled)
  log.changed()              an asyncio.Event a listener awaits (the monitor page's stream): set by the next add

The size is integrations.openai_api.monitor_size (default DEFAULT_SIZE; 0 = off). Distinct (endpoint, model) pairs
in the lifetime totals are capped at MAX_KEYS (a client sending ever new model names lands in "other").
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from itertools import islice
from dataclasses import asdict, dataclass, field
from typing import Any

DEFAULT_SIZE = 500
MAX_SIZE = 10_000
MAX_KEYS = 200
ERROR_CHARS = 160
FIELD_CHARS = 120


@dataclass(slots=True)
class V1Record:
    started: float                    # wall clock (epoch seconds)
    endpoint: str                     # "POST /v1/chat/completions"
    client: str = ""                  # the User-Agent's product, e.g. "OpenAI/Python 1.x"
    caller: str = ""                  # "local" | "network" | "key <id>"
    model: str = ""
    status: int = 0
    stream: bool = False
    ttft_ms: float | None = None      # streams: first chunk carrying text; None otherwise
    total_ms: float = 0.0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    error: str = ""


@dataclass(slots=True)
class _Totals:
    count: int = 0
    errors: int = 0
    total_ms: float = 0.0
    ttft_ms: float = 0.0
    ttft_count: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0


def _percentile(values: list[float], share: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(share * (len(ordered) - 1) + 0.5))], 1)


def is_error(record: V1Record) -> bool:
    return record.status >= 400 or bool(record.error)


@dataclass
class RequestLog:
    size: int = DEFAULT_SIZE
    records: deque = field(init=False)
    totals: dict = field(init=False, default_factory=dict)
    total: int = field(init=False, default=0)
    since: float = field(init=False, default_factory=time.time)
    _changed: asyncio.Event | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        self.size = max(0, min(MAX_SIZE, int(self.size or 0)))
        self.records = deque(maxlen=self.size or 1)

    @property
    def enabled(self) -> bool:
        return self.size > 0

    def add(self, record: V1Record) -> None:
        if not self.enabled:
            return
        self.records.append(record)
        self.total += 1
        key = (record.endpoint, record.model)
        totals = self.totals.get(key)
        if totals is None:
            if len(self.totals) >= MAX_KEYS:
                key = (record.endpoint, "other")
                totals = self.totals.setdefault(key, _Totals())
            else:
                totals = self.totals[key] = _Totals()
        totals.count += 1
        totals.errors += is_error(record)
        totals.total_ms += record.total_ms
        if record.ttft_ms is not None:
            totals.ttft_ms += record.ttft_ms
            totals.ttft_count += 1
        totals.prompt_tokens += record.prompt_tokens or 0
        totals.completion_tokens += record.completion_tokens or 0
        if self._changed is not None:          # every listener wakes; the next one awaits a fresh event
            self._changed.set()
            self._changed = None

    def changed(self) -> asyncio.Event:
        """The event the next add sets (take it BEFORE reading a snapshot: no add is ever missed)."""
        if self._changed is None:
            self._changed = asyncio.Event()
        return self._changed

    def _window(self) -> list[dict]:
        groups: dict[tuple[str, str], list[V1Record]] = {}
        for record in self.records:
            groups.setdefault((record.endpoint, record.model), []).append(record)
        rows = []
        for (endpoint, model), records in groups.items():
            totals = [r.total_ms for r in records]
            ttfts = [r.ttft_ms for r in records if r.ttft_ms is not None]
            rows.append({"endpoint": endpoint, "model": model, "count": len(records),
                         "errors": sum(is_error(r) for r in records),
                         "total_p50_ms": _percentile(totals, 0.5), "total_p95_ms": _percentile(totals, 0.95),
                         "ttft_p50_ms": _percentile(ttfts, 0.5), "ttft_p95_ms": _percentile(ttfts, 0.95),
                         "prompt_tokens": sum(r.prompt_tokens or 0 for r in records),
                         "completion_tokens": sum(r.completion_tokens or 0 for r in records)})
        return sorted(rows, key=lambda row: (-row["count"], row["endpoint"], row["model"]))

    def _lifetime(self) -> list[dict]:
        rows = [{"endpoint": endpoint, "model": model, "count": t.count, "errors": t.errors,
                 "total_mean_ms": round(t.total_ms / t.count, 1) if t.count else None,
                 "ttft_mean_ms": round(t.ttft_ms / t.ttft_count, 1) if t.ttft_count else None,
                 "prompt_tokens": t.prompt_tokens, "completion_tokens": t.completion_tokens}
                for (endpoint, model), t in self.totals.items()]
        return sorted(rows, key=lambda row: (-row["count"], row["endpoint"], row["model"]))

    def recent(self, limit: int) -> dict[str, Any]:
        """The newest `limit` records and the count only (`carlegid monitor`, polled: no aggregates computed)."""
        newest = [asdict(record) for record in islice(reversed(self.records), max(0, int(limit)))] \
            if self.enabled else []
        return {"enabled": self.enabled, "total": self.total, "records": newest}

    def snapshot(self, limit: int = 200) -> dict[str, Any]:
        kept = list(self.records) if self.enabled else []
        newest = [asdict(record) for record in reversed(kept[-max(0, int(limit)):])] if limit else []
        return {"enabled": self.enabled, "size": self.size, "kept": len(kept), "total": self.total,
                "since": self.since, "records": newest, "window": self._window() if self.enabled else [],
                "lifetime": self._lifetime()}


_LOG: RequestLog | None = None


def configured_size(settings: Any) -> int:
    integration = (getattr(settings, "integrations", None) or {}).get("openai_api", {}) or {}
    try:
        return int(integration.get("monitor_size", DEFAULT_SIZE))
    except (TypeError, ValueError):
        return DEFAULT_SIZE


def request_log(settings: Any = None) -> RequestLog:
    """The engine's one log (made at the first call, sized from the settings)."""
    global _LOG
    if _LOG is None:
        _LOG = RequestLog(configured_size(settings) if settings is not None else DEFAULT_SIZE)
    return _LOG


def reset(size: int | None = None) -> RequestLog:
    """A new empty log (tests, and create_app: a fresh application starts with its own)."""
    global _LOG
    _LOG = RequestLog(DEFAULT_SIZE if size is None else size)
    return _LOG
