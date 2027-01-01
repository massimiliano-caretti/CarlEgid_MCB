"""
Ollama gives the GPU back before CarlEgid starts colibrì / vLLM / Strata (lifecycle._free_gpu): confirmed, never
assumed (RT-1). Found by the owner's study: Ollama answered an unload and kept reporting ~4 GB on the card, and after
20 s colibrì started anyway (partial offload, a crawl); an unload that raised started the new server at once (two
models on the GPU).

  - CarlEgid's own models (ollama_owners.py) are asked to unload (keep_alive 0); an error does not count as done;
  - Ollama's own report (/api/ps, asked again) must show no model holding GPU memory any more, AND, where the GPU can
    be measured (nvidia-smi), the free VRAM must have grown by what those models held (less a margin: a runner Ollama
    no longer lists may still be exiting);
  - both within UNLOAD_WAIT_S; otherwise the answer says what is still held and the caller starts nothing (the turn
    goes on with Ollama, the reason in its status), never a start beside models still on the card.

The free VRAM is compared with what Ollama released, not with the next model's own need: colibrì, vLLM and Strata
size their own GPU use (offload, KV pool) and CarlEgid does not know it before they start (RT-2).
"""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

MB = 1024 * 1024
UNLOAD_WAIT_S = 20.0                   # Ollama frees the VRAM shortly after keep_alive 0
POLL_S = 0.5
MARGIN_MB, MARGIN_SHARE = 512, 0.1     # what may still be settling when Ollama's report is already clean

Gpu = Callable[[], Awaitable[Any]]     # -> GpuMemory (available, free_mb)


async def measured() -> Any:
    """The GPU's memory as nvidia-smi reports it (engine/llm/residency/gpu_memory.py, imported at the first use)."""
    from engine.llm.residency.gpu_memory import query_gpu_memory

    return await query_gpu_memory()


def _name(entry: dict) -> str:
    return str(entry.get("name") or entry.get("model") or "")


def on_gpu(entries: list[dict] | None) -> list[dict]:
    return [entry for entry in entries or [] if int(entry.get("size_vram") or 0) > 0]


async def _free_mb(gpu: Gpu | None) -> int | None:
    if gpu is None:
        return None
    try:
        found = await gpu()
    except Exception as exc:                       # not measurable: Ollama's report alone decides
        logger.debug("Free VRAM not measured: %s", exc)
        return None
    return int(found.free_mb) if getattr(found, "available", False) else None


async def release(ollama: Any, own: list[str], before: list[dict], *, gpu: Gpu | None, sleep: Callable,
                  clock: Callable) -> str:
    """CarlEgid's own models `own` unloaded and Ollama's GPU memory confirmed free ("") or why not. `before`: the
    /api/ps entries read just before (what they hold on the GPU)."""
    free_before = await _free_mb(gpu) if on_gpu(before) else None
    if free_before is not None:                # read after the measure: a model leaving meanwhile never counts twice
        try:
            before = await ollama.loaded_models(max_age=0)
        except Exception as exc:
            logger.debug("Ollama's models not read again: %s", exc)
    leaving_mb = sum(int(entry.get("size_vram") or 0) for entry in on_gpu(before)) // MB
    errors: list[str] = []
    for name in own:
        try:
            await ollama.unload_model(name)
        except Exception as exc:                   # not done: Ollama's next report decides
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
    deadline, still, problem = clock() + UNLOAD_WAIT_S, [], ""
    while True:
        try:
            still, problem = [_name(entry) for entry in on_gpu(await ollama.loaded_models(max_age=0))], ""
        except Exception as exc:
            still, problem = [], f"Ollama did not report its models ({type(exc).__name__}: {exc})"
        if not still and not problem:
            free = await _free_mb(gpu) if free_before is not None else None
            wanted = free_before + leaving_mb - max(MARGIN_MB, int(leaving_mb * MARGIN_SHARE)) \
                if free_before is not None else 0
            if free is None or free >= wanted:
                return ""
            problem = f"the GPU has {free} MB free, {wanted} MB expected once Ollama's models left"
        if clock() >= deadline:
            break
        await sleep(POLL_S)
    held = f"Ollama still holds {', '.join(still)} on the GPU" if still else problem
    failed = f" (the unload failed: {errors[0]})" if errors else ""
    logger.warning("GPU not given back by Ollama after %.0f s: %s%s", UNLOAD_WAIT_S, held, failed)
    return f"{held} after {UNLOAD_WAIT_S:.0f} s{failed}"


__all__ = ["MARGIN_MB", "UNLOAD_WAIT_S", "measured", "on_gpu", "release"]
