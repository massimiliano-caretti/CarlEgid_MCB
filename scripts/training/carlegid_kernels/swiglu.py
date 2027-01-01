"""
The gated activation of the Llama / Qwen MLPs, h = silu(g) * u, fused: the forward writes h only, the backward
makes dg = dh * u * sig(g) * (1 + g * (1 - sig(g))) and du = dh * silu(g) from g and u alone, so neither silu(g)
nor the product is kept for the backward (PyTorch keeps g, silu(g) and u). With reuse_inputs (the patched MLP,
where nothing else holds them) the two gradients are written over g and u, which the backward no longer needs.
fp32 inside, one rounding at the store. Triton: flat element-wise blocks of a fixed size (see BLOCK).
"""

from __future__ import annotations

import torch
import torch.nn.functional as F

from carlegid_kernels.runtime import fell_back, tl, triton, triton_ok

if triton is not None:
    @triton.jit
    def _forward(G, U, H, n, BLOCK: tl.constexpr):
        offsets = tl.program_id(0).to(tl.int64) * BLOCK + tl.arange(0, BLOCK)
        inside = offsets < n
        g = tl.load(G + offsets, mask=inside, other=0.0).to(tl.float32)
        u = tl.load(U + offsets, mask=inside, other=0.0).to(tl.float32)
        h = g * tl.sigmoid(g) * u
        tl.store(H + offsets, h.to(H.dtype.element_ty), mask=inside)

    @triton.jit
    def _backward(DH, G, U, DG, DU, n, BLOCK: tl.constexpr):
        offsets = tl.program_id(0).to(tl.int64) * BLOCK + tl.arange(0, BLOCK)
        inside = offsets < n
        dh = tl.load(DH + offsets, mask=inside, other=0.0).to(tl.float32)
        g = tl.load(G + offsets, mask=inside, other=0.0).to(tl.float32)
        u = tl.load(U + offsets, mask=inside, other=0.0).to(tl.float32)
        sig = tl.sigmoid(g)
        tl.store(DG + offsets, (dh * u * sig * (1.0 + g * (1.0 - sig))).to(DG.dtype.element_ty), mask=inside)
        tl.store(DU + offsets, (dh * g * sig).to(DU.dtype.element_ty), mask=inside)


    @triton.jit
    def _forward_halves(GU, H, width, n, BLOCK: tl.constexpr):
        """h[t, j] = silu(GU[t, j]) * GU[t, width + j]: gate and up side by side in one GEMM output."""
        offsets = tl.program_id(0).to(tl.int64) * BLOCK + tl.arange(0, BLOCK)
        inside = offsets < n
        row = offsets // width
        at = offsets + row * width
        g = tl.load(GU + at, mask=inside, other=0.0).to(tl.float32)
        u = tl.load(GU + at + width, mask=inside, other=0.0).to(tl.float32)
        tl.store(H + offsets, (g * tl.sigmoid(g) * u).to(H.dtype.element_ty), mask=inside)

    @triton.jit
    def _backward_halves(DH, GU, width, n, BLOCK: tl.constexpr):
        """[dg | du] written over [g | u] (the backward needs g and u no more)."""
        offsets = tl.program_id(0).to(tl.int64) * BLOCK + tl.arange(0, BLOCK)
        inside = offsets < n
        row = offsets // width
        at = offsets + row * width
        dh = tl.load(DH + offsets, mask=inside, other=0.0).to(tl.float32)
        g = tl.load(GU + at, mask=inside, other=0.0).to(tl.float32)
        u = tl.load(GU + at + width, mask=inside, other=0.0).to(tl.float32)
        sig = tl.sigmoid(g)
        tl.store(GU + at, (dh * u * sig * (1.0 + g * (1.0 - sig))).to(GU.dtype.element_ty), mask=inside)
        tl.store(GU + at + width, (dh * g * sig).to(GU.dtype.element_ty), mask=inside)


def reference(g: torch.Tensor, u: torch.Tensor) -> torch.Tensor:
    return F.silu(g) * u


# Not autotuned: a memory-bound element-wise pass whose size changes with every batch (an autotuner keyed on it
# re-tunes at every new width); one fixed block size is enough for a memory-bound pass.
BLOCK, WARPS = 2048, 8


def _launch(kernel, n: int, *tensors):
    kernel[((n + BLOCK - 1) // BLOCK,)](*tensors, n, BLOCK=BLOCK, num_warps=WARPS)   # not triton.cdiv: a JIT
    # helper since Triton 3, ~1.3 us of host time per call where plain integer division takes 0.06


class _SiluMul(torch.autograd.Function):
    @staticmethod
    def forward(ctx, g, u, reuse):
        ctx.reuse = reuse
        g, u = g.contiguous(), u.contiguous()
        h = torch.empty(g.shape, dtype=torch.promote_types(g.dtype, u.dtype), device=g.device)
        _launch(_forward, g.numel(), g, u, h)
        ctx.save_for_backward(g, u)
        return h

    @staticmethod
    def backward(ctx, dh):
        g, u = ctx.saved_tensors
        dh = dh.contiguous()
        dg, du = (g, u) if ctx.reuse else (torch.empty_like(g), torch.empty_like(u))
        _launch(_backward, g.numel(), dh, g, u, dg, du)
        return dg, du, None


def silu_mul(g: torch.Tensor, u: torch.Tensor, reuse_inputs: bool = False) -> torch.Tensor:
    """reuse_inputs: the backward writes the gradients over g and u (only when nothing else holds them: the MLP)."""
    if not triton_ok(g, u) or g.shape != u.shape:
        fell_back("swiglu")
        return reference(g, u)
    return _SiluMul.apply(g, u, bool(reuse_inputs))


def halves_forward(gu: torch.Tensor) -> torch.Tensor:
    """silu(g) * u of a contiguous [rows, 2 x width] tensor holding [g | u] (no autograd: the fused MLP's own)."""
    width = gu.shape[-1] // 2
    if not triton_ok(gu):
        fell_back("swiglu")
        g, u = gu.float().split(width, -1)
        return (F.silu(g) * u).to(gu.dtype)
    h = torch.empty(gu.shape[0], width, dtype=gu.dtype, device=gu.device)
    _launch(_forward_halves, h.numel(), gu, h, width)
    return h


def halves_backward(dh: torch.Tensor, gu: torch.Tensor) -> torch.Tensor:
    """[dg | du] written in place over gu = [g | u]; returns gu."""
    width = gu.shape[-1] // 2
    if not triton_ok(gu, dh):
        fell_back("swiglu")
        g, u = gu.float().split(width, -1)
        sig, grad = torch.sigmoid(g), dh.float()
        gu[:, :width] = (grad * u * sig * (1 + g * (1 - sig))).to(gu.dtype)
        gu[:, width:] = (grad * g * sig).to(gu.dtype)
        return gu
    _launch(_backward_halves, dh.numel(), dh.contiguous(), gu, width)
    return gu
