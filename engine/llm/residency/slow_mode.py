"""
Slow-mode detection: a model writing far below its own usual speed on this machine.

The traces showed the same 4B model writing at 2.6 to 68.6 tokens/s, with daily medians from 3.5 to 20.7: part of the
model spilled to the CPU (a context planned while other programs held VRAM, the embedding model loaded beside it) or
other programs computing on the GPU. Nothing told the user, and nothing changed until a restart.

After every model call of the agent loop (engine/agents/loop/model_call.py):
  1. the call's generation speed (eval_count / eval_duration, calls that wrote at least MIN_EVAL_TOKENS) is compared
     with the 90th percentile of the model's own recent speeds on this machine (the last RECENT_KEPT calls, kept per
     model + machine in data/strategy_speeds.json next to the other measured speeds; no fixed speed anywhere);
  2. below performance.slow_mode_ratio of it (0.4 by default; 0 = off), once MIN_SAMPLES calls were measured, it is a
     slow mode: logged with a diagnosis (share of the model in GPU memory, other programs on the GPU:
     engine/llm/residency/contention.py), written in the turn trace ("slow_mode"), and, unless the whole model is in GPU
     memory, the memory planner decides the model's context again ONCE per session at the start of the next turn
     (planner_calibration.replan_after_slow_mode: from the free VRAM of that moment, never larger; never inside a turn,
     the prompt-cache contract). A model 100% in GPU memory is slow because of something else (another program
     computing on the GPU, heat): a smaller context cannot make it faster, and the reload would only lose the chat's
     cached prompt (the owner's 2026-10-23 evening: 4 such re-plans, each a new num_ctx and a whole re-read). When the model is
     split between GPU and CPU and the embedding model sits in VRAM beside it, the embedding model is unloaded (it
     comes back on the CPU while the VRAM is tight: performance.embedding_device, ollama_client.py). When
     CarlEgid's own llama-server of another model holds GPU memory (contention.py does not report CarlEgid's own
     programs), the diagnosis names it, and an idle one is stopped while the model is split (llamacpp.yield_to_ollama,
     backend_yield.py), so the re-planned load gets its VRAM; so do the helper workers on the GPU (Granite-Docling,
     Parakeet, the saved voices...: helper_gpu.py) that are not in the middle of a request;
  3. a short note tells the user, once per turn and model; other programs that keep the processor busy are named too
     (cpu_load.py).
Every call joins the recent speeds, the slow ones too: the 90th percentile ignores a passing slow mode, while a lasting
change of the machine becomes its new normal after about RECENT_KEPT calls.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from dataclasses import dataclass
from typing import Any

from engine.core.i18n import msg
from engine.llm.context.turn_context_pin import percentile
from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

RECENT_KEPT = 50          # recent generation speeds kept per model + machine
MIN_SAMPLES = 10          # calls measured before a call can be judged slow
MIN_EVAL_TOKENS = 32      # shorter answers say little about the generation speed
PERCENTILE = 0.9


@dataclass
class SlowCall:
    model: str
    speed: float          # tokens/s of this call
    usual: float          # 90th percentile of the model's recent speeds
    ratio: float          # the configured threshold


def ratio_of(settings: Any) -> float:
    try:
        return max(0.0, float(getattr(getattr(settings, "performance", None), "slow_mode_ratio", 0.4) or 0))
    except (TypeError, ValueError):
        return 0.0


def judge(recent: list[float], speed: float, ratio: float) -> float | None:
    """The usual speed (p90) when `speed` is below `ratio` of it, else None (also with too few samples)."""
    if ratio <= 0 or len(recent) < MIN_SAMPLES:
        return None
    usual = percentile(recent, PERCENTILE)
    if not usual or speed >= ratio * usual:
        return None
    return usual


async def observe_call(services: ModelAccess, model: str, eval_tokens: int, eval_s: float) -> SlowCall | None:
    """Records the call's generation speed and returns a SlowCall when it is a slow mode. Never raises."""
    try:
        ratio = ratio_of(getattr(services, "settings", None))
        if ratio <= 0 or eval_tokens < MIN_EVAL_TOKENS or eval_s <= 0:
            return None
        from engine.llm.speeds.machine import current_machine
        from engine.llm.speeds.store import store_for

        store = store_for(services)
        machine = await current_machine(services)
        speed = eval_tokens / eval_s
        usual = judge(store.recent_gen_speeds(model, machine), speed, ratio)
        store.add_gen_speed(model, machine, speed, RECENT_KEPT)
        if usual is None:
            return None
        return SlowCall(model=model, speed=speed, usual=usual, ratio=ratio)
    except Exception as exc:                      # a measurement: never breaks a call
        logger.debug("Slow-mode check skipped: %s", exc)
        return None


