"""
Whether a kernel runs in Triton here: Triton importable, the tensor on a CUDA / ROCm device, and the owner has not
forced the fallback (CARLEGID_KERNELS=fallback). `triton` and `tl` are None when Triton is missing, so the kernel
modules define their Triton functions only when they can.

PC-5.1 (lora_techniques.py, setting mlresearch.training_step_report, off by default): `fell_back(name)` counts each
call that took its PyTorch fallback, by kernel, for the run's report; off, it does nothing.
"""

from __future__ import annotations

import os

try:                                            # an optional package: the fallbacks need only torch
    import triton
    import triton.language as tl
except ImportError:                             # pragma: no cover - depends on the environment
    triton, tl = None, None

FORCE_FALLBACK = "CARLEGID_KERNELS"
COUNTING = False                                # PC-5.1: the run's step report counts the fallbacks
FALLBACKS: dict[str, int] = {}


def fell_back(name: str) -> None:
    """One call of kernel `name` ran its PyTorch fallback (counted only while COUNTING)."""
    if COUNTING:
        FALLBACKS[name] = FALLBACKS.get(name, 0) + 1


def triton_ok(*tensors) -> bool:
    """Called before every kernel launch (about 1,300 a QLoRA step): a plain loop, no generator."""
    if triton is None or os.environ.get(FORCE_FALLBACK, "").lower() == "fallback":
        return False
    for tensor in tensors:
        if not getattr(tensor, "is_cuda", False):
            return False
    return True


def row_configs(rows=(1, 2, 4, 8, 16), warps=(1, 2, 4, 8, 16)) -> list:
    """Autotune candidates: rows per program x warps."""
    return [triton.Config({"ROWS": count}, num_warps=w) for count in rows for w in warps]


def prune_wide(max_elements: int = 16384):
    """Drops the candidates whose rows x the padded row width would not fit in registers."""
    def prune(configs, named_args, **_):
        width = triton.next_power_of_2(int(named_args["N"]))
        kept = [c for c in configs if c.kwargs["ROWS"] * width <= max_elements]
        return kept or configs[:1]
    return {"early_config_prune": prune}


def bench(kernel_call, quantiles=(0.5, 0.2, 0.8), runs: int = 10) -> list[float]:
    """The autotuner's timing of one candidate (ms at the quantiles), flushing the L2 cache between runs with a
    buffer of twice the L2 size of THIS GPU. Triton's default flushes with a fixed 256 MB buffer: once freed it
    stays reserved by PyTorch's allocator for the whole run, a quarter of a GB of VRAM nobody uses."""
    import torch
    props = torch.cuda.get_device_properties(torch.cuda.current_device())
    flush = torch.empty(max(1 << 20, 2 * int(getattr(props, "L2_cache_size", 0) or 4 << 20)) // 4,
                        dtype=torch.int32, device="cuda")
    kernel_call()
    torch.cuda.synchronize()
    times = []
    for _ in range(runs):
        flush.zero_()
        start, end = torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True)
        start.record()
        kernel_call()
        end.record()
        end.synchronize()
        times.append(start.elapsed_time(end))
    times.sort()
    return [times[min(len(times) - 1, int(q * len(times)))] for q in quantiles]
