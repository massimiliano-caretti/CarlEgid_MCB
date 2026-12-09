"""
GPU layers of a dense local model (llamacpp.local_models, n_gpu_layers: auto), sized so that the first prompt does not
run out of VRAM. Found live (25 November): -ngl 10 of a 27B Q8 with an MTP draft, four LoRA adapters and a 64k context
left nothing for the first prompt's CUDA pool ("CUDA error: out of memory" in mul_mat_q), and the forced -ngl turned
off llama.cpp's own fit, which had already said it did not fit.

  needs          what the GPU holds beside the layers: the draft's tensors on the GPU (its token embeddings stay in
                 RAM) and its KV cache (a DFlash-family drafter: its whole file, KV and work buffers, measured), the
                 adapters (each offloaded layer brings its share), the compute buffers (llama.cpp's measurement of an
                 earlier start when there is one) and what earlier failures taught
  plan           llama.cpp's own --fit when the build lists it (it measures the model, its KV cache, its compute
                 buffers and the draft; llama-server adds a vision projector itself), keeping free what it does not
                 count (the adapters' share, the reserve, the learned margin); otherwise -ngl from CarlEgid's estimate, with a runtime margin for the CUDA context,
                 the cuBLAS workspace and the CUDA pool that grows with the first prompt batch
  retry_layers   the -ngl of the one retry after an out-of-memory start or request: fewer layers, never more than the
                 count that last worked

Pure functions; the measured facts live in gpu_fit_store.py, the log lines in server_log.py.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from engine.llm.backends.llamacpp.common import MB
from engine.llm.backends.llamacpp.local_models import DFLASH_FAMILY
from engine.llm.backends.llamacpp.profile import ModelProfile, kv_cache_bytes, plan_gpu_layers

SAFETY_MB = 256                   # VRAM left free after the first prompt, at least (longer prompts grow the CUDA pool)
RUNTIME_BASE_MB = 512             # CarlEgid's own estimate only: CUDA context, cuBLAS workspace, CUDA pool, a draft's
RUNTIME_SHARE = 0.04              # compute (llama.cpp's --fit measures free memory after the CUDA context exists)
MAX_EXTRA_SHARE = 0.25            # the learned margin never takes more than this share of the VRAM
DRAFT_CACHE_TYPE = "f16"          # llama-server's default KV type of a draft model (-ctkd / -ctvd)
LOG_VERBOSITY = 4                 # "trace": the memory breakdown and the offloaded layers, not every token (5 = debug)
# A DFlash-family drafter on the GPU (local_models.DFLASH_FAMILY): its whole file (it shares the target's token
# embeddings), its KV cache at the context (a sliding-window drafter: its window) and work buffers (its compute graph
# over a ubatch of the context it injects, the target's hidden states it reads). Measured here on 2026-12-09
# (llama-server b13043, 16k context, q8_0 target KV, RTX 3070 Laptop): Inkling-2-Mini's DFlash2 Q8_0 drafter (538 MB,
# 5 layers, 2,048-token window) took 1,466 MiB = 513 MiB of file + 40 MiB of KV + 913 MiB of buffers, 1.78 x its file
DRAFT_BUFFER_SHARE = 1.8          # the buffers per byte of drafter file (rounded up: the safe side)
DRAFT_KV_PER_TOKEN = 2560         # its KV per context token when its header was not read (40 MiB / 16k measured)


@dataclass(frozen=True)
class GpuNeeds:
    draft_bytes: int = 0          # the draft's GPU tensors + its KV cache at the context
    lora_bytes: int = 0           # every loaded adapter (on the GPU in the share of the offloaded layers)
    compute_bytes: int = 0        # measured by llama.cpp on an earlier start (0 = estimated from the context)
    extra_mb: int = 0             # learned from earlier out-of-memory failures of this model on this build
    projector_bytes: int = 0      # a vision projector on the GPU (llama-server adds it to --fit's target itself)
    outside_fit_bytes: int = 0    # what --fit does not measure (a DFlash-family drafter: "fitting without it")


@dataclass
class GpuPlan:
    layers: int                   # CarlEgid's -ngl (block_count + 1 = every layer and the output head)
    fit_target_mb: int = 0        # > 0: llama.cpp's --fit chooses the layers and keeps this much free (no -ngl)
    lora_share_mb: int = 0        # (logged) the adapters' VRAM at `layers`

    @property
    def fit(self) -> bool:
        return self.fit_target_mb > 0


def plan_args(plan: GpuPlan, features) -> list[str]:
    """The GPU options of the plan, only those this build lists: --fit with its target (no -ngl), else -ngl; and the
    log verbosity that prints llama.cpp's memory breakdown and offloaded layers (server_log.py, a few lines a start)."""
    args = ["--fit", "on", "--fit-target", str(plan.fit_target_mb)] if plan.fit else ["-ngl", str(plan.layers)]
    if features.has("--log-verbosity"):
        args += ["--log-verbosity", str(LOG_VERBOSITY)]
    return args


