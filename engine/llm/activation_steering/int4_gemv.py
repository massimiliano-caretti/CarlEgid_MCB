"""
INF-8: a 4-bit weight format made for the batch-1 decode step, and its GEMV (steering.decode_int4, off until its GPU
run: scripts/bench/inf7_decode_bench.py).

NF4 decodes every weight through a 16-value table, so its GEMV is bound by arithmetic, not by memory (bitsandbytes'
reaches about 38 % of the bandwidth roofline of an RTX 3070 Laptop on Qwen3-1.7B). An affine INT4 weight needs no
table: the dot product of one group becomes integer arithmetic with 8-bit activations, as the Marlin / MMVQ kernels do.

The format, per output row n and group g of GROUP consecutive input columns:

    weight[n, k] ~ (q[n, k] - zero[n, g]) * scale[n, g]        q, zero in 0..15, scale fp16 (min-max, asymmetric)
    x[k]         ~ qx[k] * sx[g]                              qx in -127..127, sx = max|x| of the group / 127

    y[n] = sum over g of  scale[n, g] * sx[g] * (sum_k q[n, k] * qx[k]  -  zero[n, g] * sum_k qx[k])

The inner sums are exact integers. Packing: eight 4-bit codes per int32 word, column k of a row in word k // 8 at
bits 4 * (k % 8), the row's words contiguous ([N, K / 8]); scales [N, K / GROUP] fp16, zeros [N, K / GROUP] uint8.

This module is torch-only and runs anywhere: quantise, pack / unpack, the int8 activations, `reference` (the
kernel's arithmetic in PyTorch, the CPU path and the test oracle) and `launch_config` (the Triton launch, a plain
function). The Triton kernel (int4_triton.py) is imported only on the first GEMV of a CUDA tensor, the way
scripts/training/carlegid_kernels does it: Triton missing, a CPU tensor or CARLEGID_KERNELS=fallback take the
PyTorch path, with the same arithmetic.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import torch

GROUP = 128                      # input columns per scale (a multiple of 8, and of the kernel's tile)
CODES = 8                        # 4-bit codes per int32 word
QMAX = 15                        # the largest weight code
XMAX = 127                       # the largest int8 activation magnitude
FORCE_FALLBACK = "CARLEGID_KERNELS"
SHIFTS = tuple(4 * index for index in range(CODES))
_KERNEL: dict = {}               # the imported Triton module, or the reason it is not used ("error")


@dataclass
class Int4Weight:
    """One linear layer's weight in the INT4 format (plus its bias, kept in the model's dtype)."""
    packed: torch.Tensor          # int32 [N, K // 8]
    scales: torch.Tensor          # float16 [N, K // GROUP]
    zeros: torch.Tensor           # uint8 [N, K // GROUP]
    n: int
    k: int
    group: int = GROUP
    bias: torch.Tensor | None = None

    @property
    def groups(self) -> int:
        return self.k // self.group

    def to(self, device) -> "Int4Weight":
        moved = {name: getattr(self, name).to(device) for name in ("packed", "scales", "zeros")}
        bias = self.bias.to(device) if self.bias is not None else None
        return Int4Weight(**moved, n=self.n, k=self.k, group=self.group, bias=bias)

    def nbytes(self) -> int:
        return sum(t.numel() * t.element_size() for t in (self.packed, self.scales, self.zeros))


def supported(n: int, k: int, group: int = GROUP) -> bool:
    """Whether an [n x k] weight fits the format (k a multiple of the group, the group of the word)."""
    return n > 0 and k > 0 and group % CODES == 0 and k % group == 0


# ---------------------------------------------------------------------------------------------------------------
# Weights

def quantize(weight: torch.Tensor, group: int = GROUP, bias: torch.Tensor | None = None) -> Int4Weight:
    """An [N x K] float weight -> Int4Weight (min-max per group; the codes made from the fp16 scale they are read
    with, so dequantize() gives back exactly the values the kernel uses)."""
    n, k = (int(size) for size in weight.shape)
    if not supported(n, k, group):
        raise ValueError(f"INT4: a {n} x {k} weight does not fit groups of {group} columns")
    rows = weight.detach().float().reshape(n, k // group, group)
    low, high = rows.amin(-1).clamp(max=0), rows.amax(-1).clamp(min=0)    # 0 inside the range: exact zeros
    scale = ((high - low) / QMAX).to(torch.float16).float()
    scale = torch.where(scale > 0, scale, torch.ones_like(scale))          # a constant group: any scale works
    zero = torch.round(-low / scale).clamp(0, QMAX)
    codes = torch.round(rows / scale.unsqueeze(-1) + zero.unsqueeze(-1)).clamp(0, QMAX).to(torch.uint8)
    return Int4Weight(packed=pack(codes.reshape(n, k)), scales=scale.to(torch.float16),
                      zeros=zero.to(torch.uint8), n=n, k=k, group=group, bias=bias)


def pack(codes: torch.Tensor) -> torch.Tensor:
    """uint8 codes [N, K] (0..15) -> int32 words [N, K // 8], code k at bits 4 * (k % 8) of word k // 8."""
    n, k = codes.shape
    if k % CODES:
        raise ValueError(f"INT4: {k} columns are not a multiple of {CODES}")
    shifts = torch.tensor(SHIFTS, dtype=torch.int64, device=codes.device)
    words = (codes.reshape(n, k // CODES, CODES).to(torch.int64) << shifts).sum(-1)
    words = torch.where(words >= 2 ** 31, words - 2 ** 32, words)        # the same 32 bits, as a signed int32
    return words.to(torch.int32)


def unpack(packed: torch.Tensor) -> torch.Tensor:
    """int32 words [N, K // 8] -> uint8 codes [N, K] (the inverse of pack)."""
    shifts = torch.tensor(SHIFTS, dtype=torch.int32, device=packed.device)
    codes = (packed.unsqueeze(-1) >> shifts) & QMAX                       # an arithmetic shift: the mask keeps 4 bits
    return codes.reshape(packed.shape[0], -1).to(torch.uint8)


def dequantize(weight: Int4Weight, dtype: torch.dtype = torch.float32) -> torch.Tensor:
    """The [N x K] weight the format stands for."""
    codes = unpack(weight.packed).float().reshape(weight.n, weight.groups, weight.group)
    values = (codes - weight.zeros.float().unsqueeze(-1)) * weight.scales.float().unsqueeze(-1)
    return values.reshape(weight.n, weight.k).to(dtype)


# ---------------------------------------------------------------------------------------------------------------
# Activations and the GEMV

def quantize_activation(x: torch.Tensor, group: int = GROUP) -> tuple[torch.Tensor, torch.Tensor]:
    """x [..., K] -> (int8 codes [..., K], fp32 scales [..., K // group]): symmetric, per group, round to nearest
    even (what the kernel does with rint)."""
    shape = x.shape
    rows = x.float().reshape(*shape[:-1], shape[-1] // group, group)
    scale = rows.abs().amax(-1) / XMAX
    scale = torch.where(scale > 0, scale, torch.ones_like(scale))
    codes = torch.round(rows / scale.unsqueeze(-1)).clamp(-XMAX, XMAX)
    return codes.reshape(shape).to(torch.int8), scale


def reference(x: torch.Tensor, weight: Int4Weight) -> torch.Tensor:
    """y = x @ W.T in the kernel's arithmetic (int8 activations, integer group sums, fp32 scaling), any number of
    rows; the result in x's dtype. Each group's integer sum is below 2**24, so the fp32 products are exact."""
    lead = x.shape[:-1]
    qx, sx = quantize_activation(x.reshape(-1, weight.k), weight.group)
    qx = qx.float().reshape(-1, weight.groups, weight.group)                               # [M, G, group]
    codes = unpack(weight.packed).float().reshape(weight.n, weight.groups, weight.group)   # [N, G, group]
    dots = torch.einsum("mgk,ngk->mng", qx, codes)                                         # exact integers
    sums = qx.sum(-1).unsqueeze(1)                                                         # [M, 1, G]
    centred = dots - weight.zeros.float().unsqueeze(0) * sums
    y = (centred * weight.scales.float().unsqueeze(0) * sx.unsqueeze(1)).sum(-1)           # [M, N]
    if weight.bias is not None:
        y = y + weight.bias.float()
    return y.reshape(*lead, weight.n).to(x.dtype)


def dense_reference(x: torch.Tensor, weight: Int4Weight) -> torch.Tensor:
    """x @ dequantize(W).T in fp32 (no activation rounding): what the format approximates."""
    y = x.float() @ dequantize(weight).T
    if weight.bias is not None:
        y = y + weight.bias.float()
    return y.to(x.dtype)


def launch_config(n: int, k: int, group: int = GROUP, sm_count: int = 40) -> dict:
    """The Triton launch of an [n x k] GEMV: BLOCK_N rows a program, one group of columns a step, the groups split
    evenly (SPLIT_K a divisor of the group count: no program has a tail) across SPLIT_K programs when the rows alone
    give fewer than two programs per SM; the partial sums are added in a fixed order afterwards (no atomics: the
    same bits every run)."""
    if not supported(n, k, group):
        raise ValueError(f"INT4: a {n} x {k} weight does not fit groups of {group} columns")
    groups = k // group
    block_n = 64 if n >= 8192 else 32 if n >= 2048 else 16
    tiles = -(-n // block_n)
    target = 2 * max(1, int(sm_count))
    split = next((d for d in range(1, groups + 1) if groups % d == 0 and tiles * d >= target), groups)
    per_split = groups // split
    warps = 8 if block_n * group >= 8192 else 4
    return {"BLOCK_N": block_n, "SPLIT_K": split, "GROUPS_PER_SPLIT": per_split, "num_warps": warps,
            "grid": (tiles, split)}


def kernel_ready(x: torch.Tensor) -> bool:
    """True when the Triton kernel takes this GEMV: a CUDA tensor of one row, Triton importable, not forced off."""
    if not getattr(x, "is_cuda", False) or torch.version.hip is not None:
        return False
    if os.environ.get(FORCE_FALLBACK, "").lower() == "fallback" or x.numel() != x.shape[-1]:
        return False
    if "module" not in _KERNEL and "error" not in _KERNEL:
        try:                                                               # lazy: Triton loads at the first CUDA GEMV
            from engine.llm.activation_steering import int4_triton
            _KERNEL["module"] = int4_triton
        except Exception as exc:                                           # noqa: BLE001 - the PyTorch path instead
            _KERNEL["error"] = f"{type(exc).__name__}: {exc}"
    return "module" in _KERNEL


def gemv(x: torch.Tensor, weight: Int4Weight) -> torch.Tensor:
    """x [..., K] @ W.T -> [..., N] in x's dtype: the Triton kernel for one row on a CUDA GPU, else `reference`."""
    if kernel_ready(x):
        return _KERNEL["module"].gemv(x, weight)
    return reference(x, weight)
