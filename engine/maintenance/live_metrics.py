"""
The live metrics page's one answer (GET /api/system/metrics-live, owner only; interface/js/components/metrics_page.js
polls it while it is shown): everything `carlegid monitor` reads (live_monitor.py) plus the inference metrics of
every model call (engine/llm/speeds/inference_metrics.py) and what the inference servers say about themselves
(engine_probes.py). Read only: nothing here starts, loads, unloads or writes anything.

  monitor      live_monitor.snapshot: the GPUs and who holds them, the resident models (CarlEgid's and other
               programs'), CPU and RAM, CarlEgid's processes, the running turns with their context fill, the jobs
  inference    live tokens/s, the calls running and waiting (turn slots, /v1 requests held for the GPU), totals and
               success / failure, prefix-cache queries and hits, drafted / accepted per drafter with the speed it
               bought, the TTFT / ITL / e2e / queue / prefill / decode / load histograms, the newest calls
  servers      llama-server (/slots: KV cache per slot; /metrics), vLLM's /metrics, Strata's /metrics
  moe          the running llama-server's experts per layer, GPU or RAM
  saved        the drafters' acceptance and speed per request kind saved across restarts (speeds/speculation.py)
  api_monitor  whether the /v1 request log runs; no body is ever kept (the API monitor keeps none to show)

A part that cannot be read is None (the page shows "unknown"), never a made-up number. The cost of a refresh is the
monitor's (shared caches) plus a few hundred microseconds: the servers are asked at most every PROBE_EVERY_S, in the
background (engine_probes.ProbeCache).
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any

from engine.llm.speeds import inference_metrics
from engine.maintenance import engine_probes, live_monitor

if TYPE_CHECKING:
    from engine.core.service_views import EngineReadiness
    from engine.maintenance.machine_sample import MachineSampler

logger = logging.getLogger(__name__)


async def snapshot(services: "EngineReadiness", runner: Any, sampler: "MachineSampler",
                   probes: engine_probes.ProbeCache, *, requests: int = 50, api_log: Any = None,
                   gpu_waiters: int = 0) -> dict[str, Any]:
    """The page's answer (see the module docstring)."""
    started = time.perf_counter()
    log_state = {"enabled": bool(getattr(api_log, "enabled", False)), "total": int(getattr(api_log, "total", 0) or 0),
                 "records": []}
    parts = await asyncio.gather(live_monitor.snapshot(services, runner, log_state, sampler),
                                 engine_probes.llama_server(services, probes), engine_probes.vllm(services, probes),
                                 engine_probes.strata(services, probes), return_exceptions=True)
    for failed in (part for part in parts if isinstance(part, BaseException)):
        logger.warning("Live metrics: a part was not read: %r", failed)
    monitor, llama, vllm, strata = (None if isinstance(part, BaseException) else part for part in parts)
    store = inference_metrics.metrics()
    inference = store.snapshot(requests)
    turns = (monitor or {}).get("turns") or {}
    inference["waiting"] = {"turn_slots": turns.get("waiting"), "gpu_admission": gpu_waiters,
                            "total": (turns.get("waiting") or 0) + gpu_waiters}
    return {"version": (monitor or {}).get("version"), "time": round(time.time(), 3), "monitor": monitor,
            "inference": inference, "servers": {"llama_server": llama, "vllm": vllm, "strata": strata},
            "moe": _safe(engine_probes.moe, services), "saved": _safe(_saved_drafters, services),
            "api_monitor": {"enabled": log_state["enabled"], "total": log_state["total"], "keeps_bodies": False},
            "cost_ms": round((time.perf_counter() - started) * 1000, 2)}


def _safe(part: Any, *args: Any) -> Any:
    try:
        return part(*args)
    except Exception as exc:
        logger.warning("Live metrics: %s not read: %r", getattr(part, "__name__", "part"), exc)
        return None


def _saved_drafters(services: "EngineReadiness") -> list[dict[str, Any]] | None:
    """speeds/speculation.py's saved totals, one row per model and kind/mode (None: nothing saved yet)."""
    from pathlib import Path

    from engine.llm.speeds.speculation import FILE_NAME, stats_at

    data_dir = getattr(getattr(services.settings, "paths", None), "data_dir", None)
    if not data_dir or not (Path(data_dir) / FILE_NAME).exists():
        return None
    rows = []
    for key, cells in stats_at(data_dir).summary().items():
        model = key.split("|", 1)[0]
        for cell, totals in sorted(cells.items()):
            kind, _, mode = cell.partition("/")
            rows.append({"model": model, "kind": kind, "drafter": mode, **totals})
    return rows


__all__ = ["snapshot"]
