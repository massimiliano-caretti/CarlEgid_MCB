"""
The Prometheus pull endpoint of the engine (telemetry.prometheus, OFF by default; engine/core/telemetry/prometheus.py).

    GET /metrics     the turn metrics (the same as the OTLP export: turn duration, time to first token and tokens/s as
                     histograms, tool errors as a counter) and a few gauges read from memory (chat turns running and
                     waiting for a slot, image generations queued on the GPU, /v1 requests waiting for the chat turns),
                     then every model call's metrics under vLLM's names (vllm:num_requests_running, vllm:kv_cache_usage_
                     perc, vllm:prompt_tokens_total, vllm:time_to_first_token_seconds...) and CarlEgid's own under
                     carlegid: names (engine/maintenance/metrics_export.py), as text/plain; version=0.0.4. Off: 404.
                     docs/monitoring/ has a ready Prometheus configuration and Grafana dashboard

OWNER-ONLY (require_owner): a scraper on this computer, or an admin account's session token as a Bearer header from
the network; a network user or a request without an account never reads it (the network gate answers 401 first). The
scrape reads memory and the shared caches only (the GPU reading at most every 2 s, the servers' own figures at most
every 3 s, engine/maintenance/engine_probes.py; no file, no database, no model call) and runs on the event loop,
where the turns write the metrics: a consistent read without a lock.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse

from engine.api.dependencies import get_services, require_owner
from engine.core import telemetry
from engine.core.service_views import ModelAccess

router = APIRouter(tags=["health"], dependencies=[Depends(require_owner)])


def gauges(request: Request, services: ModelAccess) -> list:
    """The cheap gauges: counters already held in memory (a missing part reads 0)."""
    from engine.api.compat import gpu_admission
    from engine.core.telemetry.prometheus import Gauge

    runner = getattr(request.app.state, "chat_runner", None)
    gpu = getattr(getattr(services, "ollama", None), "gpu", None)
    running = len(runner.active_conversations()) if runner is not None else 0
    waiting = len(getattr(runner, "_slot_waiting", ()) or ()) if runner is not None else 0
    return [Gauge("carlegid_chat_turns_running", "Chat turns in progress", running),
            Gauge("carlegid_chat_turns_waiting", "Chat turns waiting for a free turn slot", waiting),
            Gauge("carlegid_gpu_generations_queued", "Image and video generations running or queued on the GPU",
                  int(getattr(gpu, "queued_generations", 0) or 0)),
            Gauge("carlegid_gpu_admission_waiters", "API requests waiting for the chat turns to free the GPU",
                  gpu_admission.waiting())]


def waiting_by_model(request: Request) -> dict[str, int]:
    """Turns waiting for a turn slot, by their model; /v1 requests waiting for the GPU under "" (no model yet)."""
    from engine.api.compat import gpu_admission

    runner = getattr(request.app.state, "chat_runner", None)
    waiting: dict[str, int] = {"": gpu_admission.waiting()}
    for row in (runner.live_turns() if hasattr(runner, "live_turns") else []):
        if row.get("waiting_slot"):
            model = str(row.get("model") or "")
            waiting[model] = waiting.get(model, 0) + 1
    return waiting


async def inference_text(request: Request, services: ModelAccess) -> str:
    """The vLLM-named and carlegid: families (engine/maintenance/metrics_export.py)."""
    from engine.llm.speeds import inference_metrics
    from engine.maintenance import engine_probes, metrics_export
    from engine.maintenance.machine_sample import shared_sampler

    state = request.app.state
    sampler, probes = shared_sampler(state), engine_probes.shared_probes(state)
    parts = await asyncio.gather(sampler.gpus(), sampler.system(), engine_probes.llama_server(services, probes),
                                 engine_probes.vllm(services, probes), engine_probes.strata(services, probes),
                                 return_exceptions=True)
    gpus, system, llama, vllm, strata = (None if isinstance(part, BaseException) else part for part in parts)
    usage: dict[str, float] = {}
    if llama and llama.get("kv_cache_usage") is not None:
        usage[llama["model"]] = llama["kv_cache_usage"]
    if vllm and (vllm.get("metrics") or {}).get("kv_cache_usage") is not None:
        usage[f"{vllm.get('model') or ''}@vllm"] = vllm["metrics"]["kv_cache_usage"]
    if strata and (strata.get("context") or {}).get("fill") is not None:
        usage[f"{strata.get('model') or ''}@strata"] = strata["context"]["fill"]
    try:
        moe = engine_probes.moe(services)
    except Exception:                                    # a placement not readable: no sample
        moe = None
    return metrics_export.render(inference_metrics.metrics(), waiting=waiting_by_model(request), kv_usage=usage,
                                 gpus=gpus, system=system, moe=moe, strata=strata)


@router.get("/metrics", response_class=PlainTextResponse,
            responses={200: {"content": {"text/plain": {}}, "description": "Prometheus text exposition 0.0.4"}})
async def metrics(request: Request, services: ModelAccess = Depends(get_services)) -> PlainTextResponse:
    if not telemetry.prometheus_enabled(services.settings):
        raise HTTPException(status_code=404)            # off: as if the route did not exist
    from engine.core.telemetry.prometheus import CONTENT_TYPE, render

    text = render(telemetry.metrics(), gauges(request, services)) + await inference_text(request, services)
    return PlainTextResponse(text, media_type=CONTENT_TYPE)


__all__ = ["router"]
