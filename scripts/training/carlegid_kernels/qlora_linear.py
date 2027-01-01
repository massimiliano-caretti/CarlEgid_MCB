"""
A QLoRA projection in one autograd step: y = x W^T + s (x A^T) B^T with W the 4-bit base weight, written from the
maths of the layer (not from peft's or any other library's code path).

What the plain path (bitsandbytes' 4-bit matmul inside peft's LoRA layer) does in a step, and what this does instead:
  - the base output is cloned, the adapter output is made in its own buffer, scaled in a separate kernel and added
    in another one: here the adapter product is made first and the base GEMM ACCUMULATES on it (cuBLAS beta = 1),
    so there is one [tokens x out] buffer, no clone, no scale kernel, no add kernel;
  - the scale s is folded into B (r x out values, not tokens x out);
  - the backward makes dx the same way (the adapter part first, the base GEMM accumulating on it) and the adapter
    gradients with fp32 output from bf16 inputs (cuBLAS fp32 accumulation, rounded once to the fp32 parameter),
    where the plain path rounds them to bf16 first;
  - an fp32 input (the fp32 residual stream) is cast once, and its gradient comes back in fp32, so the gradients
    of q / k / v (or gate / up) add up in fp32 as they do in the plain path under autocast;
  - a projection that writes into the fp32 residual stream (o_proj; patch.py sets carlegid_wide_output) can give
    its output in fp32 straight from cuBLAS' fp32 accumulator, where the plain path rounds it to bf16 first.
LoRA dropout (peft's lora_dropout, nn.Dropout on the adapter's input only) is done here too: the mask is never stored.
Each call draws a seed from the CPU generator (torch.utils.checkpoint restores it when it replays a layer, so the
replay draws the same seed) and the mask is made again from it in the backward (dropout.py: in registers, one pass);
so no [tokens x in] mask is held per projection, and the fused steps stay on with dropout.
The 4-bit weight is dequantised in one Triton launch with the same bits as bitsandbytes' own kernel (nf4.py; that
kernel where Triton does not run), once in the forward and once in the backward, or taken from the cache of 16-bit
copies in idle VRAM when it holds it (dequant_cache.py). Everything else is plain PyTorch, so this runs wherever
bitsandbytes' 4-bit layer runs (CUDA, ROCm, XPU, CPU).

`fast_forward` replaces a peft LoRA Linear4bit's forward; any case it does not cover (adapters disabled or merged,
several active adapters, a dropout other than nn.Dropout, DoRA or another variant, per-sample adapter names) goes to
the original forward.
"""

from __future__ import annotations

import torch

from carlegid_kernels.dequant_cache import dense
from carlegid_kernels.dropout import (dropout_seed, dropped, dropped_grad, dropped_matmul,  # noqa: F401 - re-exported
                                      keep_mask, through_dropout, through_dropout_sum)

FP32 = torch.float32


def _mm32(a: torch.Tensor, b: torch.Tensor, add: torch.Tensor | None = None) -> torch.Tensor:
    """(add +) a @ b with an fp32 result from 16-bit inputs: cuBLAS' fp32 output where PyTorch offers it (CUDA,
    ROCm), else the same products of the 16-bit values in fp32."""
    if a.is_cuda:
        return torch.mm(a, b, out_dtype=FP32) if add is None else torch.addmm(add, a, b, out_dtype=FP32)
    product = a.float() @ b.float()
    return product if add is None else product + add


