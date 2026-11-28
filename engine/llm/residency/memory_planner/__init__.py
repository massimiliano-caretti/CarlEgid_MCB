"""
Planning of the memory between VRAM (GPU) and RAM (CPU), and of the context window.

Ollama already splits every model automatically: the layers that fit in the free
VRAM go to the GPU, the others stay in RAM and run on the CPU ("shared"
GPU+CPU memory). This module adds:

  - adaptive context window, computed from data (no per-machine constants):
      * the KV cache bytes per token come from the architecture of the model (/api/show: layers,
        KV heads, head sizes, sliding-window and recurrent/hybrid layers, the K/V tensor shapes when
        listed) and from the KV cache type (f16 / q8_0 / q4_0, see ollama_kv_cache_type);
      * with a GPU: the context is the LARGEST one such that the layers of the model that fit on the
        GPU with a minimal context still fit together with the KV cache (a bigger context never pushes
        extra layers to the CPU); a model that fits whole stays whole;
      * without a GPU: limited by the available RAM and by the prefill speed (a full re-read of the
        context stays under ollama.cpu_max_reread_s seconds; the speed is measured on the real calls,
        estimated from the model size until then);
      * always between a floor (minimum_context) and a cap = min(model maximum, a quality cap per model
        size: ollama.context_caps, by default <=4B -> 32k, <=14B -> 64k, larger -> 128k), and never below
        what the prompt needs;
      * the reason of the choice (which limit decided it) is kept for the model menu and the resources panel;
      * observation is the source of truth (engine/llm/context/context_calibration.py): every load is measured on
        /api/ps (size, size_vram) and the real cost of the context (bytes per token, VRAM the runtime needs
        beyond it) is learned and kept per model + quantization + cache type in data/context_calibration.json;
        the calibrated cost decides the next plans ("calibrated" vs "estimated" in the menu). Until a model is
        calibrated, hybrid/recurrent or unreadable architectures count their analytic KV cost 1/0.6. A load
        left partly on the CPU although a smaller context fits whole is decided again ONCE at the next safe
        point: at once after the warm-up, otherwise at the start of the next turn (never within a turn: the
        prompt-cache contract), never below what the prompt needs and never larger; a manual choice is kept,
        with a warning in the model menu;
  - optional YaRN extension (agent.yarn: auto | off, off by default): when the context NEEDED (the prompt,
    or the manual choice of the model menu) exceeds the NATIVE context of a model whose family documents
    YaRN (Qwen 2/2.5/3: factor up to 4), and the memory allows more than the native context, the model is
    served by llama-server with --rope-scaling yarn (Ollama does not expose it reliably). Never when the
    VRAM is the binding limit, never for vision models, and not when llama-server is missing (said so);
  - manual override of the layers on the GPU (ollama.gpu_layers in settings.yaml);
  - stability: the context is decided ONCE per load of a model and stays fixed as
    long as the model is loaded (a different num_ctx forces Ollama to reload it and
    to throw away its prompt cache). A model already loaded (e.g. after a restart of
    the engine) keeps the context it has (/api/ps). The context grows only when the
    prompt really does not fit, and then in one big jump, not 4096 tokens at a time;
    a fresh decision leaves some headroom for the prompt to grow;
  - manual context choice (model menu: auto / 8k / 16k / 32k / 64k / model max): a per-model override
    used as the preferred context AND as a minimum; changing it re-decides the context at the next call
    (Ollama reloads the model once), then the decision is stable again; a rough VRAM fit check warns
    when the chosen context will not fit on the GPU;
  - resource monitor: VRAM, RAM and GPU/CPU split of the loaded models, with the context and its reason;
  - one context per turn (engine/llm/context/turn_context_pin.py, performance.pin_context_per_turn): inside a running turn a
    model's context only keeps or grows, also when the model was evicted and is planned again; the warm-up plans with
    the context the past turns needed (performance.warm_up_learned_context).

The pieces live in sibling modules; this one keeps the MemoryPlanner, the Ollama facts it reads and the
manual context choices, and re-exports every name of the pieces (the public import path of this API):
  - engine/llm/context/kv_cache.py: the KV cache layout from the architecture of a model;
  - engine/llm/context/context_plan.py: the pure context decision (plan_context, gpu_layers_for, quality caps);
  - engine/llm/context/yarn.py: the YaRN decision and the planner side of it (YarnMixin);
  - engine/llm/residency/gpu_memory.py: the VRAM and RAM queries;
  - engine/llm/residency/planner_calibration.py: the measurement of the loads and the calibrated cost (CalibrationMixin);
  - engine/llm/context/turn_context_pin.py: the turn pin and the learned warm-up need (TurnPinMixin).
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: policy, planner. Every name of the old module stays importable from here: its
# imports, then its definitions (re-exports).
import json
import logging
import math
import os
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path

from engine.core.i18n import localization_fields, msg
from engine.llm.context.context_builder import token_factor
from engine.llm.context.context_calibration import UNCALIBRATED_HYBRID_FACTOR, CalibrationStore, CostModel
from engine.llm.context.context_plan import (  # noqa: F401  (re-exported: the public import path of these names)
    BYTES_PER_PARAMETER_ESTIMATE, COMPUTE_BYTES_PER_TOKEN, CONTEXT_STEP, DEFAULT_CPU_MAX_REREAD_S, DEFAULT_MAX_REREAD_S,
    DEFAULT_QUALITY_CAPS, FIT_MARGIN_MB, GROWTH_RATIO, HEADROOM_RATIO, MB, ContextPlan, compute_buffer_mb, format_size,
    gpu_layers_for, parameter_billions, parse_quality_caps, plan_context, quality_cap, round_context,
    round_context_down)
from engine.llm.residency.backend_yield import planner_yield
from engine.llm.residency.gpu_memory import GpuMemory, query_gpu_memory, query_ram_memory
from engine.llm.context.kv_cache import (  # noqa: F401  (re-exported)
    ATTENTION_K, ATTENTION_V, FALLBACK_KV_BYTES_PER_TOKEN, FALLBACK_LAYERS, KV_BYTES_PER_ELEMENT, SWA_GLOBAL_EVERY,
    KvLayout, _as_int, _info_value, active_share, architecture_of, attention_widths_from_tensors, kv_bytes_per_token,
    kv_layout)
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.backends.ollama_client import OllamaClient
from engine.llm.residency.planner_calibration import (  # noqa: F401  (re-exported)
    LOAD_BUDGET_MAX_AGE_S, MAX_RECALIBRATIONS, CalibrationMixin)
from engine.llm.context.turn_context_pin import TurnPinMixin
from engine.llm.context.yarn import (  # noqa: F401  (re-exported)
    YARN_ARCHITECTURES, YARN_MAX_FACTOR, YARN_MODES, YarnDecision, YarnMixin, decide_yarn, yarn_note, yarn_supported)

del query_gpu_memory
from engine.llm.residency.memory_planner.policy import (
    ALL_MODELS,
    AUTO_VRAM_RESERVE_RATIO,
    COMPRESSED_CACHE_MIN_CONTEXT,
    CONTEXT_CHOICES,
    CPU_PREFILL_TOKENS_PER_S_PER_B,
    ContextPolicy,
    DETAILS_CACHE_S,
    GPU_QUERY_CACHE_S,
    LOW_VRAM_RATIO,
    MIN_ADAPTIVE_CONTEXT,
    MIN_PREFILL_SAMPLE_TOKENS,
    RAM_RESERVE_MB,
    RAM_RESERVE_RATIO,
    _reason,
    logger,
    minimum_context,
    normalize_context_choice,
)
from engine.llm.residency.memory_planner.planner import (
    MemoryPlanner,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "OLLAMA_OVERRIDE_FILE": "policy",
    "RUNNING_CACHE_S": "policy",
    "ollama_kv_cache_type": "policy",
    "ollama_num_parallel": "policy",
    "query_gpu_memory": "planner",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
