"""
The runtimes' states and declared capabilities (RT-2, the runtime coordinator: coordinator.py; engines.
runtime_coordinator, off by default). One state machine for every runtime that holds GPU memory for CarlEgid: the
chat engines (Ollama, llama.cpp, colibrì, vLLM, Strata) and the secondary GPU workers (the embedding model, the
reranker's llama-server, the subtitle and document helpers, background jobs).

  STOPPED     no process, or no model of CarlEgid's on the GPU
  STARTING    CarlEgid launched its process, GET /health does not answer yet
  LOADING     it answers, its model is not ready (a cold start, a Strata loading at its next request)
  READY       serving, no request running
  BUSY        at least one request running (counted per runtime: RuntimeCoordinator.request)
  DRAINING    asked to give the GPU back, waiting for its running requests to end (never cut)
  SUSPENDED   the process runs and holds no GPU memory (a Strata that unloaded its model, a paused background job)
  UNLOADING   its model is leaving the GPU (Ollama's keep_alive 0, Strata's POST /unload), not confirmed yet
  FAILED      a start, a stop or a release failed (the reason is kept)
  RECOVERING  the previous plan is being restored after the new engine failed before serving
  UNKNOWN     not observed yet, or another program's (never moved)

A move the table does not allow is refused and logged (the state stays): a transition that should not happen never
hides behind a plausible state. observe() sets what was measured (a health check, a process found gone), whatever the
state was: facts win over the machine.

Capabilities say what CarlEgid may ask of a runtime, never more:
  suspend   keep the process, give all its GPU memory back (Strata's POST /unload, a background job's pause)
  resume    serve again after a suspend or unload by itself (its next request loads the model)
  unload    a model leaves the GPU while the runtime keeps running (Ollama keep_alive 0, Strata's POST /unload)
  stop      CarlEgid may end the process (only one it started itself: lifecycle.py, the llama.cpp backend)
  offload   it runs with part of the model off the GPU, so a smaller free VRAM than its whole need still serves
            (vLLM does not: it needs gpu_memory_utilization x the card free, or it fails to start)
"""

from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from engine.llm.engines import COLIBRI, LLAMACPP, OLLAMA, STRATA, VLLM

logger = logging.getLogger(__name__)

STOPPED, STARTING, LOADING, READY, BUSY = "stopped", "starting", "loading", "ready", "busy"
DRAINING, SUSPENDED, UNLOADING, FAILED, RECOVERING, UNKNOWN = ("draining", "suspended", "unloading", "failed",
                                                              "recovering", "unknown")
STATES = (STOPPED, STARTING, LOADING, READY, BUSY, DRAINING, SUSPENDED, UNLOADING, FAILED, RECOVERING, UNKNOWN)

# the secondary GPU workers (their names as the coordinator counts them)
EMBEDDING, RERANK, HELPERS, BACKGROUND = "embedding", "rerank", "helpers", "background"

ALLOWED: dict[str, frozenset[str]] = {
    STOPPED: frozenset({STARTING, LOADING, READY, BUSY, FAILED, RECOVERING}),   # Ollama / llama.cpp load on demand
    STARTING: frozenset({LOADING, READY, FAILED, STOPPED}),
    LOADING: frozenset({READY, BUSY, FAILED, STOPPED, DRAINING, UNLOADING}),
    READY: frozenset({BUSY, DRAINING, UNLOADING, SUSPENDED, STOPPED, FAILED, LOADING}),
    BUSY: frozenset({READY, DRAINING, FAILED}),
    DRAINING: frozenset({READY, BUSY, UNLOADING, SUSPENDED, STOPPED, FAILED}),
    SUSPENDED: frozenset({LOADING, READY, BUSY, STOPPED, STARTING, FAILED, RECOVERING}),
    UNLOADING: frozenset({SUSPENDED, STOPPED, READY, BUSY, FAILED}),
    FAILED: frozenset({STOPPED, STARTING, RECOVERING, READY, SUSPENDED}),
    RECOVERING: frozenset({STARTING, LOADING, READY, FAILED, STOPPED}),
    UNKNOWN: frozenset(STATES),
}


