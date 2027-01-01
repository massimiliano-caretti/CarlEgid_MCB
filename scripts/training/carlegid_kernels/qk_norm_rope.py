"""
Qwen3's per-head q / k RMSNorm and the rotary embedding in ONE pass each way. The attention normalises every head of
q [B, T, Hq, D] and k [B, T, Hk, D] (q_norm / k_norm: RMSNorm over D, one weight of D values shared by the heads),
then rotates the two halves of D by the angle of the position (rope.py). Separately that is two launches each way,
the normalised q / k written and read again, and the norm's backward keeping its own copy of q and k (they are
strided views of the fused q / k / v output, which the norm cannot read as rows).

Forward, one program per (batch, position), every head of q and of k: statistics in fp32, the normalised row
rounded to the input dtype before the weight and the weighted row rounded to the norm's output dtype (the numerics of
the HF module and of rmsnorm.py), then the rotation in fp32 rounded once (rope.py's). Its output equals rmsnorm.py
followed by rope.py bit for bit. Saved: the strided input views (no copy), the fp32 1/rms per (token, head).

Backward, one program per (batch, position): dn = the inverse rotation of dy, then the RMSNorm backward
dx = rstd * (g - xhat * mean(g * xhat)) with g = dn * w, in fp32, rounded once to the input dtype. The weights'
gradient (frozen in QLoRA, trainable in a LoRA whose norms are trained) is sum(dn * round(xhat)) over every token
and head: each program writes its fp32 partial row, summed in PyTorch (deterministic, no atomics).

The output keeps the [B, T, H, D] layout; the attention transposes it to [B, H, T, D] as a view. Anything else
(no Triton or GPU, a width whose half is not a power of two, unusual strides or tables) runs the PyTorch reference:
the HF modules' maths.
"""

from __future__ import annotations

import sys

import torch

from carlegid_kernels.runtime import fell_back, tl, triton, triton_ok

