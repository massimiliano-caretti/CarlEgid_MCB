"""The memory planner's limits, the Ollama settings it reads and the context policy."""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

from engine.core.i18n import msg
from engine.llm.context.context_plan import (  # noqa: F401  (re-exported: the public import path of these names)
    BYTES_PER_PARAMETER_ESTIMATE, COMPUTE_BYTES_PER_TOKEN, CONTEXT_STEP, DEFAULT_CPU_MAX_REREAD_S, DEFAULT_MAX_REREAD_S,
    DEFAULT_QUALITY_CAPS, FIT_MARGIN_MB, GROWTH_RATIO, HEADROOM_RATIO, MB, ContextPlan, compute_buffer_mb, format_size,
    gpu_layers_for, parameter_billions, parse_quality_caps, plan_context, quality_cap, round_context,
    round_context_down)
from engine.llm.context.kv_cache import (  # noqa: F401  (re-exported)
    ATTENTION_K, ATTENTION_V, FALLBACK_KV_BYTES_PER_TOKEN, FALLBACK_LAYERS, KV_BYTES_PER_ELEMENT, SWA_GLOBAL_EVERY,
    KvLayout, _as_int, _info_value, active_share, architecture_of, attention_widths_from_tensors, kv_bytes_per_token,
    kv_layout)
from engine.llm.residency.planner_calibration import (  # noqa: F401  (re-exported)
    LOAD_BUDGET_MAX_AGE_S, MAX_RECALIBRATIONS, CalibrationMixin)
from engine.llm.context.yarn import (  # noqa: F401  (re-exported)
    YARN_ARCHITECTURES, YARN_MAX_FACTOR, YARN_MODES, YarnDecision, YarnMixin, decide_yarn, yarn_note, yarn_supported)


logger = logging.getLogger("engine.llm.residency.memory_planner")

GPU_QUERY_CACHE_S = 5
# Non-adaptive policy (ollama.adaptive_context false): if the free VRAM is less than this multiple of the
# model size, the context is reduced to the minimum
LOW_VRAM_RATIO = 1.3
MIN_ADAPTIVE_CONTEXT = 8192
# With the KV cache in 8 or 4 bits the same space holds twice (or more) the tokens
COMPRESSED_CACHE_MIN_CONTEXT = 16384
OLLAMA_OVERRIDE_FILE = Path("/etc/systemd/system/ollama.service.d/carlegid.conf")
# /api/ps is asked at every step: a short cache avoids one HTTP request per step
RUNNING_CACHE_S = 2
# Manual context choices of the model menu ("auto" = the planner decides; "max" = the model's maximum)
CONTEXT_CHOICES = ("auto", 8192, 16384, 32768, 65536, "max")
ALL_MODELS = "*"                 # override key that applies to every model without its own choice
# VRAM kept free beside the model (CUDA context, the desktop, small auxiliary models): 0 in the settings = auto
AUTO_VRAM_RESERVE_RATIO = 0.05
# RAM kept free on CPU-only machines (the system, the engine, the browser)
RAM_RESERVE_MB = 2048
RAM_RESERVE_RATIO = 0.10
# Prefill speed on a CPU before it is measured: tokens/s for a 1B model (scales with 1 / active parameters)
CPU_PREFILL_TOKENS_PER_S_PER_B = 400.0
MIN_PREFILL_SAMPLE_TOKENS = 256
# Model details (/api/show) kept per model: they never change while the model file stays the same
DETAILS_CACHE_S = 3600


def _reason(limit: str, **params) -> str:
    """Localizable explanation of a context limit (the English templates are in LIMIT_REASONS)."""
    templates = {
        "quality": lambda: msg("Quality cap for a model of {size}", **params),
        "vram": lambda: msg("Largest context that keeps {layers}/{total} layers on the GPU", **params),
        "native": lambda: msg("Maximum context of the model"),
        "ram": lambda: msg("Limited by the free RAM"),
        "speed": lambda: msg("Limited by the CPU speed: a full re-read stays under {seconds} s", **params),
        "prompt": lambda: msg("Raised to fit the prompt and the tools"),
        "manual": lambda: msg("Chosen in the model menu"),
        "configured": lambda: msg("Configured context (ollama.num_ctx)"),
        "loaded": lambda: msg("Context the model is loaded with"),
        "measured": lambda: msg("Largest context measured to keep the whole model on the GPU"),
        "floor": lambda: msg("Minimum context"),
        "turn": lambda: msg("Kept for the rest of the turn (another size would reload the model)"),
    }
    try:
        return templates.get(limit, templates["configured"])()
    except (KeyError, IndexError):          # a placeholder without its value: the generic reason
        return templates["configured"]()

def ollama_kv_cache_type() -> str:
    """Ollama's KV cache type: systemd override of ollama_tuning.sh, then the detected configuration, then the environment."""
    try:
        match = re.search(r"OLLAMA_KV_CACHE_TYPE=(\w+)", OLLAMA_OVERRIDE_FILE.read_text())
        if match:
            return match.group(1)
    except OSError:
        pass
    # Any other installation (snap, docker, macOS app...): what the tuning check detected, if it has run
    from engine.llm.residency import ollama_tuning
    detected = ollama_tuning.known_cache_type()
    if detected:
        return detected
    return os.environ.get("OLLAMA_KV_CACHE_TYPE", "f16")


