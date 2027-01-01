"""
CarlEgid's own llama-server gives its VRAM back to a model loading on Ollama (llamacpp.yield_to_ollama).

Measured: a plan-mode turn ran qwen3-coder:30b through llama-server, which kept 5.7 GB of VRAM for its idle time
(10 minutes). The next turns went back to qwen3.5:4b on Ollama, which loaded with 10% of it on the GPU and wrote at
10 tokens/s instead of 58. Ollama evicts its own idle models to load another one, but llama-server is not one of
them: it never gave the memory back.

Two points stop the server first, both only while no request of its own is running or starting
(LlamaCppBackend.reclaimable_vram_mb):
  - the memory planner, deciding the context of a load (memory_planner._yield_backend_vram): the VRAM of a
    server of ANOTHER model counts as reclaimable when the plan without it is tight;
  - every chat / generate call that goes to Ollama (OllamaClient.before_load, this module), for the calls the planner
    does not size (side calls, the compatible API): when the model is not loaded and its weights + KV cache at the
    call's context do not fit in the free VRAM (memory_planner.fit_estimate). A small call that fits beside the
    server (a title, an embedding) leaves it running. Here the server's own model gives way too: a message with a
    picture goes to Ollama, whose second copy of the same weights would load mostly on the CPU. A call with num_gpu 0
    (the CPU lane, the second opinion) loads nothing on the GPU, so nothing gives way for it.
The helper workers on the GPU (Granite-Docling, Parakeet, the saved voices...: engine/llm/residency/helper_gpu.py) give
way at the same two points, before the server: at the planner when its plan is tight (layers left on the CPU, a context
that barely holds the prompt), at a call when the model is not loaded and does not fit (measured 2026-12-22: Parakeet
held 6.2 GB of 8 and the chat model loaded 23% on the GPU). A worker in the middle of a request is never stopped; the
next request starts it again, on the CPU while the GPU has no room beside the chat model
(helper_gpu.room). Nothing is imported while no such worker has run.
Errors are logged and never stop the call.
"""

from __future__ import annotations

import logging
import sys
from functools import partial
from typing import Any

from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)


def install(services: ModelAccess) -> None:
    """The Ollama client asks before_ollama_load before every chat / generate call (attach_llamacpp_backend); the
    engine's GPU coordinator keeps the services, for the helper workers' GPU room (helper_gpu.room)."""
    services.ollama.before_load = partial(before_ollama_load, services)
    gpu = getattr(services.ollama, "gpu", None)
    if gpu is not None:
        gpu.engine_services = services


def _helpers() -> Any:
    """helper_gpu while one of its workers runs on the GPU (it is imported at a worker's first request), else None."""
    helpers = sys.modules.get("engine.llm.residency.helper_gpu")
    return helpers if helpers is not None and helpers.holding() else None


def _tight(plan: Any) -> bool:
    """Layers left on the CPU, or a context that barely holds the prompt."""
    return (plan.gpu_layers or 0) < plan.total_layers or plan.limit == "prompt"


async def planner_yield(planner: Any, model: Any, plan: Any, planned, gpu_budget: float) -> bool:
    """
    The memory planner's side (MemoryPlanner._adaptive_plan, a load about to happen): CarlEgid's own idle llama-server
    of another model holds VRAM Ollama does not see as its own and would never evict, so its share counts as
    reclaimable. When the plan without it is tight (the embedding model's room included) and the plan with it is
    better, the server is stopped first, as Ollama evicts an idle model to load another one; the helper workers on the
    GPU stop whenever the plan is tight (module docstring). True = stopped: the caller plans again from the freed VRAM.
    A plan that fits beside them changes nothing. planned: budget -> plan.
    """
    workers = _helpers() if _tight(plan) else None
    helpers = bool(workers and await workers.give_way(model.name, f"{plan.gpu_layers or 0}/{plan.total_layers} "
                                                                  "layers on the GPU beside them"))
    if helpers:
        planner._gpu_cache = None                    # the next query sees the VRAM they freed
    backend = getattr(planner, "yarn_backend", None)   # the LlamaCppBackend (attach_llamacpp_backend)
    reclaimable = getattr(backend, "reclaimable_vram_mb", None)
    held = int(reclaimable(model.name) or 0) if reclaimable is not None else 0
    if held <= 0 or not _tight(plan):
        return helpers
    freed = planned(gpu_budget + held)
    if _tight(freed) and (freed.gpu_layers or 0) <= (plan.gpu_layers or 0) and freed.num_ctx <= plan.num_ctx:
        return helpers                               # its VRAM would not help this load
    if not await backend.yield_vram(model.name, f"{plan.gpu_layers or 0}/{plan.total_layers} layers on the GPU "
                                                "beside it"):
        return helpers
    planner._gpu_cache = None                        # the next query sees the VRAM it freed
    return True


async def before_ollama_load(services: ModelAccess, model: str, options: dict | None) -> str | None:
    """The model whose llama-server was stopped for this Ollama call to `model`, None when nothing was needed."""
    if int((options or {}).get("num_gpu", -1)) == 0:
        return None                                    # a CPU-only load (num_gpu 0) takes no VRAM: nothing gives way
    if (beside := sys.modules.get("engine.llm.residency.coexistence")) is not None and beside.placed():
        await beside.before_ollama_load(services.ollama, model)     # RT-7: a reranker placed on the GPU gives way
    backend = getattr(services, "llamacpp", None)
    reclaimable = getattr(backend, "reclaimable_vram_mb", None)
    try:
        helpers = _helpers()
        if helpers is None and (reclaimable is None or reclaimable(model, to_ollama=True) <= 0):
            return None                                # the usual path: no server, or busy, or its own model
        shortfall = await _shortfall(services, model, options)
        if not shortfall:
            return None                                # loaded already, fits beside them, or not measurable
        if helpers is not None and await helpers.give_way(model, shortfall):
            shortfall = await _shortfall(services, model, options)
            if not shortfall:
                return None                            # the helpers' VRAM was enough
        if reclaimable is None or reclaimable(model, to_ollama=True) <= 0:
            return None
        return await backend.yield_vram(model, shortfall, to_ollama=True)
    except Exception as exc:                           # a help: never a reason to fail the call
        logger.debug("llama-server VRAM not checked before loading %s: %s", model, exc)
        return None


async def _shortfall(services: ModelAccess, model: str, options: dict | None) -> str:
    """Why `model`, not loaded, does not fit in the free VRAM at the call's context ("" = loaded, fits, unknown)."""
    loaded = await services.ollama.loaded_models()
    if any(model in (entry.get("name"), entry.get("model")) for entry in loaded):
        return ""                                      # already loaded: this call loads nothing
    planner = getattr(services, "memory_planner", None)
    models = getattr(services, "models", None)
    if planner is None or models is None:
        return ""
    info = await models.get(model)
    if info is None or not getattr(info, "size_bytes", None):
        return ""                                      # unknown size: nothing measurable, as before
    await planner.gpu(fresh=True)
    estimate = await planner.fit_estimate(info, int((options or {}).get("num_ctx") or 0))
    if estimate.get("fits") is not False:
        return ""                                      # fits beside them (or no GPU information)
    return f"{estimate.get('needed_mb')} MB needed, {estimate.get('available_mb')} MB free beside it"
