"""
LoRA dropout for the fused QLoRA steps (qlora_linear / qlora_mlp / qlora_qkv) without a stored mask: whether an
element is kept is a pure function of (the call's seed, the adapter's index, the element's position), so the forward,
a gradient-checkpointing replay and the backward all see the same mask and none is kept in memory.

Triton: the random number is made in registers by Philox (tl.rand, counter-based), so applying the dropout is ONE
pass that reads x and writes the dropped x (or multiplies a gradient in place); PyTorch's way (a random tensor, a
comparison, a where) writes and reads three tensors of the input's size per adapter and per pass, which cost 20% of a
QLoRA step on Qwen3-1.7B at dropout 0.05 (measured 2026-11-30). The fallback (no Triton, CPU, CARLEGID_KERNELS=
fallback) draws the same kind of mask from a torch.Generator seeded the same way: a different mask from Triton's,
the same within one device, which is all the steps need.
"""

from __future__ import annotations

import torch

from carlegid_kernels.runtime import tl, triton, triton_ok

BLOCK = 1024
MIX = 0x9E3779B1                                   # adapter index -> seed offset (odd: distinct seeds per index)

if triton is not None:
    @triton.jit
    def _dropout(X, OUT, n, seed, p, scale, MASK_ONLY: tl.constexpr, BLOCK: tl.constexpr):
        offsets = tl.program_id(0) * BLOCK + tl.arange(0, BLOCK)          # int32: n < 2**31 (checked by the caller)
        inside = offsets < n
        keep = tl.rand(seed, offsets) >= p
        if MASK_ONLY:
            tl.store(OUT + offsets, keep.to(tl.int8), mask=inside)
        else:
            x = tl.load(X + offsets, mask=inside, other=0.0).to(tl.float32)
            tl.store(OUT + offsets, tl.where(keep, x * scale, 0.0).to(OUT.dtype.element_ty), mask=inside)


def _seed(seed: int, index: int) -> int:
    return (seed + index * MIX) % (1 << 62)


def _triton(tensor: torch.Tensor) -> bool:
    return triton_ok(tensor) and tensor.numel() < (1 << 31)


def dropout_seed(ps) -> int:
    """0 without dropout; else a seed from the CPU generator (gradient checkpointing restores that generator when it
    replays a layer, so the replay draws the same seed)."""
    return int(torch.randint(1, 1 << 62, (1,)).item()) if any(p > 0 for p in ps) else 0


def keep_mask(shape, device, p: float, seed: int, index: int = 0) -> torch.Tensor:
    """The keep mask of adapter `index` of a call (bool): the one `dropped` and `through_dropout` apply."""
    device = torch.device(device)
    if triton is not None and device.type == "cuda" and triton_ok(torch.empty(0, device=device)):
        out = torch.empty(shape, dtype=torch.int8, device=device)
        n = out.numel()
        _dropout[(triton.cdiv(n, BLOCK),)](out, out, n, _seed(seed, index), float(p), 1.0, MASK_ONLY=True, BLOCK=BLOCK)
        return out.view(torch.bool)
    generator = torch.Generator(device=device)
    generator.manual_seed(_seed(seed, index))
    return torch.rand(shape, generator=generator, device=device) >= p


def dropped(rows: torch.Tensor, p: float, seed: int, index: int = 0) -> torch.Tensor:
    """rows through adapter `index`'s dropout (kept values scaled by 1 / (1 - p), as nn.Dropout); a new tensor."""
    if p <= 0:
        return rows
    scale = 1.0 / (1.0 - p)
    if _triton(rows):
        source = rows.contiguous()
        out = torch.empty_like(source)
        n = out.numel()
        _dropout[(triton.cdiv(n, BLOCK),)](source, out, n, _seed(seed, index), float(p), scale, MASK_ONLY=False,
                                           BLOCK=BLOCK)
        return out
    return torch.where(keep_mask(rows.shape, rows.device, p, seed, index), rows * scale, 0.0).to(rows.dtype)


def through_dropout(grad: torch.Tensor, p: float, seed: int, index: int = 0) -> torch.Tensor:
    """A gradient taken back through adapter `index`'s dropout, in place (the same mask as `dropped`)."""
    if p <= 0:
        return grad
    scale = 1.0 / (1.0 - p)
    if _triton(grad) and grad.is_contiguous():
        n = grad.numel()
        _dropout[(triton.cdiv(n, BLOCK),)](grad, grad, n, _seed(seed, index), float(p), scale, MASK_ONLY=False,
                                           BLOCK=BLOCK)
        return grad
    return grad.mul_(keep_mask(grad.shape, grad.device, p, seed, index)).mul_(scale)