class _QLoRALinear(torch.autograd.Function):
    @staticmethod
    def forward(ctx, x, lora_a, lora_b, weight, state, bias, scale, dtype, wide, p=0.0):
        rows = x.reshape(-1, x.shape[-1])
        rows = rows if rows.dtype == dtype else rows.to(dtype)
        a = lora_a.to(dtype)
        b = (lora_b * scale).to(dtype)
        seed = dropout_seed((p,))
        xa = dropped_matmul(rows, a, (p,), seed)            # the mask applied inside the GEMM (dropout.py)
        if wide:                                              # fp32 output: added to the fp32 residual unrounded
            out = _mm32(xa, b.t())
            if bias is not None:
                out += bias.float()
            out = _mm32(rows, dense((weight,), (state,), dtype, rows.shape[0], lora_a).t(), out)
        else:
            out = xa @ b.t()
            if bias is not None:
                out += bias.to(dtype)
            out.addmm_(rows, dense((weight,), (state,), dtype, rows.shape[0], lora_a).t())
        ctx.save_for_backward(rows, xa, lora_a, lora_b, weight)
        ctx.state, ctx.scale, ctx.dtype, ctx.x_dtype, ctx.shape = state, scale, dtype, x.dtype, x.shape
        ctx.p, ctx.seed = p, seed
        return out.view(*x.shape[:-1], out.shape[-1])

    @staticmethod
    def backward(ctx, grad):
        rows, xa, lora_a, lora_b, weight = ctx.saved_tensors
        dtype, scale = ctx.dtype, ctx.scale
        dy = grad.reshape(-1, grad.shape[-1])
        dy = dy if dy.dtype == dtype else dy.to(dtype)
        a = lora_a.to(dtype)
        b = (lora_b * scale).to(dtype)
        dyb = dy @ b                                          # tokens x r
        dx = da = db = None
        if ctx.needs_input_grad[0]:
            full = dense((weight,), (ctx.state,), dtype)
            if ctx.x_dtype == FP32:
                dx = _mm32(dy, full, through_dropout_sum(dyb, a, (ctx.p,), ctx.seed, _mm32, FP32))
            else:
                dx = through_dropout_sum(dyb, a, (ctx.p,), ctx.seed, torch.mm, dtype).addmm_(dy, full).to(ctx.x_dtype)
            dx = dx.view(ctx.shape)
        if ctx.needs_input_grad[1]:
            da = dropped_grad(dyb, rows, (ctx.p,), ctx.seed, _mm32).to(lora_a.dtype)
        if ctx.needs_input_grad[2]:
            db = (_mm32(dy.t(), xa) * scale).to(lora_b.dtype)
        return dx, da, db, None, None, None, None, None, None, None


def reference(x, lora_a, lora_b, weight_full, bias, scale, dtype, keep=None, p=0.0):
    """The plain path's maths with the base weight already dequantised (the tests' reference); keep: the dropout's
    keep mask of the adapter input."""
    rows = x.to(dtype)
    out = rows @ weight_full.to(dtype).t()
    if bias is not None:
        out = out + bias.to(dtype)
    inner = rows if keep is None else torch.where(keep, rows * (1.0 / (1.0 - p)), 0.0).to(dtype)
    return out + (inner @ lora_a.to(dtype).t()) @ lora_b.to(dtype).t() * scale


def _compute_dtype(module, x: torch.Tensor) -> torch.dtype:
    kind = x.device.type
    if torch.is_autocast_enabled(kind):
        return torch.get_autocast_dtype(kind)
    if x.dtype in (torch.bfloat16, torch.float16):
        return x.dtype
    return getattr(module.base_layer, "compute_dtype", None) or module.base_layer.weight.quant_state.dtype


def _covered(module, x, kwargs) -> str:
    """The active adapter when the fused step reproduces the module exactly, else ''."""
    if module.disable_adapters or module.merged or kwargs.get("adapter_names") is not None:
        return ""
    active = [name for name in module.active_adapters if name in module.lora_A]
    if len(active) != 1 or active[0] in getattr(module, "lora_variant", {}):
        return ""
    name = active[0]
    if not isinstance(module.lora_dropout[name], (torch.nn.Identity, torch.nn.Dropout)):
        return ""
    if getattr(module.base_layer.weight, "quant_state", None) is None:
        return ""
    return name


def dropout_p(module, name: str) -> float:
    """The adapter's dropout probability now (0 in eval mode or without dropout)."""
    dropout = module.lora_dropout[name]
    return float(dropout.p) if isinstance(dropout, torch.nn.Dropout) and dropout.training else 0.0


def fast_forward(self, x: torch.Tensor, *args, **kwargs) -> torch.Tensor:
    name = _covered(self, x, kwargs) if not args else ""
    if not name:
        return self.carlegid_original_forward(x, *args, **kwargs)
    base = self.base_layer
    dtype = _compute_dtype(self, x)
    with torch.autocast(x.device.type, enabled=False):
        return _QLoRALinear.apply(x, self.lora_A[name].weight, self.lora_B[name].weight, base.weight,
                                  base.weight.quant_state, base.bias, float(self.scaling[name]), dtype,
                                  getattr(self, "carlegid_wide_output", False), dropout_p(self, name))


def is_qlora_layer(module) -> bool:
    """A peft LoRA layer around a bitsandbytes 4-bit Linear."""
    base = getattr(module, "base_layer", None)
    return hasattr(module, "lora_A") and hasattr(module, "lora_B") and \
        type(base).__name__ == "Linear4bit" and hasattr(getattr(base, "weight", None), "quant_state")
