"""
RMSNorm, y = round_to_input_dtype(x / sqrt(mean(x^2) + eps)) * w, with the numerics of the Llama / Qwen modules
(statistics in fp32, the normalised row rounded to the input dtype before the weight, the result in the promoted
dtype of input and weight).

Triton: one program normalises ROWS rows at once (many rows per program for narrow rows such as Qwen3's per-head
q / k norms, one wide row per program for the hidden size), autotuned per row width. The forward keeps only the
fp32 1/rms of each row; the backward is dx = rstd * (g - xhat * mean(g * xhat)) with g = dy * w, in one pass.
The weight's gradient (frozen in LoRA) is made in PyTorch only when the weight is trained.
"""

from __future__ import annotations

import torch

from carlegid_kernels.runtime import bench, fell_back, prune_wide, row_configs, tl, triton, triton_ok

if triton is not None:
    @triton.autotune(configs=row_configs(), key=["N"], prune_configs_by=prune_wide(), do_bench=bench)
    @triton.jit
    def _forward(X, W, Y, RSTD, M, N, stride_x, stride_y, eps, BLOCK: tl.constexpr, ROWS: tl.constexpr):
        rows = tl.program_id(0) * ROWS + tl.arange(0, ROWS)
        cols = tl.arange(0, BLOCK)
        inside = (rows < M)[:, None] & (cols < N)[None, :]
        x = tl.load(X + rows[:, None].to(tl.int64) * stride_x + cols[None, :], mask=inside, other=0.0).to(tl.float32)
        rstd = tl.rsqrt(tl.sum(x * x, axis=1) / N + eps)
        normed = (x * rstd[:, None]).to(X.dtype.element_ty).to(tl.float32)
        w = tl.load(W + cols, mask=cols < N, other=0.0).to(tl.float32)
        y = normed * w[None, :]
        tl.store(Y + rows[:, None].to(tl.int64) * stride_y + cols[None, :], y.to(Y.dtype.element_ty), mask=inside)
        tl.store(RSTD + rows, rstd, mask=rows < M)

    @triton.autotune(configs=row_configs(), key=["N"], prune_configs_by=prune_wide(), do_bench=bench)
    @triton.jit
    def _backward(DY, X, W, RSTD, DX, M, N, stride_dy, stride_x, stride_dx, BLOCK: tl.constexpr,
                  ROWS: tl.constexpr):
        rows = tl.program_id(0) * ROWS + tl.arange(0, ROWS)
        cols = tl.arange(0, BLOCK)
        inside = (rows < M)[:, None] & (cols < N)[None, :]
        offsets = rows[:, None].to(tl.int64)
        x = tl.load(X + offsets * stride_x + cols[None, :], mask=inside, other=0.0).to(tl.float32)
        dy = tl.load(DY + offsets * stride_dy + cols[None, :], mask=inside, other=0.0).to(tl.float32)
        w = tl.load(W + cols, mask=cols < N, other=0.0).to(tl.float32)
        rstd = tl.load(RSTD + rows, mask=rows < M, other=0.0)
        xhat = x * rstd[:, None]
        g = dy * w[None, :]
        dx = rstd[:, None] * (g - xhat * (tl.sum(g * xhat, axis=1) / N)[:, None])
        tl.store(DX + offsets * stride_dx + cols[None, :], dx.to(DX.dtype.element_ty), mask=inside)


def reference(x: torch.Tensor, weight: torch.Tensor, eps: float) -> torch.Tensor:
    """The PyTorch RMSNorm of the Llama / Qwen modules (the fallback and the tests' reference)."""
    hidden = x.to(torch.float32)
    hidden = hidden * torch.rsqrt(hidden.pow(2).mean(-1, keepdim=True) + eps)
    return weight * hidden.to(x.dtype)


def _rows(t: torch.Tensor) -> torch.Tensor:
    flat = t.reshape(-1, t.shape[-1])
    return flat if flat.stride(-1) == 1 else flat.contiguous()


class _RMSNorm(torch.autograd.Function):
    @staticmethod
    def forward(ctx, x, weight, eps):
        rows = _rows(x)
        out_dtype = torch.promote_types(x.dtype, weight.dtype)
        y = torch.empty(rows.shape, dtype=out_dtype, device=x.device)
        rstd = torch.empty(rows.shape[0], dtype=torch.float32, device=x.device)
        m, n = rows.shape

        def grid(meta):
            return (triton.cdiv(m, meta["ROWS"]),)
        _forward[grid](rows, weight, y, rstd, m, n, rows.stride(0), y.stride(0), eps, BLOCK=triton.next_power_of_2(n))
        ctx.save_for_backward(rows, weight, rstd)
        ctx.shape, ctx.x_dtype = x.shape, x.dtype
        return y.view(x.shape)

    @staticmethod
    def backward(ctx, dy):
        rows, weight, rstd = ctx.saved_tensors
        grads = _rows(dy)
        dx = torch.empty(rows.shape, dtype=ctx.x_dtype, device=rows.device)
        m, n = rows.shape

        def grid(meta):
            return (triton.cdiv(m, meta["ROWS"]),)
        _backward[grid](grads, rows, weight, rstd, dx, m, n, grads.stride(0), rows.stride(0), dx.stride(0),
                        BLOCK=triton.next_power_of_2(n))
        dw = None
        if ctx.needs_input_grad[1]:
            normed = (rows.float() * rstd[:, None]).to(ctx.x_dtype).float()
            dw = (grads.float() * normed).sum(0).to(weight.dtype)
        return dx.view(ctx.shape), dw, None


def rms_norm(x: torch.Tensor, weight: torch.Tensor, eps: float) -> torch.Tensor:
    if not triton_ok(x, weight) or x.shape[-1] > 65536:
        fell_back("rmsnorm")
        return reference(x, weight, eps)
    return _RMSNorm.apply(x, weight, eps)