@dataclass(frozen=True)
class Capabilities:
    suspend: bool = False
    resume: bool = False
    unload: bool = False
    stop: bool = False
    offload: bool = True

    def to_dict(self) -> dict[str, bool]:
        return {"suspend": self.suspend, "resume": self.resume, "unload": self.unload, "stop": self.stop,
                "offload": self.offload}


CAPABILITIES: dict[str, Capabilities] = {
    OLLAMA: Capabilities(resume=True, unload=True),                  # the daemon is never stopped by the coordinator
    LLAMACPP: Capabilities(resume=True, stop=True),                  # CarlEgid's llama-server, started again on demand
    COLIBRI: Capabilities(stop=True),
    VLLM: Capabilities(stop=True, offload=False),
    STRATA: Capabilities(suspend=True, resume=True, unload=True, stop=True),
    EMBEDDING: Capabilities(resume=True, unload=True),               # an embedding model of Ollama's
    RERANK: Capabilities(resume=True, stop=True),                    # the reranker's llama-server
    HELPERS: Capabilities(resume=True, stop=True),                   # Granite-Docling, Parakeet (helper_gpu.py)
    BACKGROUND: Capabilities(suspend=True, resume=True),             # a preemptible lease (fine-tuning)
}


def capabilities(runtime: str) -> Capabilities:
    return CAPABILITIES.get(runtime, Capabilities())


@dataclass
class RuntimeRecord:
    runtime: str
    state: str = UNKNOWN
    model: str = ""
    since: float = 0.0
    reason: str = ""
    history: deque = field(default_factory=lambda: deque(maxlen=12))   # (time, from, to, reason)

    def to_dict(self) -> dict[str, Any]:
        return {"state": self.state, "model": self.model, "since": self.since, "reason": self.reason,
                "capabilities": capabilities(self.runtime).to_dict(),
                "history": [{"at": at, "from": old, "to": new, "reason": why} for at, old, new, why in self.history]}


class StateMachine:
    """The state of each runtime (one record per name), moved only along ALLOWED, observed from facts."""

    def __init__(self, clock=time.time):
        self._clock = clock
        self.records: dict[str, RuntimeRecord] = {}
        self.refused: list[tuple[str, str, str]] = []          # (runtime, from, to): moves the table does not allow

    def record(self, runtime: str) -> RuntimeRecord:
        found = self.records.get(runtime)
        if found is None:
            found = self.records[runtime] = RuntimeRecord(runtime, since=self._clock())
        return found

    def state(self, runtime: str) -> str:
        found = self.records.get(runtime)
        return found.state if found is not None else UNKNOWN

    def move(self, runtime: str, to: str, reason: str = "", model: str | None = None) -> bool:
        """`runtime` goes to `to` when the table allows it (True); a refused move is logged and kept in `refused`."""
        record = self.record(runtime)
        if to == record.state:
            if model is not None:
                record.model = model
            if reason:
                record.reason = reason
            return True
        if to not in ALLOWED.get(record.state, frozenset()):
            logger.warning("Runtime %s: %s -> %s refused (%s)", runtime, record.state, to, reason or "no reason")
            self.refused.append((runtime, record.state, to))
            return False
        self._set(record, to, reason, model)
        return True

    def observe(self, runtime: str, to: str, reason: str = "", model: str | None = None) -> None:
        """What was measured, whatever the state was (a process found gone, a health check answered)."""
        record = self.record(runtime)
        if to != record.state:
            self._set(record, to, reason, model)
        elif model is not None:
            record.model = model

    def _set(self, record: RuntimeRecord, to: str, reason: str, model: str | None) -> None:
        now = self._clock()
        record.history.append((now, record.state, to, reason))
        record.state, record.since, record.reason = to, now, reason
        if model is not None:
            record.model = model

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {name: record.to_dict() for name, record in sorted(self.records.items())}


__all__ = ["ALLOWED", "BACKGROUND", "BUSY", "CAPABILITIES", "Capabilities", "DRAINING", "EMBEDDING", "FAILED",
           "HELPERS", "LOADING", "READY", "RECOVERING", "RERANK", "RuntimeRecord", "STARTING", "STATES", "STOPPED",
           "SUSPENDED", "StateMachine", "UNKNOWN", "UNLOADING", "capabilities"]
