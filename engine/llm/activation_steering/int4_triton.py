"""
INF-8: the INT4 x int8 GEMV of the decode step in Triton (the format and its PyTorch twin: int4_gemv.py).

Imported only by int4_gemv.kernel_ready on the first GEMV of a CUDA tensor (Triton is never loaded otherwise), and
written from the format's arithmetic, like scripts/training/carlegid_kernels (no other project's kernel):

  - a program owns BLOCK_N output rows and GROUPS_PER_SPLIT groups of GROUP columns (grid: row tiles x SPLIT_K,
    SPLIT_K a divisor of the group count);
  - for each group it loads the activations once, quantises them to int8 in registers (max|x| / 127, rounded half
    to even, the divisions rounded as PyTorch rounds them), loads the rows' packed words (8 codes an int32, each
    word read once per 8 lanes from L1) and forms the exact integer sums  sum q * qx  and  sum qx;
  - the group's result  scale * sx * (dot - zero * sum qx)  is added in fp32, one group after the other;
  - each split writes its own partial row of an fp32 [SPLIT_K, N] buffer; PyTorch adds the splits in a fixed order
    (no atomics: the same bits on every run, so a CUDA graph replays the same tokens).

The tests run this very kernel in Triton's CPU interpreter (TRITON_INTERPRET=1) against int4_gemv.reference; its
speed, and the compiled kernel against the reference, are measured on the GPU by scripts/bench/inf7_decode_bench.py.
"""

from __future__ import annotations

import torch
import triton
import triton.language as tl

from engine.llm.activation_steering.int4_gemv import CODES, XMAX, Int4Weight, launch_config

_SMS: dict[int, int] = {}
# 1.5 * 2**23: v + ROUNDER - ROUNDER is v rounded to the nearest integer, ties to even, for |v| < 2**22 (fp32 adds
# round to nearest even and the unit of the sum is 1); plain adds, so the compiler cannot fuse them. A kernel reads a
# module global only when it is a tl.constexpr instance (the annotation `ROUNDER: tl.constexpr = ...` is refused at
# compile time, and Triton's CPU interpreter does not check it: the trials of 2026-12-12 found it on the GPU)
ROUNDER = tl.constexpr(12582912.0)


@triton.jit
def _int4_gemv(X, PACKED, SCALES, ZEROS, OUT, N, WORDS, GROUPS, GROUP: tl.constexpr, BLOCK_N: tl.constexpr,
               GROUPS_PER_SPLIT: tl.constexpr):
    tile = tl.program_id(0)
    split = tl.program_id(1)
    rows = tile * BLOCK_N + tl.arange(0, BLOCK_N)
    inside = rows < N
    columns = tl.arange(0, GROUP)
    shifts = (columns % 8) * 4
    acc = tl.zeros((BLOCK_N,), dtype=tl.float32)
    for step in range(GROUPS_PER_SPLIT):                    # SPLIT_K divides the groups: every split is full
        group = split * GROUPS_PER_SPLIT + step
        x = tl.load(X + group * GROUP + columns).to(tl.float32)
        amax = tl.max(tl.abs(x), axis=0)
        sx = tl.where(amax > 0, tl.math.div_rn(amax, 127.0), 1.0)
        nearest = (tl.math.div_rn(x, sx) + ROUNDER) - ROUNDER              # round half to even, as torch.round
        qx = tl.minimum(tl.maximum(nearest, -127.0), 127.0).to(tl.int32)
        words = tl.load(PACKED + rows[:, None] * WORDS + (group * GROUP + columns[None, :]) // 8,
                        mask=inside[:, None], other=0)
        codes = (words >> shifts[None, :]) & 15
        dot = tl.sum(codes * qx[None, :], axis=1)
        total = tl.sum(qx, axis=0)
        zero = tl.load(ZEROS + rows * GROUPS + group, mask=inside, other=0).to(tl.int32)
        scale = tl.load(SCALES + rows * GROUPS + group, mask=inside, other=0.0).to(tl.float32)
        acc += (dot - zero * total).to(tl.float32) * scale * sx
    tl.store(OUT + split * N + rows, acc, mask=inside)


def _sm_count(device: torch.device) -> int:
    index = device.index if device.index is not None else torch.cuda.current_device()
    if index not in _SMS:
        _SMS[index] = int(torch.cuda.get_device_properties(index).multi_processor_count)
    return _SMS[index]


def gemv(x: torch.Tensor, weight: Int4Weight) -> torch.Tensor:
    """One row x [..., K] (numel K) @ W.T -> [..., N] in x's dtype."""
    assert XMAX == 127 and CODES == 8                       # the constants written into the kernel above
    config = weight.__dict__.get("_launch")
    if config is None:                                      # once per weight: a CUDA graph capture reads it back
        config = weight.__dict__["_launch"] = launch_config(weight.n, weight.k, weight.group, _sm_count(x.device))
    row = x.reshape(-1)
    if not row.is_contiguous():
        row = row.contiguous()
    partial = torch.empty((config["SPLIT_K"], weight.n), dtype=torch.float32, device=x.device)
    _int4_gemv[config["grid"]](row, weight.packed, weight.scales, weight.zeros, partial, weight.n,
                               weight.k // CODES, weight.groups, GROUP=weight.group, BLOCK_N=config["BLOCK_N"],
                               GROUPS_PER_SPLIT=config["GROUPS_PER_SPLIT"], num_warps=config["num_warps"])
    y = partial[0] if config["SPLIT_K"] == 1 else partial.sum(0)
    if weight.bias is not None:
        y = y + weight.bias.float()
    return y.to(x.dtype).reshape(*x.shape[:-1], weight.n)
