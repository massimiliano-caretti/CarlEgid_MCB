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
"""

from __future__ import annotations

import torch

from carlegid_kernels.runtime import bench, tl, triton, triton_ok

IGNORE = -100
CHUNK_FACTOR = 4                 # rows x the rule of lora_memory.chunk_tokens: one bf16 buffer, not fp32 + grad

if triton is not None:
    @triton.autotune(configs=[triton.Config({"BLOCK": size}, num_warps=warps)
                              for size in (2048, 4096, 8192) for warps in (4, 8, 16)], key=["V"],
                     restore_value=["LOGITS"], do_bench=bench)   # tuning runs it again: the gradient is in place
    @triton.jit
    def _rows(LOGITS, stride, LABELS, LOSS, V, scale, GRAD: tl.constexpr, BLOCK: tl.constexpr):
        row = tl.program_id(0).to(tl.int64)
        base = LOGITS + row * stride
        label = tl.load(LABELS + row)
        best = tl.full([BLOCK], float("-inf"), tl.float32)
        total = tl.zeros([BLOCK], tl.float32)
        for start in range(0, V, BLOCK):                       # online log-sum-exp, lane by lane
            columns = start + tl.arange(0, BLOCK)
            x = tl.load(base + columns, mask=columns < V, other=float("-inf")).to(tl.float32)
            new = tl.maximum(best, x)
            shift = tl.where(new == float("-inf"), 0.0, new)    # lanes past the vocabulary stay at 0
            total = total * tl.exp(best - shift) + tl.exp(x - shift)
            best = new
        top = tl.max(best, axis=0)
        lse = top + tl.log(tl.sum(total * tl.exp(best - top), axis=0))
        picked = tl.load(base + label).to(tl.float32)
        tl.store(LOSS + row, lse - picked)
        if GRAD:
            for start in range(0, V, BLOCK):
                columns = start + tl.arange(0, BLOCK)
                x = tl.load(base + columns, mask=columns < V, other=0.0).to(tl.float32)
                grad = tl.exp(x - lse) * scale
                grad = tl.where(columns == label, grad - scale, grad)
                tl.store(base + columns, grad.to(LOGITS.dtype.element_ty), mask=columns < V)


def chunk_rows(rows: int, hidden: int, vocab: int) -> int:
    from lora_memory import chunk_tokens
    return max(64, chunk_tokens(rows, hidden, vocab) * CHUNK_FACTOR)


class _LinearCrossEntropy(torch.autograd.Function):
    @staticmethod
    def forward(ctx, hidden, weight, bias, labels, scale, chunk, dtype):
        rows = labels != IGNORE
        index = rows.nonzero(as_tuple=True)[0]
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
        for start in range(0, h.shape[0], chunk):
            part = h[start:start + chunk]
            logits = part @ w.t() if b is None else torch.addmm(b, part, w.t())
            _rows[(part.shape[0],)](logits, logits.stride(0), y[start:start + chunk], losses[start:start + chunk],
                                    logits.shape[1], scale, GRAD=grads)
            if need[0]:
                grad_rows[start:start + chunk] = logits @ w
            if need[1]:
                grad_weight += (logits.t() @ part).float()
            if need[2]:
                grad_bias += logits.float().sum(0)
        grad_hidden = None
        if need[0]:
            grad_hidden = torch.zeros_like(hidden)
            grad_hidden.index_copy_(0, index, grad_rows.to(hidden.dtype))
        empty = torch.empty(0)
        ctx.save_for_backward(*(t if t is not None else empty for t in (grad_hidden, grad_weight, grad_bias)))
        ctx.need, ctx.dtypes = need, (weight.dtype, None if bias is None else bias.dtype)
        return losses.sum() * scale

    @staticmethod
    def backward(ctx, grad_output):
        grad_hidden, grad_weight, grad_bias = ctx.saved_tensors
        need = ctx.need
        return (grad_hidden * grad_output.to(grad_hidden.dtype) if need[0] else None,
                (grad_weight * grad_output).to(ctx.dtypes[0]) if need[1] else None,
                (grad_bias * grad_output).to(ctx.dtypes[1]) if need[2] else None,
                None, None, None, None)


def _compute_dtype(hidden: torch.Tensor) -> torch.dtype:
    if hidden.is_cuda and torch.is_autocast_enabled("cuda"):
        return torch.get_autocast_dtype("cuda")
    return hidden.dtype


def linear_cross_entropy(hidden: torch.Tensor, weight: torch.Tensor, labels: torch.Tensor,
                         bias: torch.Tensor | None = None, chunk: int = 0,
                         num_items_in_batch: int | torch.Tensor | None = None) -> torch.Tensor:
    """Cross-entropy of hidden @ weight.T (+ bias) against labels already aligned (IGNORE = not trained)."""
    flat_hidden = hidden.reshape(-1, hidden.shape[-1])
    flat_labels = labels.reshape(-1).to(flat_hidden.device)
    if not triton_ok(flat_hidden, weight):
        from lora_loss import linear_cross_entropy as fallback
        return fallback(hidden, weight, labels, bias, chunk, 0, num_items_in_batch)
    if num_items_in_batch is not None:
        denominator = float(num_items_in_batch.item() if torch.is_tensor(num_items_in_batch) else num_items_in_batch)
    else:
        denominator = float((flat_labels != IGNORE).sum().item())
    scale = 1.0 / max(denominator, 1.0)
    chunk = int(chunk) or chunk_rows(flat_hidden.shape[0], flat_hidden.shape[1], weight.shape[0])
    dtype = _compute_dtype(flat_hidden)
    with torch.autocast("cuda", enabled=False):
        return _LinearCrossEntropy.apply(flat_hidden, weight, bias, flat_labels, scale, chunk, dtype)
