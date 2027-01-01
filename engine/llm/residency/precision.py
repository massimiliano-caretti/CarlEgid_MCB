"""
Precision of the running models (audit 2026-10-14, item 11): the quantization policy of small models
(engine/llm/catalogue/quant_policy.py) applied by the runtime.

  ollama.precision_variant   off      = nothing is read or changed;
                             suggest  = (default) the model of a turn is never changed; a small model at 4 bits or less
                                        gets ONE log line per model with the advice (a higher-precision variant that
                                        is installed, or one to pull yourself) and the doctor shows it;
                             prefer   = the turn runs on the highest-precision INSTALLED variant of the same model that
                                        fits the memory it could use (free memory + what its own variants hold now),
                                        announced in the turn's status. Never a download: a missing variant is only a
                                        suggestion.
  KV cache floor             small models never run with a q4 KV cache: the llama.cpp backend raises its cache type
                             to q8_0 for them (llamacpp_cache_type); Ollama's cache type is one setting of the whole
                             server (OLLAMA_KV_CACHE_TYPE), so there it is a doctor warning with the line to change.

precision_state() is the diagnostic (doctor, logs); turn_model() the choice of a turn's model. Both never raise: any
error reads as "nothing to say" and the model stays as chosen.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

from engine.llm.catalogue import quant_policy
from engine.llm.catalogue.model_profile import profile_of
from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

OFF, SUGGEST, PREFER = "off", "suggest", "prefer"
MODES = (OFF, SUGGEST, PREFER)
MB = 1024 * 1024
RAM_SHARE = 0.9                      # CPU only: what a model may take of the available RAM
_RAISED: set[str] = set()            # llama.cpp: models whose KV cache was raised (one log line each)
_CHECKED: set[str] = set()           # suggest: models already checked (one advice line per model)


def precision_mode(settings: Any) -> str:
    value = str(getattr(getattr(settings, "ollama", None), "precision_variant", SUGGEST) or SUGGEST).strip().lower()
    return value if value in MODES else SUGGEST


def llamacpp_cache_type(configured: str, model_name: str, agent_settings: Any = None) -> str:
    """The llama-server KV cache type for this model: the configured one, raised to the small-model floor."""
    if not model_name:
        return configured or "f16"
    profile = profile_of(SimpleNamespace(name=model_name), agent_settings)
    chosen = quant_policy.apply_kv_floor(configured, profile, agent_settings)
    if chosen != (configured or "f16") and model_name not in _RAISED:
        _RAISED.add(model_name)
        logger.info("llama.cpp KV cache of %s raised from %s to %s (small model: no 4-bit cache)", model_name,
                    configured, chosen)
    return chosen


async def _memory_budget(services: ModelAccess, model: Any) -> int | None:
    """Bytes a variant of `model` could use: free memory plus what its loaded variants hold (None when unknown)."""
    own = 0
    residency = getattr(services, "residency", None)
    gpu = None
    try:
        if residency is not None:
            own_models = [m for m in await residency.loaded() if quant_policy.same_model(m, model)]
        else:
            own_models = []
        planner = getattr(services, "memory_planner", None)
        gpu = await planner.gpu() if planner is not None else None
    except Exception as exc:                       # unknown memory: no fit claim at all
        logger.debug("Memory for the precision check not read: %s", exc)
        return None
    if gpu is not None and getattr(gpu, "available", False):
        own = sum(int(getattr(m, "size_vram", 0) or 0) for m in own_models)
        return int(gpu.free_mb) * MB + own
    from engine.llm.residency.gpu_memory import query_ram_memory
    ram = query_ram_memory() or {}
    if not ram.get("available_mb"):
        return None
    own = sum(int(getattr(m, "size", 0) or 0) for m in own_models)
    return int(ram["available_mb"] * MB * RAM_SHARE) + own


def _needed(model: Any) -> int | None:
    size = getattr(model, "size_bytes", None)
    return int(size * quant_policy.LOAD_OVERHEAD) if size else None


async def precision_state(services: ModelAccess, model_name: str) -> dict[str, Any]:
    """What the policy says about `model_name` (doctor, logs). {} when the model is unknown."""
    settings = getattr(services, "settings", None)
    agent = getattr(settings, "agent", None)
    try:
        model = await services.models.get(model_name)
        if model is None:
            return {}
        variants = [m for m in await services.models.list_models()
                    if getattr(m, "source", "ollama") == "ollama" and quant_policy.same_model(m, model)
                    and set(getattr(model, "capabilities", None) or ()) <= set(getattr(m, "capabilities", None) or ())]
        budget = await _memory_budget(services, model)
    except Exception as exc:
        logger.debug("Precision of %s not read: %s", model_name, exc)
        return {}
    profile = profile_of(model, agent)
    bits = quant_policy.bits_per_weight(model) or quant_policy.DEFAULT_BITS

    def fits(candidate: Any) -> bool:
        needed = _needed(candidate)
        return bool(budget is not None and needed is not None and needed <= budget)

    best = quant_policy.preferred_variant([model, *[m for m in variants if m.name != model.name]], fits)
    better = best if best is not None and best.name != model.name and fits(best) and \
        (quant_policy.bits_per_weight(best) or quant_policy.DEFAULT_BITS) > bits else None
    from engine.llm.residency.ollama_tuning import known_cache_type
    kv = known_cache_type()
    floor = quant_policy.kv_cache_floor(profile, agent)
    advice = quant_policy.quantization_advice(model, budget, agent)
    if better is not None:
        advice = (f"{model.name} runs at {quant_policy.quant_tag(model).upper() or 'Q4'}: the installed variant "
                  f"{better.name} has a higher precision and fits the memory (ollama.precision_variant: prefer "
                  "uses it, or select it).")
    return {"model": model.name, "quantization": quant_policy.quant_tag(model) or "", "bits": bits,
            "size_class": profile.size_class, "variant": better.name if better is not None else "",
            "advice": advice or "", "memory_budget_mb": budget // MB if budget is not None else None,
            "ollama_kv_cache": kv or "", "kv_floor": floor,
            "kv_below_floor": bool(floor and kv and kv in quant_policy.LOW_KV_TYPES)}


async def turn_model(services: ModelAccess, model_name: str) -> tuple[str, str]:
    """
    (model to run, status note) for a turn whose model is `model_name`: the installed higher-precision variant with
    `prefer`, else the model unchanged (note ""); `suggest` logs the advice once per model.
    """
    settings = getattr(services, "settings", None)
    mode = precision_mode(settings)
    if mode == OFF or not model_name:
        return model_name, ""
    if model_name in set(getattr(getattr(settings, "llamacpp", None), "models", None) or ()):
        return model_name, ""                       # opted into llama.cpp by name: never renamed under it
    if mode == SUGGEST and model_name in _CHECKED:
        return model_name, ""
    _CHECKED.add(model_name)
    state = await precision_state(services, model_name)
    if not state:
        return model_name, ""
    if mode == PREFER and state["variant"]:
        logger.info("Precision: %s runs as %s (higher-precision installed variant that fits)", model_name,
                    state["variant"])
        from engine.core.i18n import msg
        return state["variant"], msg("Model {model} runs as its installed higher-precision variant {variant}",
                                     model=model_name, variant=state["variant"])
    if state["advice"]:
        logger.info("Precision: %s", state["advice"])
    if state["kv_below_floor"]:
        logger.info("Precision: %s is small and Ollama's KV cache is %s: set OLLAMA_KV_CACHE_TYPE=%s",
                    model_name, state["ollama_kv_cache"], state["kv_floor"])
    return model_name, ""