if triton is not None:
    @triton.jit
    def _norm_rotate(X, W, O, R, token, x_at, o_at, sx_h, so_h, H, eps, c, s, HALF: tl.constexpr,
                     H_BLOCK: tl.constexpr):
        half = tl.arange(0, HALF)
        heads = tl.arange(0, H_BLOCK)
        inside = (heads < H)[:, None]
        at = X + x_at + heads[:, None].to(tl.int64) * sx_h + half[None, :]
        x1 = tl.load(at, mask=inside, other=0.0).to(tl.float32)
        x2 = tl.load(at + HALF, mask=inside, other=0.0).to(tl.float32)
        rstd = tl.rsqrt((tl.sum(x1 * x1, axis=1) + tl.sum(x2 * x2, axis=1)) / (2 * HALF) + eps)
        w1 = tl.load(W + half).to(tl.float32)
        w2 = tl.load(W + HALF + half).to(tl.float32)
        n1 = (x1 * rstd[:, None]).to(X.dtype.element_ty).to(tl.float32) * w1[None, :]
        n2 = (x2 * rstd[:, None]).to(X.dtype.element_ty).to(tl.float32) * w2[None, :]
        n1 = n1.to(O.dtype.element_ty).to(tl.float32)              # the norm module's output
        n2 = n2.to(O.dtype.element_ty).to(tl.float32)
        out = O + o_at + heads[:, None].to(tl.int64) * so_h + half[None, :]
        tl.store(out, (n1 * c[None, :] - n2 * s[None, :]).to(O.dtype.element_ty), mask=inside)
        tl.store(out + HALF, (n2 * c[None, :] + n1 * s[None, :]).to(O.dtype.element_ty), mask=inside)
        tl.store(R + token * H + heads, rstd, mask=heads < H)

    @triton.jit
    def _forward(Q, K, WQ, WK, QO, KO, RQ, RK, COS, SIN, T, HQ, HK, sq_b, sq_t, sq_h, sk_b, sk_t, sk_h, oq_t, oq_h,
                 ok_t, ok_h, sc_b, sc_t, eps_q, eps_k, HALF: tl.constexpr, HQ_BLOCK: tl.constexpr,
                 HK_BLOCK: tl.constexpr):
        token = tl.program_id(0).to(tl.int64)
        b, t = token // T, token % T
        half = tl.arange(0, HALF)
        c = tl.load(COS + b * sc_b + t * sc_t + half).to(tl.float32)
        s = tl.load(SIN + b * sc_b + t * sc_t + half).to(tl.float32)
        _norm_rotate(Q, WQ, QO, RQ, token, b * sq_b + t * sq_t, token * oq_t, sq_h, oq_h, HQ, eps_q, c, s, HALF,
                     HQ_BLOCK)
        _norm_rotate(K, WK, KO, RK, token, b * sk_b + t * sk_t, token * ok_t, sk_h, ok_h, HK, eps_k, c, s, HALF,
                     HK_BLOCK)

    @triton.jit
    def _unrotate_unnorm(DY, X, W, R, DX, DW, token, dy_at, x_at, dx_at, sdy_h, sx_h, sdx_h, H, c, s,
                         HALF: tl.constexpr, H_BLOCK: tl.constexpr, WEIGHT_GRAD: tl.constexpr):
        half = tl.arange(0, HALF)
        heads = tl.arange(0, H_BLOCK)
        inside = (heads < H)[:, None]
        h64 = heads[:, None].to(tl.int64)
        at = DY + dy_at + h64 * sdy_h + half[None, :]
        dy1 = tl.load(at, mask=inside, other=0.0).to(tl.float32)
        dy2 = tl.load(at + HALF, mask=inside, other=0.0).to(tl.float32)
        dn1 = dy1 * c[None, :] + dy2 * s[None, :]                    # the rotation's transpose
        dn2 = dy2 * c[None, :] - dy1 * s[None, :]
        at = X + x_at + h64 * sx_h + half[None, :]
        x1 = tl.load(at, mask=inside, other=0.0).to(tl.float32)
        x2 = tl.load(at + HALF, mask=inside, other=0.0).to(tl.float32)
        rstd = tl.load(R + token * H + heads, mask=heads < H, other=0.0)
        xh1, xh2 = x1 * rstd[:, None], x2 * rstd[:, None]
        g1 = dn1 * tl.load(W + half).to(tl.float32)[None, :]
        g2 = dn2 * tl.load(W + HALF + half).to(tl.float32)[None, :]
        mean = (tl.sum(g1 * xh1, axis=1) + tl.sum(g2 * xh2, axis=1)) / (2 * HALF)
        out = DX + dx_at + h64 * sdx_h + half[None, :]
        tl.store(out, (rstd[:, None] * (g1 - xh1 * mean[:, None])).to(DX.dtype.element_ty), mask=inside)
        tl.store(out + HALF, (rstd[:, None] * (g2 - xh2 * mean[:, None])).to(DX.dtype.element_ty), mask=inside)
        if WEIGHT_GRAD:                                              # this token's share of sum(dn * round(xhat))
            r1 = xh1.to(X.dtype.element_ty).to(tl.float32)
            r2 = xh2.to(X.dtype.element_ty).to(tl.float32)
            tl.store(DW + token * (2 * HALF) + half, tl.sum(dn1 * r1, axis=0))
            tl.store(DW + token * (2 * HALF) + HALF + half, tl.sum(dn2 * r2, axis=0))

    @triton.jit
    def _backward(DQO, DKO, Q, K, WQ, WK, RQ, RK, COS, SIN, DQ, DK, DWQ, DWK, T, HQ, HK, gq_b, gq_t, gq_h, gk_b,
                  gk_t, gk_h, sq_b, sq_t, sq_h, sk_b, sk_t, sk_h, dq_t, dq_h, dk_t, dk_h, sc_b, sc_t,
                  HALF: tl.constexpr, HQ_BLOCK: tl.constexpr, HK_BLOCK: tl.constexpr, GRAD_WQ: tl.constexpr,
                  GRAD_WK: tl.constexpr):
        token = tl.program_id(0).to(tl.int64)
        b, t = token // T, token % T
        half = tl.arange(0, HALF)
        c = tl.load(COS + b * sc_b + t * sc_t + half).to(tl.float32)
        s = tl.load(SIN + b * sc_b + t * sc_t + half).to(tl.float32)
        _unrotate_unnorm(DQO, Q, WQ, RQ, DQ, DWQ, token, b * gq_b + t * gq_t, b * sq_b + t * sq_t, token * dq_t,
                         gq_h, sq_h, dq_h, HQ, c, s, HALF, HQ_BLOCK, GRAD_WQ)
        _unrotate_unnorm(DKO, K, WK, RK, DK, DWK, token, b * gk_b + t * gk_t, b * sk_b + t * sk_t, token * dk_t,
                         gk_h, sk_h, dk_h, HK, c, s, HALF, HK_BLOCK, GRAD_WK)


