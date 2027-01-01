"""
The chat comes first on the GPU (performance.chat_gpu_priority).

Measured: a delegation ran on qwen3-coder:30b through llama-server, which then stayed in VRAM for its idle time
(10 minutes); the user's next message loaded the chat model with only 14% of it on the GPU and it wrote at 0.8
tokens/s instead of 48 -- sixteen minutes for one answer. The big model then left, but the chat model stayed split
until it was unloaded by hand.

At the start of a turn, before its model is loaded or used (engine/agents/chat/runner.py), nothing else in between:
  1. an idle llama-server of ANOTHER model (no request running for IDLE_S) is stopped: its VRAM goes to the chat;
     so are the helper workers on the GPU (Granite-Docling, Parakeet, the saved-voice workers, the local reranker,
     pyannote: engine/llm/residency/helper_gpu.py), however recently used, when the chat model is not whole in VRAM
     (not loaded, or split): a page, a transcription or a sentence in progress is never touched, and nothing is
     imported or asked while no such worker runs on the GPU (measured 2026-12-22: Parakeet, used a moment before, kept
     6.2 GB and the chat model ran 23% on the GPU);
  2. the chat model, when Ollama holds it split between GPU and CPU (residency.SPLIT_THRESHOLD) and the GPU now has
     room for the part in RAM (with RELOAD_MARGIN), is unloaded so the turn's first request loads it whole. Without
     GPU information (no nvidia-smi: Apple, AMD, CPU only) nothing is unloaded: the room cannot be measured.
     A model served by CarlEgid's llama-server with layers left on the CPU restarts whole in the same case, its cached
     prompt carried across (engine/llm/backends/llamacpp/gpu_regrow.py; measured 2026-12-28: half the speed).
A reload costs seconds and the model's cached prompt; a split model costs that much on every answer. Errors are
logged and never stop the turn.

Before both, a background GPU job holding a preemptible lease (a fine-tuning run, GpuCoordinator.preemptible) is asked
to give the VRAM back when the turn's model is not loaded whole (yield_background, mlresearch.training_yield_to_chat):
the run checkpoints and pauses, the turn waits at most the run's own wait. A model already whole in VRAM pauses
nothing: the chat requests run beside the job. With several GPUs (FEAT-17) the leases name the GPUs of their jobs:
a model not loaded at all that fits whole on a GPU no job uses pauses nothing either (Ollama puts it on the GPU with
the most free memory); one GPU, or GPUs not named, as before.
"""

from __future__ import annotations

import logging
import sys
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
        if loaded is None and await _room_beside(services, gpu, model_name):
            return False                             # another GPU, free of jobs, takes the model whole
    except Exception as exc:                         # unknown: the turn comes first
        logger.debug("Chat first on the GPU: the loaded models are not readable: %s", exc)
    logger.info("Chat first on the GPU: %s asked to give the VRAM back for %s", ", ".join(holders), model_name)
    await gpu.preempt_background(f"a chat turn needs the VRAM for {model_name}")
    return True


async def _room_beside(services: ModelAccess, gpu: Any, model_name: str, device_probe=None) -> bool:
    """FEAT-17: a GPU no background job uses has room for the whole model loaded (the fine-tuning admission's
    estimate, lease_keeper.chat_room_mb: size x LOAD_OVERHEAD_RATIO + LOAD_OVERHEAD_MB). False with one GPU, with
    jobs whose GPUs are not named, or when the model's size or the GPUs cannot be read."""
    leased = gpu.leased_devices() if hasattr(gpu, "leased_devices") else None
    if not leased:
        return False
    info = await services.models.get(model_name) if getattr(services, "models", None) is not None else None
    size = int(getattr(info, "size_bytes", 0) or 0)
    if not size:
        return False
    from engine.llm.residency.residency import LOAD_OVERHEAD_MB, LOAD_OVERHEAD_RATIO

    need_mb = size * LOAD_OVERHEAD_RATIO / MB + LOAD_OVERHEAD_MB
    if device_probe is None:
        from engine.llm.residency.gpu_memory import query_gpu_devices as device_probe
    free = [device for device in await device_probe() if device.index not in leased and device.free_mb >= need_mb]
    if free:
        logger.info("Chat first on the GPU: %s fits whole on GPU %d (%d MB free), the background job goes on",
                    model_name, free[0].index, free[0].free_mb)
    return bool(free)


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
        done += await _helpers_out(services, model_name)
        if llamacpp is not None and llamacpp.handles(model_name):
            # served by llama-server: its own planner sizes it, once, at its start; layers left on the CPU by what held
            # the GPU then come back now that there is room (engine/llm/backends/llamacpp/gpu_regrow.py)
            grown = await llamacpp.regrow(model_name) if hasattr(llamacpp, "regrow") else None
            if grown:
                logger.info("Chat first on the GPU: %s restarted whole (%s)", model_name, grown)
                done.append(f"restarted {model_name}")
            return done
        ollama = getattr(services, "ollama", None)
        if ollama is None:
            return done
        entries = await ollama.loaded_models(max_age=0)
        loaded = next((item for item in entries if (item.get("name") or item.get("model")) == model_name), None)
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
        runtime = getattr(getattr(ollama, "gpu", None), "__dict__", {}).get("runtime")   # RT-2 coordinator (None: off)
        problem = runtime.movable(model_name, entries) if runtime is not None else ""
        if problem:                                  # another program's copy, or answering now: never cut
            logger.info("Chat first on the GPU: %s not reloaded (%s)", model_name, problem)
            return done
        await ollama.unload_model(model_name)
        logger.info("Chat first on the GPU: %s was split (%d%% in VRAM) and the GPU has room now: it reloads whole",
                    model_name, round(100 * in_vram / size))
        done.append(f"reloaded {model_name}")
    except Exception as exc:                         # a help: never a reason to fail the turn
        logger.debug("Chat first on the GPU: not checked: %s", exc)
    return done


async def _helpers_out(services: ModelAccess, model_name: str) -> list[str]:
    """Step 1, the helper workers on the GPU: stopped when the chat model is not whole in VRAM (between requests)."""
    helpers = sys.modules.get("engine.llm.residency.helper_gpu")      # imported at a helper worker's first request
    if helpers is None or not helpers.holding():
        return []
    ollama = getattr(services, "ollama", None)
    if ollama is not None:
        loaded = next((item for item in await ollama.loaded_models(max_age=0)
                       if (item.get("name") or item.get("model")) == model_name), None)
        from engine.llm.residency.residency import SPLIT_THRESHOLD
        if loaded and int(loaded.get("size_vram") or 0) >= int(loaded.get("size") or 0) * SPLIT_THRESHOLD:
            return []                                # whole in VRAM already: the workers stay
    stopped = await helpers.release_idle(0.0)
    if stopped:
        logger.info("Chat first on the GPU: %s stopped for %s", ", ".join(stopped), model_name)
    return [f"stopped {name}" for name in stopped]