def ollama_num_parallel() -> int:
    """Requests Ollama serves at once per model: each one gets its own num_ctx of KV cache (default 1)."""
    from engine.llm.residency import ollama_tuning
    environment = ((ollama_tuning._cache or (0, {}))[1].get("environment") or {}) if ollama_tuning._cache else {}
    raw = environment.get("OLLAMA_NUM_PARALLEL") or os.environ.get("OLLAMA_NUM_PARALLEL") or "1"
    try:
        return max(1, int(raw))
    except ValueError:
        return 1


def minimum_context() -> int:
    """Minimum context guaranteed when VRAM is scarce."""
    return COMPRESSED_CACHE_MIN_CONTEXT if ollama_kv_cache_type() in ("q8_0", "q4_0") else MIN_ADAPTIVE_CONTEXT


def normalize_context_choice(choice) -> int | str:
    """A menu choice as stored: "auto", "max" or one of the token sizes (ValueError otherwise)."""
    if isinstance(choice, str) and choice.strip().lower() in ("auto", "max"):
        return choice.strip().lower()
    try:
        value = int(choice)
    except (TypeError, ValueError):
        raise ValueError(f"unknown context choice: {choice!r}") from None
    if value not in CONTEXT_CHOICES:
        raise ValueError(f"unknown context choice: {choice!r}")
    return value

@dataclass
class ContextPolicy:
    """Settings of the adaptive window (ollama.* and agent.yarn)."""
    adaptive: bool = True
    quality_caps: tuple = DEFAULT_QUALITY_CAPS
    cpu_max_reread_s: float = DEFAULT_CPU_MAX_REREAD_S
    max_reread_s: float = DEFAULT_MAX_REREAD_S   # with a GPU, from the measured prompt speed (context_plan)
    vram_reserve_mb: int = 0             # 0 = automatic
    yarn: str = "off"                    # auto | off
    # Models expected to stay loaded beside the main one (the embedding model of the memory): their VRAM is kept
    # free when they are not loaded at decision time, so loading them later does not evict the main model
    companions: tuple[str, ...] = ()
    pin_turn: bool = True                # performance.pin_context_per_turn
    # performance.embedding_device: gpu = the companions' VRAM is always kept free (as before); cpu = never (the
    # embedding model runs on the CPU); auto = kept free unless that costs the model GPU layers or the context its
    # prompt needs (the embedding model then runs on the CPU while the VRAM is tight: ollama_client._embed_options)
    embedding_device: str = "gpu"
    learned_warm_up: bool = True         # performance.warm_up_learned_context
    grow_history: bool = True            # performance.grow_before_compaction
    within_memory: bool = True           # performance.prompt_within_memory (context_hold.py, MemoryAllowanceMixin)
    one_context: bool = True             # performance.one_context_per_model (engine/llm/context/context_hold.py)
    whole_on_gpu: bool = True            # ollama.context_whole_on_gpu (context_plan.plan_context)
    shared_card: bool = False            # ollama.context_shared_card (engine/llm/residency/shared_card.py)

    @classmethod
    def from_settings(cls, settings) -> "ContextPolicy":
        ollama = getattr(settings, "ollama", None)
        agent = getattr(settings, "agent", None)
        yarn = str(getattr(agent, "yarn", "off") or "off").lower()
        performance = getattr(settings, "performance", None)
        return cls(adaptive=bool(getattr(ollama, "adaptive_context", True)),
                   quality_caps=parse_quality_caps(getattr(ollama, "context_caps", None)),
                   cpu_max_reread_s=float(getattr(ollama, "cpu_max_reread_s", DEFAULT_CPU_MAX_REREAD_S) or 0),
                   max_reread_s=float(getattr(ollama, "max_reread_s", DEFAULT_MAX_REREAD_S) or 0),
                   vram_reserve_mb=int(getattr(ollama, "context_vram_reserve_mb", 0) or 0),
                   yarn=yarn if yarn in YARN_MODES else "off",
                   companions=tuple(name for name in [getattr(getattr(settings, "memory", None), "embedding_model", "")]
                                    if name),
                   pin_turn=bool(getattr(performance, "pin_context_per_turn", True)),
                   learned_warm_up=bool(getattr(performance, "warm_up_learned_context", True)),
                   grow_history=bool(getattr(performance, "grow_before_compaction", True)),
                   within_memory=bool(getattr(performance, "prompt_within_memory", True)),
                   one_context=bool(getattr(performance, "one_context_per_model", True)),
                   whole_on_gpu=bool(getattr(ollama, "context_whole_on_gpu", True)),
                   shared_card=bool(getattr(ollama, "context_shared_card", False)),
                   embedding_device=str(getattr(performance, "embedding_device", "auto") or "auto").lower())