def reference(q, k, q_weight, k_weight, q_eps: float, k_eps: float, cos, sin):
    """The HF modules' maths on [B, T, H, D] (the fallback and the tests' reference): RMSNorm, then the rotation."""
    from carlegid_kernels import rmsnorm, rope
    q, k = rmsnorm.reference(q, q_weight, q_eps), rmsnorm.reference(k, k_weight, k_eps)
    return rope.reference(q, k, cos, sin, unsqueeze_dim=2)


def _last_contiguous(t: torch.Tensor) -> torch.Tensor:
    return t if t.stride(-1) == 1 else t.contiguous()


class _QKNormRope(torch.autograd.Function):
    @staticmethod
    def forward(ctx, q, k, q_weight, k_weight, cos, sin, q_eps, k_eps):
        b, t, hq, d = q.shape
        hk = k.shape[2]
        cos, sin = _last_contiguous(cos), _last_contiguous(sin)
        q_out = torch.empty(q.shape, dtype=torch.promote_types(q.dtype, q_weight.dtype), device=q.device)
        k_out = torch.empty(k.shape, dtype=torch.promote_types(k.dtype, k_weight.dtype), device=k.device)
        q_rstd = torch.empty(b * t, hq, dtype=torch.float32, device=q.device)
        k_rstd = torch.empty(b * t, hk, dtype=torch.float32, device=q.device)
        batch_stride = cos.stride(0) if cos.shape[0] > 1 else 0
        _forward[(b * t,)](q, k, q_weight, k_weight, q_out, k_out, q_rstd, k_rstd, cos, sin, t, hq, hk,
                           q.stride(0), q.stride(1), q.stride(2), k.stride(0), k.stride(1), k.stride(2),
                           q_out.stride(1), q_out.stride(2), k_out.stride(1), k_out.stride(2), batch_stride,
                           cos.stride(1), q_eps, k_eps, HALF=d // 2, HQ_BLOCK=triton.next_power_of_2(hq),
                           HK_BLOCK=triton.next_power_of_2(hk), num_warps=4 if d * max(hq, hk) >= 2048 else 2)
        ctx.save_for_backward(q, k, q_weight, k_weight, q_rstd, k_rstd, cos, sin)
        return q_out, k_out

    @staticmethod
    def backward(ctx, dq_out, dk_out):
        q, k, q_weight, k_weight, q_rstd, k_rstd, cos, sin = ctx.saved_tensors
        b, t, hq, d = q.shape
        hk = k.shape[2]
        dq_out, dk_out = _last_contiguous(dq_out), _last_contiguous(dk_out)     # materialised: never None
        dq = torch.empty(q.shape, dtype=q.dtype, device=q.device)
        dk = torch.empty(k.shape, dtype=k.dtype, device=k.device)
        grad_wq, grad_wk = ctx.needs_input_grad[2], ctx.needs_input_grad[3]
        dwq = torch.empty(b * t, d, dtype=torch.float32, device=q.device) if grad_wq else q_rstd
        dwk = torch.empty(b * t, d, dtype=torch.float32, device=q.device) if grad_wk else k_rstd
        batch_stride = cos.stride(0) if cos.shape[0] > 1 else 0
        _backward[(b * t,)](dq_out, dk_out, q, k, q_weight, k_weight, q_rstd, k_rstd, cos, sin, dq, dk, dwq, dwk, t,
                            hq, hk, dq_out.stride(0), dq_out.stride(1), dq_out.stride(2), dk_out.stride(0),
                            dk_out.stride(1), dk_out.stride(2), q.stride(0), q.stride(1), q.stride(2), k.stride(0),
                            k.stride(1), k.stride(2), dq.stride(1), dq.stride(2), dk.stride(1), dk.stride(2),
                            batch_stride, cos.stride(1), HALF=d // 2, HQ_BLOCK=triton.next_power_of_2(hq),
                            HK_BLOCK=triton.next_power_of_2(hk), GRAD_WQ=grad_wq, GRAD_WK=grad_wk,
                            num_warps=4 if d * max(hq, hk) >= 2048 else 2)
        dwq = dwq.sum(0).to(q_weight.dtype) if grad_wq else None
        dwk = dwk.sum(0).to(k_weight.dtype) if grad_wk else None
        return dq, dk, dwq, dwk, None, None, None, None


