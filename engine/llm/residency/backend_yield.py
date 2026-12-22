"""
CarlEgid's own llama-server gives its VRAM back to a model loading on Ollama (llamacpp.yield_to_ollama).

Found live: a plan-mode turn ran qwen3-coder:30b through llama-server, which kept 5.7 GB of VRAM for its idle time
(10 minutes). The next turns went back to qwen3.5:4b on Ollama, which loaded with 10% of it on the GPU and wrote at
10 tokens/s instead of 58. Ollama evicts its own idle models to load another one, but llama-server is not one of
them: it never gave the memory back.

Two points stop the server first, both only when it serves ANOTHER model and no request of its own is running or
starting (LlamaCppBackend.reclaimable_vram_mb):
  - the memory planner, deciding the context of a load (memory_planner._yield_backend_vram): the server's VRAM counts
    as reclaimable when the plan without it is tight;
  - every chat / generate call that goes to Ollama (OllamaClient.before_load, this module), for the calls the planner
    does not size (side calls, the compatible API): when the model is not loaded and its weights + KV cache at the
    call's context do not fit in the free VRAM (memory_planner.fit_estimate). A small call that fits beside the
    server (a title, an embedding) leaves it running. A call with num_gpu 0 (the CPU lane, the second opinion) loads
    nothing on the GPU, so nothing gives way for it.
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
    """The Ollama client asks before_ollama_load before every chat / generate call (attach_llamacpp_backend)."""
    services.ollama.before_load = partial(before_ollama_load, services)


def _tight(plan: Any) -> bool:
    """Layers left on the CPU, or a context that barely holds the prompt."""
    return (plan.gpu_layers or 0) < plan.total_layers or plan.limit == "prompt"


async def planner_yield(planner: Any, model: Any, plan: Any, planned, gpu_budget: float) -> bool:
    """
    The memory planner's side (MemoryPlanner._adaptive_plan, a load about to happen): CarlEgid's own idle llama-server
    of another model holds VRAM Ollama does not see as its own and would never evict, so its share counts as
    reclaimable. When the plan without it is tight (the embedding model's room included) and the plan with it is
    better, the server is stopped first, as Ollama evicts an idle model to load another one. True = stopped: the caller
    plans again from the freed VRAM. A plan that fits beside the server changes nothing. planned: budget -> plan.
    """
    backend = planner.yarn_backend                   # the LlamaCppBackend (attach_llamacpp_backend)
    reclaimable = getattr(backend, "reclaimable_vram_mb", None)
    held = int(reclaimable(model.name) or 0) if reclaimable is not None else 0
    if held <= 0 or not _tight(plan):
        return False
    freed = planned(gpu_budget + held)
    if _tight(freed) and (freed.gpu_layers or 0) <= (plan.gpu_layers or 0) and freed.num_ctx <= plan.num_ctx:
        return False                                 # its VRAM would not help this load
    if not await backend.yield_vram(model.name, f"{plan.gpu_layers or 0}/{plan.total_layers} layers on the GPU "
                                                "beside it"):
        return False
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
        if reclaimable is None or reclaimable(model) <= 0:
            return None                                # the usual path: no server, or busy, or its own model
        ollama = services.ollama
        loaded = await ollama.loaded_models()
        if any(model in (entry.get("name"), entry.get("model")) for entry in loaded):
            return None                                # already loaded: this call loads nothing
        planner = getattr(services, "memory_planner", None)
        models = getattr(services, "models", None)
        if planner is None or models is None:
            return None
        info = await models.get(model)
        if info is None or not getattr(info, "size_bytes", None):
            return None                                # unknown size: nothing measurable, as before
        await planner.gpu(fresh=True)
        context = int((options or {}).get("num_ctx") or 0)
        estimate = await planner.fit_estimate(info, context)
        if estimate.get("fits") is not False:
            return None                                # fits beside the server (or no GPU information)
        return await backend.yield_vram(model, f"{estimate.get('needed_mb')} MB needed, "
                                               f"{estimate.get('available_mb')} MB free beside it")
    except Exception as exc:                           # a help: never a reason to fail the call
        logger.debug("llama-server VRAM not checked before loading %s: %s", model, exc)
        return None