def _note(slow: SlowCall, diagnosis: Any, replanned: bool, holder: tuple[str, int, bool] | None = None,
          cpu: Any = None) -> str:
    params = dict(model=slow.model, speed=f"{slow.speed:.1f}", usual=f"{slow.usual:.1f}")
    percent = getattr(diagnosis, "vram_percent", None)
    if percent is not None and percent < 100:
        text = msg("{model} is writing slowly ({speed} tokens/s; usually {usual} here): only {percent}% of the model "
                   "is in GPU memory, the rest runs on the CPU.", percent=percent, **params)
    elif getattr(diagnosis, "programs", None):
        from engine.llm.residency.contention import describe_programs
        text = msg("{model} is writing slowly ({speed} tokens/s; usually {usual} here). Other programs are using the "
                   "GPU: {programs}.", programs=describe_programs(diagnosis), **params)
    else:
        text = msg("{model} is writing slowly ({speed} tokens/s; usually {usual} here).", **params)
    if holder is not None:
        name, held, stopped = holder
        own = (msg("CarlEgid's own llama-server ({holder}) held {held} MB of GPU memory: it was stopped.",
                   holder=name, held=held) if stopped else
               msg("CarlEgid's own llama-server ({holder}) holds {held} MB of GPU memory.", holder=name, held=held))
        text = f"{text} {own}"
    if cpu is not None:
        from engine.llm.residency.cpu_load import names
        busy = msg("Other programs keep {busy} of the {cores} processor cores busy: {programs}.",
                   busy=round(cpu.busy), cores=cpu.cores, programs=names(cpu))
        text = f"{text} {busy}"
    if replanned:
        text = f"{text} {msg('Its GPU memory will be planned again at the start of the next turn.')}"
    return text


async def _free_embedding_vram(services: ModelAccess, model: str) -> None:
    """The chat model is split: an embedding model in VRAM beside it is unloaded (it comes back on the CPU)."""
    device = str(getattr(getattr(services.settings, "performance", None), "embedding_device", "auto") or "auto")
    if device.lower() == "gpu":
        return
    from engine.llm.residency.residency import EMBEDDING_HINTS
    ollama = services.ollama
    runtime = getattr(getattr(ollama, "gpu", None), "__dict__", {}).get("runtime")   # RT-2 coordinator (None: off)
    entries = await ollama.loaded_models(max_age=0)
    for entry in entries:
        name = str(entry.get("name") or entry.get("model") or "")
        if name and name != model and (entry.get("size_vram") or 0) > 0 \
                and any(hint in name.lower() for hint in EMBEDDING_HINTS):
            problem = runtime.movable(name, entries) if runtime is not None else ""
            if problem:                              # another program's, or in use now: left where it is
                logger.info("Slow mode of %s: embedding model %s left on the GPU (%s)", model, name, problem)
                continue
            logger.info("Slow mode of %s: embedding model %s unloaded from the GPU", model, name)
            await ollama.unload_model(name)


