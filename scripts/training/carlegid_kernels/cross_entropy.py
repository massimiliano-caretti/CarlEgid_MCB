"""
The causal-LM head and its cross-entropy without the full token x vocabulary logits, the gradient made in the
forward (as lora_loss.py does in PyTorch), with three differences that make it cheaper:

  - only the LABELLED rows go through the head (prompt and padding tokens never do: their loss and gradient are 0);
  - the head's weight is cast to the compute dtype ONCE per call (under autocast PyTorch casts it for every chunk);
  - each chunk's logits stay in the compute dtype, and one Triton program per row makes the row's log-sum-exp in
    a single online pass, its loss, and writes (softmax - onehot) * scale IN PLACE of the logits, which then feed
    the two matmuls of the gradient; so one buffer of chunk x vocab x 2 bytes is all the head ever holds.

The numerics are the plain path's: logits in the compute dtype, softmax in fp32, the gradient of the logits rounded
to the compute dtype before the matmuls; mean over the labelled tokens or sum / num_items_in_batch.
With `wide` (kernel fp32_logits, off by default) the head's GEMM keeps its fp32 accumulator as the logits (no
rounding to bf16 / fp16: that rounding, up to 2^-9 relative, is the largest error left in the loss) and the row
kernel writes the gradient into a separate compute-dtype buffer; the chunk holds 3x the bytes (fp32 + 16-bit).

Past the "softmax cliff" it is more exact than the plain path. When the target's logit leads the others by more than
about 16.6 nats, log-sum-exp - target rounds to 0 in fp32 (the sum of the other exponentials is below fp32's epsilon
of 1), so the loss of a confident token and the target column of its gradient (p_t - 1) vanish while the other
columns do not. Here the online pass keeps the sum of the OTHER columns apart (R = sum over j != t of exp(z_j - m),
m the row's max), and with d = z_t - m:
    loss = log(exp(d) + R) - d = softplus(log R - d)          (log1p: exact for a tiny R exp(-d), never negative)
    p_t - 1 = expm1(-loss)                                    (exact where exp(-loss) - 1 rounds to 0)
    p_j = exp(z_j - lse), lse = m + log(exp(d) + R)           (as before)
Checked against fp64 on 151,936-column rows: the loss and target gradient of a 20- or 30-nat lead come out to fp32's
relative precision instead of 0 (scratch measurement in docs/research/2026-11-30-trk2-D.md).

Host syncs: one per call (the number of labelled rows, which sizes the head's GEMMs); the label count and the scale
come from the same read, and a num_items_in_batch tensor stays on the device (the kernel reads the scale there).
"""

from __future__ import annotations

import torch

from carlegid_kernels.runtime import bench, fell_back, tl, triton, triton_ok

try:                                            # log1p / expm1 of the CUDA or ROCm math library
    from triton.language.extra import libdevice
except ImportError:                             # pragma: no cover - depends on the Triton version
    libdevice = None

IGNORE = -100
CHUNK_FACTOR = 4                 # rows x the rule of lora_memory.chunk_tokens: one bf16 buffer, not fp32 + grad

if triton is not None and libdevice is not None:
    @triton.autotune(configs=[triton.Config({"BLOCK": size}, num_warps=warps)
                              for size in (2048, 4096, 8192) for warps in (4, 8, 16)], key=["V"],
                     restore_value=["LOGITS"], do_bench=bench)   # tuning runs it again: the gradient is in place
    @triton.jit
    def _rows(LOGITS, stride, OUT, out_stride, LABELS, LOSS, V, SCALE, GRAD: tl.constexpr, BLOCK: tl.constexpr):
        row = tl.program_id(0).to(tl.int64)
        base = LOGITS + row * stride
        out = OUT + row * out_stride                           # the gradient: in place, or a compute-dtype buffer
        label = tl.load(LABELS + row)
        best = tl.full([BLOCK], float("-inf"), tl.float32)
        others = tl.zeros([BLOCK], tl.float32)                 # sum of exp(z_j - best) over the columns j != label
        for start in range(0, V, BLOCK):                       # online log-sum-exp, lane by lane
            columns = start + tl.arange(0, BLOCK)
            x = tl.load(base + columns, mask=columns < V, other=float("-inf")).to(tl.float32)
            new = tl.maximum(best, x)
            shift = tl.where(new == float("-inf"), 0.0, new)    # lanes past the vocabulary stay at 0
            term = tl.where(columns == label, 0.0, tl.exp(x - shift))
            others = others * tl.exp(best - shift) + term
            best = new
        top = tl.max(best, axis=0)
        rest = tl.sum(others * tl.exp(best - top), axis=0)    # R: the other columns, relative to the row's max
        picked = tl.load(base + label).to(tl.float32)
        lead = picked - top                                    # d <= 0
        a = tl.log(rest) - lead                                # loss = softplus(log R - d); R = 0 gives 0
        loss = tl.maximum(a, 0.0) + libdevice.log1p(tl.exp(-tl.abs(a)))
        tl.store(LOSS + row, loss)
        if GRAD:
            scale = tl.load(SCALE)
            lse = top + tl.log(tl.exp(lead) + rest)
            target = libdevice.expm1(-loss) * scale            # p_t - 1, exact where exp(-loss) rounds to 1
            for start in range(0, V, BLOCK):
                columns = start + tl.arange(0, BLOCK)
                x = tl.load(base + columns, mask=columns < V, other=0.0).to(tl.float32)
                grad = tl.where(columns == label, target, tl.exp(x - lse) * scale)
                tl.store(out + columns, grad.to(OUT.dtype.element_ty), mask=columns < V)


