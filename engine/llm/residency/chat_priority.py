"""
The chat comes first on the GPU (performance.chat_gpu_priority).

Found live: a delegation ran on qwen3-coder:30b through llama-server, which then stayed in VRAM for its idle time
(10 minutes); the user's next message loaded the chat model with only 14% of it on the GPU and it wrote at 0.8
tokens/s instead of 48 -- sixteen minutes for one answer. The big model then left, but the chat model stayed split
until it was unloaded by hand.

At the start of a turn, before its model is loaded or used (engine/agents/chat/runner.py), nothing else in between:
  1. an idle llama-server of ANOTHER model (no request running for IDLE_S) is stopped: its VRAM goes to the chat;
  2. the chat model, when Ollama holds it split between GPU and CPU (residency.SPLIT_THRESHOLD) and the GPU now has
     room for the part in RAM (with RELOAD_MARGIN), is unloaded so the turn's first request loads it whole. Without
     GPU information (no nvidia-smi: Apple, AMD, CPU only) nothing is unloaded: the room cannot be measured.
A reload costs seconds and the model's cached prompt; a split model costs that much on every answer. Errors are
logged and never stop the turn.

Before both, a background GPU job holding a preemptible lease (a fine-tuning run, GpuCoordinator.preemptible) is asked
to give the VRAM back when the turn's model is not loaded whole (yield_background, mlresearch.training_yield_to_chat):
the run checkpoints and pauses, the turn waits at most the run's own wait. A model already whole in VRAM pauses
nothing: the chat requests run beside the job.
"""

from __future__ import annotations

import logging
from typing import Any

from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

IDLE_S = 60.0                  # a server unused this long is not in the middle of a delegated run's step
RELOAD_MARGIN = 1.1            # free VRAM needed: the part in RAM, plus this margin
MB = 1024 * 1024


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "performance", None), "chat_gpu_priority", True))


async def yield_background(services: ModelAccess, model_name: str) -> bool:
    """True when a background GPU job was asked to pause for this turn (and has paused or its wait ran out)."""
    ollama = getattr(services, "ollama", None)
    gpu = getattr(ollama, "gpu", None)
    ml = getattr(getattr(services, "settings", None), "mlresearch", None)
    holders = getattr(gpu, "background_holders", None)
    if not isinstance(holders, list) or not holders or not getattr(ml, "training_yield_to_chat", True):
        return False
    try:
        loaded = next((item for item in await ollama.loaded_models(max_age=0)
                       if (item.get("name") or item.get("model")) == model_name), None)
        from engine.llm.residency.residency import SPLIT_THRESHOLD
        if loaded and int(loaded.get("size_vram") or 0) >= int(loaded.get("size") or 0) * SPLIT_THRESHOLD:
            return False                             # whole in VRAM already: the job keeps running beside the chat
    except Exception as exc:                         # unknown: the turn comes first
        logger.debug("Chat first on the GPU: the loaded models are not readable: %s", exc)
    logger.info("Chat first on the GPU: %s asked to give the VRAM back for %s", ", ".join(holders), model_name)
    await gpu.preempt_background(f"a chat turn needs the VRAM for {model_name}")
    return True


async def make_room(services: ModelAccess, model_name: str, gpu_probe=None) -> list[str]:
    """What was done for the chat model ("stopped X", "reloaded Y"); [] when nothing was needed."""
    if not enabled(getattr(services, "settings", None)) or not model_name:
        return []
    done: list[str] = []
    llamacpp = getattr(services, "llamacpp", None)
    try:
        if llamacpp is not None and hasattr(llamacpp, "yield_to_chat"):
            stopped = await llamacpp.yield_to_chat(model_name, IDLE_S)
            if stopped:
                logger.info("Chat first on the GPU: the idle llama-server of %s was stopped for %s", stopped, model_name)
                done.append(f"stopped {stopped}")
        if llamacpp is not None and llamacpp.handles(model_name):
            return done                              # served by llama-server: its own planner sizes it
        ollama = getattr(services, "ollama", None)
        if ollama is None:
            return done
        loaded = next((item for item in await ollama.loaded_models(max_age=0)
                       if (item.get("name") or item.get("model")) == model_name), None)
        if loaded is None:
            return done
        from engine.llm.residency.residency import SPLIT_THRESHOLD
        size, in_vram = int(loaded.get("size") or 0), int(loaded.get("size_vram") or 0)
        if not size or in_vram >= size * SPLIT_THRESHOLD:
            return done
        if gpu_probe is None:
            from engine.llm.residency.gpu_memory import query_gpu_memory as gpu_probe
        gpu = await gpu_probe()
        if not gpu.available or gpu.free_mb * MB < (size - in_vram) * RELOAD_MARGIN:
            return done
        await ollama.unload_model(model_name)
        logger.info("Chat first on the GPU: %s was split (%d%% in VRAM) and the GPU has room now: it reloads whole",
                    model_name, round(100 * in_vram / size))
        done.append(f"reloaded {model_name}")
    except Exception as exc:                         # a help: never a reason to fail the turn
        logger.debug("Chat first on the GPU: not checked: %s", exc)
    return done