async def _own_server_holder(services: ModelAccess, model: str, split: bool) -> tuple[str, int, bool] | None:
    """
    (model, MB, stopped) of CarlEgid's own llama-server when it serves another model and holds VRAM; an idle one is
    stopped while `model` is split (llamacpp.yield_to_ollama). None = it holds nothing.
    """
    backend = getattr(services, "llamacpp", None)
    holder = backend.gpu_holder() if backend is not None and hasattr(backend, "gpu_holder") else None
    if holder is None or holder[0] == model:
        return None
    stopped = bool(split and await backend.yield_vram(model, "slow mode"))
    return holder[0], holder[1], stopped


async def handle(services: ModelAccess, slow: SlowCall, model_info: Any = None) -> tuple[str, dict]:
    """Diagnosis, log, one re-plan per session, and the note for the user: (note, trace data)."""
    diagnosis = None
    try:
        from engine.llm.residency import contention
        diagnosis = await contention.diagnose(services.ollama, slow.model, 0)
    except Exception as exc:
        logger.debug("Slow-mode diagnosis failed: %s", exc)
    percent = getattr(diagnosis, "vram_percent", None)
    from engine.llm.residency import cpu_load
    cpu = await asyncio.to_thread(cpu_load.read)
    cpu = cpu if cpu is not None and cpu.contended and cpu.programs else None
    holder = None
    try:
        holder = await _own_server_holder(services, slow.model, percent is not None and percent < 100)
    except Exception as exc:
        logger.debug("llama-server holder not checked: %s", exc)
    reason = (f"{slow.speed:.1f} tokens/s < {slow.ratio:.0%} of its usual {slow.usual:.1f}"
              + (f", {percent}% in GPU memory" if percent is not None else ""))
    if cpu is not None:
        reason += f", other programs on {cpu.busy:.0f} of {cpu.cores} cores ({cpu_load.names(cpu)})"
    if holder is not None:
        reason += (f", CarlEgid's own llama-server of {holder[0]} {'held' if holder[2] else 'holds'} {holder[1]} MB "
                   f"of VRAM" + (" (stopped)" if holder[2] else ""))
    replanned = False
    planner = getattr(services, "memory_planner", None)
    replan = getattr(planner, "replan_after_slow_mode", None)
    if replan is not None and not (percent is not None and percent >= 100):
        try:
            replanned = bool(replan(slow.model, reason))
        except Exception as exc:
            logger.debug("Slow-mode re-plan not requested: %s", exc)
    if replanned and percent is not None and percent < 100:
        try:
            await _free_embedding_vram(services, slow.model)
        except Exception as exc:
            logger.debug("Embedding model not unloaded: %s", exc)
    helpers: list[str] = []
    if percent is not None and percent < 100:
        workers = sys.modules.get("engine.llm.residency.helper_gpu")   # imported at a helper worker's first request
        try:                                         # a helper worker on the GPU never keeps the chat model split
            helpers = await workers.give_way(slow.model, "slow mode") if workers is not None else []
            if helpers:
                reason += f", {', '.join(helpers)} stopped"
        except Exception as exc:
            logger.debug("Helper workers not stopped: %s", exc)
    logger.warning("Slow mode of %s: %s%s", slow.model, reason, "; GPU planned again at the next turn" if replanned else "")
    data = {"model": slow.model, "speed": round(slow.speed, 2), "usual": round(slow.usual, 2), "ratio": slow.ratio,
            "vram_percent": percent, "replanned": replanned}
    if holder is not None:
        data["llama_server"] = {"model": holder[0], "vram_mb": holder[1], "stopped": holder[2]}
    if helpers:
        data["helpers_stopped"] = helpers
    if cpu is not None:
        data["cpu"] = {"busy": round(cpu.busy, 1), "cores": cpu.cores, "programs": [name for name, _ in cpu.programs]}
    return _note(slow, diagnosis, replanned, holder, cpu), data