def chunk_rows(rows: int, hidden: int, vocab: int) -> int:
    from lora_memory import chunk_tokens
    return max(64, chunk_tokens(rows, hidden, vocab) * CHUNK_FACTOR)


class _LinearCrossEntropy(torch.autograd.Function):
    @staticmethod
    def forward(ctx, hidden, weight, bias, labels, index, scale, chunk, dtype, wide):
        h = hidden.index_select(0, index).to(dtype)
        y = labels.index_select(0, index)
        w = weight.to(dtype)
        b = None if bias is None else bias.to(dtype)
        need = (hidden.requires_grad, weight.requires_grad, bias is not None and bias.requires_grad)
        grad_rows = torch.empty_like(h) if need[0] else None
        grad_weight = torch.zeros(weight.shape, dtype=torch.float32, device=weight.device) if need[1] else None
        grad_bias = torch.zeros(bias.shape, dtype=torch.float32, device=bias.device) if need[2] else None
        losses = torch.empty(h.shape[0], dtype=torch.float32, device=h.device)
        grads = any(need)
        wide = wide and h.shape[0] > 0                  # fp32 logits: the gradient goes to its own 16-bit buffer
        buffer = torch.empty(min(chunk, h.shape[0]), w.shape[0], dtype=dtype, device=h.device) if wide and grads \
            else None
        for start in range(0, h.shape[0], chunk):
            part = h[start:start + chunk]
            if wide:                                    # the GEMM accumulates in fp32 and keeps it (no bf16 round)
                logits = torch.mm(part, w.t(), out_dtype=torch.float32) if b is None else \
                    torch.addmm(b, part, w.t(), out_dtype=torch.float32)
            else:
                logits = part @ w.t() if b is None else torch.addmm(b, part, w.t())
            grad = logits if buffer is None else buffer[:part.shape[0]]
            _rows[(part.shape[0],)](logits, logits.stride(0), grad, grad.stride(0), y[start:start + chunk],
                                    losses[start:start + chunk], logits.shape[1], scale, GRAD=grads)
            if need[0]:
                grad_rows[start:start + chunk] = grad @ w
            if need[1]:
                grad_weight += (grad.t() @ part).float()
            if need[2]:
                grad_bias += grad.float().sum(0)
        grad_hidden = None
        if need[0]:
            grad_hidden = torch.zeros_like(hidden)
            grad_hidden.index_copy_(0, index, grad_rows.to(hidden.dtype))
        empty = torch.empty(0)
        ctx.save_for_backward(*(t if t is not None else empty for t in (grad_hidden, grad_weight, grad_bias)))
        ctx.need, ctx.dtypes = need, (weight.dtype, None if bias is None else bias.dtype)
        return losses.sum() * scale[0]

    @staticmethod
    def backward(ctx, grad_output):
        grad_hidden, grad_weight, grad_bias = ctx.saved_tensors
        need = ctx.need
        return (grad_hidden * grad_output.to(grad_hidden.dtype) if need[0] else None,
                (grad_weight * grad_output).to(ctx.dtypes[0]) if need[1] else None,
                (grad_bias * grad_output).to(ctx.dtypes[1]) if need[2] else None,
                None, None, None, None, None, None)


def _compute_dtype(hidden: torch.Tensor) -> torch.dtype:
    if hidden.is_cuda and torch.is_autocast_enabled("cuda"):
        return torch.get_autocast_dtype("cuda")
    return hidden.dtype


def linear_cross_entropy(hidden: torch.Tensor, weight: torch.Tensor, labels: torch.Tensor,
                         bias: torch.Tensor | None = None, chunk: int = 0,
                         num_items_in_batch: int | torch.Tensor | None = None, wide: bool = False) -> torch.Tensor:
    """Cross-entropy of hidden @ weight.T (+ bias) against labels already aligned (IGNORE = not trained).
    wide: the logits kept in fp32 out of the GEMM (kernel fp32_logits), not rounded to the compute dtype."""
    flat_hidden = hidden.reshape(-1, hidden.shape[-1])
    flat_labels = labels.reshape(-1).to(flat_hidden.device)
    if libdevice is None or not triton_ok(flat_hidden, weight):
        fell_back("cross_entropy")
        from lora_loss import linear_cross_entropy as fallback
        return fallback(hidden, weight, labels, bias, chunk, 0, num_items_in_batch)
    index = (flat_labels != IGNORE).nonzero(as_tuple=True)[0]           # the call's one host sync
    scale = _scale(index.numel() if num_items_in_batch is None else num_items_in_batch, flat_hidden.device)
    chunk = int(chunk) or chunk_rows(flat_hidden.shape[0], flat_hidden.shape[1], weight.shape[0])
    dtype = _compute_dtype(flat_hidden)
    with torch.autocast("cuda", enabled=False):
        return _LinearCrossEntropy.apply(flat_hidden, weight, bias, flat_labels, index, scale, chunk, dtype,
                                         bool(wide) and dtype != torch.float32)


def _scale(denominator: int | float | torch.Tensor, device: torch.device) -> torch.Tensor:
    """[1 / max(denominator, 1)] in fp32 on the device, with no host read (a tensor stays on the device; a number
    is written by a fill kernel, not copied from the host)."""
    if torch.is_tensor(denominator):
        return denominator.to(device=device, dtype=torch.float32).reshape(1).clamp(min=1.0).reciprocal()
    return torch.full((1,), 1.0 / max(float(denominator), 1.0), dtype=torch.float32, device=device)
