"""
The adaptive context decision as pure math: numbers in, plan out (engine/llm/residency/memory_planner/ gathers the numbers).

  - context sizes are multiples of CONTEXT_STEP (round_context / round_context_down);
  - the quality cap per model size (ollama.context_caps, by default <=4B -> 32k, <=14B -> 64k, larger -> 128k),
    with the parameters read from parameter_size or estimated from the file size;
  - gpu_layers_for: the layers that fit on the GPU with a given context (analytic, or the calibrated size);
  - plan_context: the LARGEST context that keeps on the GPU the layers that fit with a minimal context, or, without
    a GPU, the one limited by the free RAM and the prefill speed; always between the floor and the cap, never below
    what the prompt needs, with the limit that decided it (ContextPlan.limit).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from engine.llm.context.kv_cache import FALLBACK_LAYERS, KvLayout
from engine.llm.catalogue.model_registry import ModelInfo

MB = 1024 * 1024
# Context decisions: multiples of CONTEXT_STEP; a fresh decision covers HEADROOM_RATIO x the indispensable
# context; when a loaded model must grow, it grows to at least GROWTH_RATIO x its current context
CONTEXT_STEP = 4096
HEADROOM_RATIO = 1.25
GROWTH_RATIO = 1.5
FIT_MARGIN_MB = 512              # compute buffers and fragmentation beyond weights + KV cache
COMPUTE_BYTES_PER_TOKEN = 8 * MB / 1024   # growth of compute_buffer_mb with the context
# ---- Adaptive window (see the module docstring) -------------------------------------------------------- #
# Quality cap per model size (billions of parameters -> tokens; None = any larger size). Small models do not
# use very long contexts well: the cap keeps the window where they still read it reliably.
DEFAULT_QUALITY_CAPS: tuple[tuple[float | None, int], ...] = ((4.0, 32768), (14.0, 65536), (None, 131072))
# CPU-only: a full re-read of the context (prompt cache lost) should take at most this long by default
DEFAULT_CPU_MAX_REREAD_S = 90.0
# With a GPU, a model whose MEASURED prompt speed makes a full re-read longer than this gets a smaller window (I219-1/2:
# lfm2.5:24b split 42% on 8 GB, planned at 98k-131k, re-read 63k tokens in 233 s; 0 = no limit)
DEFAULT_MAX_REREAD_S = 60.0
# Parameters estimated from the file size when /api/tags gives none (~4.8 bits per weight, Q4_K_M)
BYTES_PER_PARAMETER_ESTIMATE = 0.6


def round_context(tokens: float) -> int:
    """Rounds a number of tokens up to a multiple of CONTEXT_STEP."""
    return int(-(-int(tokens) // CONTEXT_STEP) * CONTEXT_STEP)


def round_context_down(tokens: float) -> int:
    return int(int(tokens) // CONTEXT_STEP * CONTEXT_STEP)


def compute_buffer_mb(context: int) -> float:
    """Rough size of the backend work buffers (they grow slowly with the context)."""
    return 256 + context / 1024 * 8


# --------------------------------------------------------------------------- #
# Model size, quality cap, policy
# --------------------------------------------------------------------------- #

def parameter_billions(model: ModelInfo) -> float:
    """Parameters of the model in billions (from parameter_size, else estimated from the file size)."""
    text = str(getattr(model, "parameter_size", "") or "").strip().upper()
    match = re.match(r"^([\d.]+)\s*([KMBT]?)", text)
    if match:
        scale = {"K": 1e-6, "M": 1e-3, "B": 1.0, "T": 1e3, "": 1e-9}[match.group(2)]
        try:
            return float(match.group(1)) * scale
        except ValueError:
            pass
    size = getattr(model, "size_bytes", 0) or 0
    return size / (BYTES_PER_PARAMETER_ESTIMATE * 1e9) if size else 0.0


def parse_quality_caps(raw) -> tuple[tuple[float | None, int], ...]:
    """ollama.context_caps ({"4": 32768, "14": 65536, "any": 131072}) as sorted (max billions | None, tokens)."""
    if not raw:
        return DEFAULT_QUALITY_CAPS
    items = raw.items() if isinstance(raw, dict) else raw
    caps: list[tuple[float | None, int]] = []
    for size, tokens in items:
        try:
            tokens = int(tokens)
        except (TypeError, ValueError):
            continue
        key = str(size).strip().lower().rstrip("b")
        if key in ("any", "*", "default", "", "0", "none"):
            caps.append((None, tokens))
        else:
            try:
                caps.append((float(key), tokens))
            except ValueError:
                continue
    caps.sort(key=lambda item: (item[0] is None, item[0] or 0))
    return tuple(caps) or DEFAULT_QUALITY_CAPS


def quality_cap(billions: float, caps=DEFAULT_QUALITY_CAPS) -> int:
    for size, tokens in caps:
        if size is None or (billions and billions <= size):
            return tokens
    return caps[-1][1] if caps else 131072


def format_size(billions: float) -> str:
    if not billions:
        return "?"
    return f"{billions:.1f}B" if billions >= 1 else f"{billions * 1000:.0f}M"


# --------------------------------------------------------------------------- #
# The adaptive decision (pure: numbers in, plan out)
# --------------------------------------------------------------------------- #

@dataclass
class ContextPlan:
    num_ctx: int
    limit: str                            # which limit decided: quality | vram | native | ram | speed | prompt | floor...
    memory_ctx: int = 0                   # largest context the memory (and speed) allows, ignoring the model maximum
    gpu_layers: int | None = None         # layers (+ output) on the GPU with this context, None = no GPU
    total_layers: int = 0                 # transformer blocks + the output layer
    kv_mb: int = 0
    params: dict = field(default_factory=dict)   # placeholders of the reason
    whole_ctx: int = 0                    # largest context keeping the whole model on the GPU (whole_on_gpu; 0 = none)
    fit_ctx: int = 0                      # largest context the memory alone allows (memory_ctx before the speed limit)


def gpu_layers_for(context: int, *, weights_mb: float, layers: int, kv: KvLayout, budget_mb: float,
                   parallel: int = 1, size_fn: Callable[[int], float] | None = None) -> int:
    """
    Layers (blocks + output) that fit on the GPU with `context` tokens of KV cache (Ollama keeps the cache of a
    layer where the layer is): layers + 1 = the whole model. size_fn: the calibrated size of the whole load at a
    context (engine/llm/context/context_calibration.py), used instead of the analytic weights + KV cache + buffers.
    """
    if size_fn is not None:
        total = size_fn(context)
        if total <= budget_mb:
            return layers + 1
        return max(0, min(layers, int(budget_mb // (total / (layers + 1))))) if budget_mb > 0 else 0
    available = budget_mb - compute_buffer_mb(context)
    kv_mb = kv.bytes_for(context, parallel) / MB
    if weights_mb + kv_mb <= available:
        return layers + 1
    per_layer = weights_mb / (layers + 1) + kv_mb / max(layers, 1)
    return max(0, min(layers, int(available // per_layer))) if available > 0 else 0


def whole_context(candidates: list[int], *, weights_mb: float, layers: int, kv: KvLayout, budget_mb: float,
                  parallel: int = 1, size_fn: Callable[[int], float] | None = None) -> int:
    """The largest of the candidate contexts that keeps every layer on the GPU (0 = none does)."""
    best = 0
    for context in candidates:
        if gpu_layers_for(context, weights_mb=weights_mb, layers=layers, kv=kv, budget_mb=budget_mb, parallel=parallel,
                          size_fn=size_fn) < layers + 1:
            break
        best = context
    return best


def plan_context(*, weights_mb: float, kv: KvLayout, native: int, cap: int, floor: int, min_ctx: int = 0,
                 gpu_budget_mb: float | None = None, ram_budget_mb: float | None = None,
                 prefill_tps: float | None = None, max_reread_s: float = DEFAULT_CPU_MAX_REREAD_S,
                 parallel: int = 1, billions: float = 0.0, size_fn: Callable[[int], float] | None = None,
                 measured_tps: float | None = None, gpu_max_reread_s: float = 0.0, whole_on_gpu: bool = False,
                 whole_ceiling: int = 0, within_memory: bool = False) -> ContextPlan:
    """
    The adaptive context (see the module docstring). gpu_budget_mb: VRAM available to the model (None or <= 0 =
    no usable GPU); ram_budget_mb: RAM available to it; prefill_tps: measured/estimated prefill speed on the CPU;
    size_fn: calibrated size of the load at a context (None = the analytic estimate). measured_tps: the prompt speed
    MEASURED on this model's real calls (never an estimate): with a GPU the window is also capped so that a full
    re-read takes at most gpu_max_reread_s (limit "speed"); fast models never meet it.
    whole_on_gpu (ollama.context_whole_on_gpu): with a GPU, the headroom above what the prompt needs never takes the
    context past the largest one that keeps the WHOLE model on the GPU; when even the need does not fit whole, the
    context is the need itself (the smallest that holds the turn, so the most layers stay on the GPU), never the
    headroom. whole_ceiling: the largest context MEASURED to keep the model whole on this machine (a load seen partly
    on the CPU bounds it, planner_calibration._observe); 0 = only the estimate.
    within_memory (performance.prompt_within_memory): the headroom above a need the memory holds stops at what the
    memory allows (ContextPlan.fit_ctx; context_hold.py, MemoryAllowanceMixin); a need beyond it is planned as before.
    """
    layers = kv.layers or FALLBACK_LAYERS
    cap = max(cap, CONTEXT_STEP)
    floor_ctx = min(floor, native) if native else floor
    search_top = max(cap, floor_ctx)
    candidates = list(range(floor_ctx, search_top + 1, CONTEXT_STEP)) or [floor_ctx]
    if candidates[-1] != search_top:
        candidates.append(search_top)
    memory_ctx, limit, gpu_layers, params = search_top, "quality", None, {"size": format_size(billions)}
    fit_ctx = search_top

    def ram_fits(context: int, gpu_share: float) -> bool:
        if ram_budget_mb is None:
            return True
        cpu_weights = weights_mb * (1 - gpu_share)
        cpu_kv = kv.bytes_for(context, parallel) / MB * (1 - gpu_share)
        return cpu_weights + cpu_kv <= ram_budget_mb

    base = gpu_layers_for(floor_ctx, weights_mb=weights_mb, layers=layers, kv=kv, budget_mb=gpu_budget_mb or 0,
                          parallel=parallel, size_fn=size_fn) if gpu_budget_mb and gpu_budget_mb > 0 else 0
    if base > 0:
        best = floor_ctx
        for context in candidates:
            on_gpu = gpu_layers_for(context, weights_mb=weights_mb, layers=layers, kv=kv, budget_mb=gpu_budget_mb,
                                    parallel=parallel, size_fn=size_fn)
            if on_gpu < base or not ram_fits(context, on_gpu / (layers + 1)):
                break
            best, gpu_layers = context, on_gpu
        gpu_layers = gpu_layers if gpu_layers is not None else base
        memory_ctx = fit_ctx = best
        if best < search_top:
            limit = "vram"
            params = {"layers": gpu_layers, "total": layers + 1}
        if measured_tps and gpu_max_reread_s > 0:
            speed_ctx = max(round_context_down(measured_tps * gpu_max_reread_s), floor_ctx)
            if speed_ctx < memory_ctx:
                memory_ctx, limit, params = speed_ctx, "speed", {"seconds": int(gpu_max_reread_s)}
    else:
        # CPU only (or a GPU too small for even one layer): RAM and prefill speed
        best = floor_ctx
        for context in candidates:
            if ram_budget_mb is not None and weights_mb + kv.bytes_for(context, parallel) / MB \
                    + compute_buffer_mb(context) > ram_budget_mb:
                break
            best = context
        memory_ctx, limit = best, ("ram" if best < search_top else "quality")
        fit_ctx = best
        if prefill_tps and max_reread_s > 0:
            speed_ctx = max(round_context_down(prefill_tps * max_reread_s), floor_ctx)
            if speed_ctx < memory_ctx:
                memory_ctx, limit, params = speed_ctx, "speed", {"seconds": int(max_reread_s)}
        if gpu_budget_mb is not None:
            gpu_layers = 0
    num_ctx = min(memory_ctx, native) if native else memory_ctx
    if native and native < memory_ctx and native <= cap:
        limit, params = "native", {}
    if num_ctx < floor_ctx:
        num_ctx, limit, params = floor_ctx, "floor", {}
    whole_ctx = 0
    if whole_on_gpu and gpu_budget_mb and gpu_budget_mb > 0:
        whole_ctx = whole_context(candidates, weights_mb=weights_mb, layers=layers, kv=kv, budget_mb=gpu_budget_mb,
                                  parallel=parallel, size_fn=size_fn)
        if whole_ceiling > 0:
            whole_ctx = whole_ceiling if not whole_ctx else min(whole_ctx, whole_ceiling)
        if whole_ctx and num_ctx > whole_ctx >= floor_ctx:
            # a measured ceiling below the estimate: the whole model stays on the GPU
            num_ctx, limit, params = whole_ctx, "measured", {}
    if min_ctx and num_ctx < round_context(min_ctx * HEADROOM_RATIO):
        needed = round_context(min_ctx * HEADROOM_RATIO)
        if within_memory and round_context(min_ctx) <= fit_ctx < min(needed, search_top):
            # The headroom never takes a context the memory holds past what it allows (measured 2026-12-19: 114688
            # tokens planned where the memory allowed 53248, experts of 20/24 layers in RAM): the need, up to that limit
            needed = fit_ctx
        if floor_ctx <= whole_ctx < needed:
            # The headroom would push layers of a model that fits whole to the CPU: the largest whole context if it
            # holds the need, else the need itself (measured 2026-12-12: 49152 tokens put 15% of the 9B on the CPU, 31.9
            # tok/s against 42.5). A model partly on the CPU at any context keeps the headroom (fewer reloads)
            needed = max(whole_ctx, round_context(min_ctx), floor_ctx)
        num_ctx = max(min(needed, native), min(min_ctx, native)) if native else needed
        limit, params = "prompt", {}
    kv_mb = int(kv.bytes_for(num_ctx, parallel) / MB)
    return ContextPlan(num_ctx, limit, memory_ctx, gpu_layers, layers + 1, kv_mb, params,
                       whole_ctx if whole_ctx >= floor_ctx else 0, fit_ctx)


def within_allowance(window: int, allowed: int) -> int:
    """The window a history budget is computed on: never above the context the memory allows the model (0 = none:
    unchanged; MemoryAllowanceMixin, engine/llm/context/context_hold.py)."""
    return min(window, allowed) if allowed and window > allowed else window