def usable(q, k, q_weight, k_weight, cos, sin) -> bool:
    if q.dim() != 4 or k.dim() != 4 or cos.dim() != 3 or sin.shape != cos.shape:
        return False
    b, t, _, d = q.shape
    half = d // 2
    return (d % 2 == 0 and half > 0 and half & (half - 1) == 0 and k.shape[0] == b and k.shape[1] == t
            and k.shape[-1] == d and q.stride(-1) == 1 and k.stride(-1) == 1 and b * t > 0
            and q_weight.shape == (d,) and k_weight.shape == (d,) and q_weight.is_contiguous()
            and k_weight.is_contiguous() and cos.shape[-1] == d and cos.shape[1] == t and cos.shape[0] in (1, b)
            and not cos.requires_grad and not sin.requires_grad)


def qk_norm_rope(q, k, q_weight, k_weight, q_eps: float, k_eps: float, cos, sin):
    """q [B, T, Hq, D] and k [B, T, Hk, D] normalised per head and rotated, in the same layout."""
    if not triton_ok(q, k, q_weight, k_weight, cos, sin) or not usable(q, k, q_weight, k_weight, cos, sin):
        fell_back("qk_norm_rope")
        return reference(q, k, q_weight, k_weight, q_eps, k_eps, cos, sin)
    return _QKNormRope.apply(q, k, q_weight, k_weight, cos, sin, float(q_eps), float(k_eps))


def _norm_of(module) -> bool:
    return module is not None and type(module).__name__.endswith("RMSNorm") and \
        hasattr(module, "variance_epsilon") and getattr(module, "weight", None) is not None


def covers(attention) -> bool:
    """An attention whose q / k norms are plain per-head RMSNorms (Qwen3's)."""
    return _norm_of(attention._modules.get("q_norm")) and _norm_of(attention._modules.get("k_norm"))


def norm_rope(attention, family, q, k, position_embeddings):
    """q / k [B, T, H, D] fresh from the projections -> normalised (when the family has q / k norms) and rotated,
    [B, H, T, D]: in one pass when patch.py marked the attention, else the family's own modules and function."""
    cos, sin = position_embeddings
    if attention.__dict__.get("carlegid_qk_norm_rope"):
        q_norm, k_norm = attention.q_norm, attention.k_norm
        q, k = qk_norm_rope(q, k, q_norm.weight, k_norm.weight, q_norm.variance_epsilon, k_norm.variance_epsilon,
                            cos, sin)
        return q.transpose(1, 2), k.transpose(1, 2)
    if "q_norm" in attention._modules:
        q, k = attention.q_norm(q), attention.k_norm(k)
    return family.apply_rotary_pos_emb(q.transpose(1, 2), k.transpose(1, 2), cos, sin)


def attention_forward(self, hidden_states, position_embeddings, attention_mask=None, past_key_values=None,
                      **kwargs):
    """The family's attention forward with the q / k norms and the rotation in one pass (an attention whose
    q / k / v are not fused QLoRA layers: a LoRA on a bf16 or fp32 base)."""
    from carlegid_kernels.qlora_qkv import attend
    hidden_shape = (*hidden_states.shape[:-1], -1, self.head_dim)
    q, k, v = (self._modules[name](hidden_states).view(hidden_shape) for name in ("q_proj", "k_proj", "v_proj"))
    return attend(self, sys.modules[type(self).__module__], q, k, v, hidden_states.shape[:-1], position_embeddings,
                  attention_mask, past_key_values, **kwargs)
