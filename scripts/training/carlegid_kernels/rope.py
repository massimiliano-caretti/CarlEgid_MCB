"""
Rotary position embedding of the Llama / Qwen layout: for each head of q [B, Hq, T, D] and k [B, Hk, T, D] the two
halves (x1, x2) of the last dimension are rotated by the angle of their position, (x1 c - x2 s, x2 c + x1 s), with
cos / sin [B or 1, T, D] whose two halves are equal (the layout of the rotary embeddings of those families).

Triton: one program per (batch, position) rotates every head of q AND k at once, reading cos / sin once; inputs
may be strided views (the q / k projections transposed), outputs keep their layout. The backward is the inverse
rotation (the same kernel with -sin). Anything else (partial rotary, an odd width, other layouts) keeps PyTorch.
"""

from __future__ import annotations

import torch

from carlegid_kernels.runtime import fell_back, tl, triton, triton_ok

if triton is not None:
    @triton.jit
    def _rotate(Q, K, QO, KO, COS, SIN, T, HQ, HK, sq_b, sq_h, sq_t, sk_b, sk_h, sk_t, oq_b, oq_h, oq_t, ok_b, ok_h,
                ok_t, sc_b, sc_t, sign, HALF: tl.constexpr, HQ_BLOCK: tl.constexpr, HK_BLOCK: tl.constexpr):
        program = tl.program_id(0)
        b, t = (program // T).to(tl.int64), (program % T).to(tl.int64)
        half = tl.arange(0, HALF)
        c = tl.load(COS + b * sc_b + t * sc_t + half).to(tl.float32)
        s = tl.load(SIN + b * sc_b + t * sc_t + half).to(tl.float32) * sign
        heads = tl.arange(0, HQ_BLOCK)
        inside = (heads < HQ)[:, None]
        at = Q + b * sq_b + t * sq_t + heads[:, None].to(tl.int64) * sq_h + half[None, :]
        x1 = tl.load(at, mask=inside, other=0.0).to(tl.float32)
        x2 = tl.load(at + HALF, mask=inside, other=0.0).to(tl.float32)
        out = QO + b * oq_b + t * oq_t + heads[:, None].to(tl.int64) * oq_h + half[None, :]
        tl.store(out, (x1 * c[None, :] - x2 * s[None, :]).to(QO.dtype.element_ty), mask=inside)
        tl.store(out + HALF, (x2 * c[None, :] + x1 * s[None, :]).to(QO.dtype.element_ty), mask=inside)
        heads = tl.arange(0, HK_BLOCK)
        inside = (heads < HK)[:, None]
        at = K + b * sk_b + t * sk_t + heads[:, None].to(tl.int64) * sk_h + half[None, :]
        x1 = tl.load(at, mask=inside, other=0.0).to(tl.float32)
        x2 = tl.load(at + HALF, mask=inside, other=0.0).to(tl.float32)
        out = KO + b * ok_b + t * ok_t + heads[:, None].to(tl.int64) * ok_h + half[None, :]
        tl.store(out, (x1 * c[None, :] - x2 * s[None, :]).to(KO.dtype.element_ty), mask=inside)
        tl.store(out + HALF, (x2 * c[None, :] + x1 * s[None, :]).to(KO.dtype.element_ty), mask=inside)


def _rotate_half(x: torch.Tensor) -> torch.Tensor:
    half = x.shape[-1] // 2
    return torch.cat((-x[..., half:], x[..., :half]), dim=-1)


def reference(q, k, cos, sin, unsqueeze_dim: int = 1):
    """The PyTorch rotation of the Llama / Qwen modules (the fallback and the tests' reference)."""
    cos, sin = cos.unsqueeze(unsqueeze_dim), sin.unsqueeze(unsqueeze_dim)
    return q * cos + _rotate_half(q) * sin, k * cos + _rotate_half(k) * sin


def _launch(q, k, cos, sin, sign: float):
    b, hq, t, d = q.shape
    hk = k.shape[1]
    q_out, k_out = torch.empty_like(q), torch.empty_like(k)
    batch_stride = cos.stride(0) if cos.shape[0] > 1 else 0
    _rotate[(b * t,)](q, k, q_out, k_out, cos, sin, t, hq, hk, q.stride(0), q.stride(1), q.stride(2), k.stride(0),
                      k.stride(1), k.stride(2), q_out.stride(0), q_out.stride(1), q_out.stride(2), k_out.stride(0),
                      k_out.stride(1), k_out.stride(2), batch_stride, cos.stride(1), sign, HALF=d // 2,
                      HQ_BLOCK=triton.next_power_of_2(hq), HK_BLOCK=triton.next_power_of_2(hk),
                      num_warps=4 if d * max(hq, hk) >= 2048 else 2)
    return q_out, k_out


def _last_contiguous(t: torch.Tensor) -> torch.Tensor:
    return t if t.stride(-1) == 1 else t.contiguous()


class _Rotary(torch.autograd.Function):
    @staticmethod
    def forward(ctx, q, k, cos, sin):
        cos, sin = _last_contiguous(cos), _last_contiguous(sin)
        ctx.save_for_backward(cos, sin)
        return _launch(q, k, cos, sin, 1.0)

    @staticmethod
    def backward(ctx, dq, dk):
        cos, sin = ctx.saved_tensors
        dq, dk = _launch(_last_contiguous(dq), _last_contiguous(dk), cos, sin, -1.0)
        return dq, dk, None, None


def usable(q, k, cos, sin, unsqueeze_dim: int) -> bool:
    if unsqueeze_dim != 1 or q.dim() != 4 or k.dim() != 4 or cos.dim() != 3 or sin.shape != cos.shape:
        return False
    d = q.shape[-1]
    half = d // 2
    return (d % 2 == 0 and half & (half - 1) == 0 and k.shape[-1] == d and cos.shape[-1] == d
            and cos.shape[1] == q.shape[2] and cos.shape[0] in (1, q.shape[0]) and q.stride(-1) == 1
            and k.stride(-1) == 1 and not cos.requires_grad)


def apply_rotary(q, k, cos, sin, unsqueeze_dim: int = 1):
    if not triton_ok(q, k, cos) or not usable(q, k, cos, sin, unsqueeze_dim):
        fell_back("rope")
        return reference(q, k, cos, sin, unsqueeze_dim)
    return _Rotary.apply(q, k, cos, sin)