def fit_capable(features) -> bool:
    return features.has("--fit") and features.has("--fit-target")


def draft_gpu_bytes(draft: ModelProfile | None, context: int, file_bytes: int = 0, draft_type: str = "") -> int:
    """A draft model's VRAM: its layers and output head (the token embeddings stay in RAM) and its KV cache at the
    context; the file size when its header was not read. A DFlash-family drafter (draft_type): its file, its KV cache
    and its work buffers (DRAFT_BUFFER_SHARE x the file, measured)."""
    if draft_type in DFLASH_FAMILY:
        kv = kv_cache_bytes(draft, context, DRAFT_CACHE_TYPE) if draft is not None and draft.kv is not None \
            else DRAFT_KV_PER_TOKEN * max(0, int(context))
        return int(file_bytes * (1 + DRAFT_BUFFER_SHARE) + kv)
    if draft is None or not (draft.layer_bytes or draft.output_bytes):
        return int(file_bytes)
    return int(sum(draft.layer_bytes) + draft.output_bytes + kv_cache_bytes(draft, context, DRAFT_CACHE_TYPE))


def runtime_margin_mb(total_mb: int) -> int:
    return int(RUNTIME_BASE_MB + max(0, total_mb) * RUNTIME_SHARE)


def max_extra_mb(total_mb: int) -> int:
    return int(max(0, total_mb) * MAX_EXTRA_SHARE)


def layer_cost_mb(profile: ModelProfile, context: int, cache_type: str, lora_bytes: int) -> float:
    """VRAM one more offloaded layer takes on average: its weights, its share of the KV cache and of the adapters."""
    count = profile.block_count or len(profile.layer_bytes) or 1
    weights = sum(profile.layer_bytes) if profile.layer_bytes else profile.file_bytes
    return (weights + kv_cache_bytes(profile, context, cache_type) + lora_bytes) / count / MB


def plan(profile: ModelProfile, free_mb: int, total_mb: int, context: int, cache_type: str, reserve_mb: int,
         needs: GpuNeeds, fit_capable: bool) -> GpuPlan:
    """The GPU plan of a start (see the module docstring)."""
    count = profile.block_count or len(profile.layer_bytes) or 1
    per_layer_lora = needs.lora_bytes / count
    extra = min(max(0, needs.extra_mb), max_extra_mb(total_mb))
    whole = needs.draft_bytes + needs.projector_bytes                      # kept whole on the GPU
    layers = plan_gpu_layers(profile, free_mb, context, cache_type, reserve_mb + runtime_margin_mb(total_mb) + extra,
                             whole, per_layer_lora, needs.compute_bytes)
    lora_share = int(per_layer_lora * min(layers, count) / MB)
    if not fit_capable:
        return GpuPlan(layers, 0, lora_share)
    # --fit counts the model, its KV cache, its compute buffers and the draft; not the adapters loaded after it. Their
    # share is taken at the count CarlEgid's estimate would give WITHOUT its runtime margin (about what --fit picks)
    fit_layers = plan_gpu_layers(profile, free_mb, context, cache_type, reserve_mb, whole, per_layer_lora,
                                 needs.compute_bytes)
    fit_share = int(per_layer_lora * min(fit_layers, count) / MB)
    return GpuPlan(layers, max(1, reserve_mb + fit_share + extra + needs.outside_fit_bytes // MB), lora_share)


def retry_layers(planned: int, failed_mb: int, cost_mb: float, worked: int | None = None) -> int:
    """
    -ngl of the retry after an out-of-memory failure at `planned` layers: as many layers fewer as the failed
    allocation plus SAFETY_MB take (the allocation that failed may be a whole weights buffer: at most half of what the
    layers held is counted), at least one; never above the count that last worked. 0 = CPU only.
    """
    cost = max(cost_mb, 1.0)
    shortfall = min(max(0, failed_mb), planned * cost / 2) + SAFETY_MB
    fewer = max(0, planned - max(1, math.ceil(shortfall / cost)))
    return min(fewer, worked) if worked is not None and worked < planned else fewer
