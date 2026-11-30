"""
The q / k / v projections of an attention layer as ONE QLoRA GEMM: their 4-bit weights dequantised side by side
([Q + K + V] x H), their adapters one stacked A and one block-diagonal B, the output one [tokens x (Q + K + V)]
tensor that q, k and v are views of. The backward gets the three gradients back side by side (autograd's split
backward) and makes dx with one GEMM of K = Q + K + V (fp32 output when x is fp32: the fp32 residual stream),
where three projections make three GEMMs and two adds. The adapter gradients come out in fp32. LoRA dropout:
each adapter reads x through its own mask, made again from the call's seed in the backward (never stored), applied
inside the adapters' A products (dropout.dropped_matmul / dropped_grad / through_dropout_sum: one Triton kernel reads
x once for the three adapters; no dropped copy of x is written).

attention_forward replaces the forward of a Llama / Qwen2 / Qwen3 / Mistral attention module whose q / k / v
are peft LoRA layers around 4-bit Linears; the rest of the forward (attend: q / k norms when the family has them,
the rotary embedding, the cache, the attention implementation, o_proj) is the family's own code path, reproduced.
"""

from __future__ import annotations

import sys

import torch

from carlegid_kernels.dequant_cache import dense
from carlegid_kernels.dropout import dropped_grad, dropped_matmul, through_dropout_sum
from carlegid_kernels.qk_norm_rope import norm_rope
from carlegid_kernels.qlora_linear import FP32, _compute_dtype, _covered, _mm32, dropout_p, dropout_seed, is_qlora_layer

NAMES = ("q_proj", "k_proj", "v_proj")


def _block(bs, scales, dtype):
    rows, ranks = sum(b.shape[0] for b in bs), sum(b.shape[1] for b in bs)
    block = torch.zeros(rows, ranks, dtype=dtype, device=bs[0].device)
    row = rank = 0
    for b, scale in zip(bs, scales):
        block[row:row + b.shape[0], rank:rank + b.shape[1]] = (b * scale).to(dtype)
        row, rank = row + b.shape[0], rank + b.shape[1]
    return block


class _QLoRAGroup(torch.autograd.Function):
    @staticmethod
    def forward(ctx, x, a1, b1, a2, b2, a3, b3, weights, states, scales, dtype, ps=(0.0, 0.0, 0.0)):
        rows = x.reshape(-1, x.shape[-1])
        rows = rows if rows.dtype == dtype else rows.to(dtype)
        seed = dropout_seed(ps)
        ranks = (a1.shape[0], a2.shape[0], a3.shape[0])
        xa = dropped_matmul(rows, torch.cat([a1, a2, a3]).to(dtype), ps, seed, ranks)  # each through its own mask
        out = xa @ _block((b1, b2, b3), scales, dtype).t()
        out.addmm_(rows, dense(weights, states, dtype, rows.shape[0], a1).t())
        ctx.save_for_backward(rows, xa, a1, b1, a2, b2, a3, b3, *weights)
        ctx.states, ctx.scales, ctx.dtype, ctx.x_dtype, ctx.shape = states, scales, dtype, x.dtype, x.shape
        ctx.ps, ctx.seed = ps, seed
        return out.view(*x.shape[:-1], out.shape[-1])

    @staticmethod
    def backward(ctx, grad):
        rows, xa, a1, b1, a2, b2, a3, b3, *weights = ctx.saved_tensors
        dtype, scales = ctx.dtype, ctx.scales
        dy = grad.reshape(-1, grad.shape[-1])
        dy = dy if dy.dtype == dtype else dy.to(dtype)
        bs, as_ = (b1, b2, b3), (a1, a2, a3)
        ps, seed = ctx.ps, ctx.seed
        ranks = tuple(a.shape[0] for a in as_)
        dyb = dy @ _block(bs, scales, dtype)
        d_a = dropped_grad(dyb, rows, ps, seed, _mm32, ranks)
        grads, row, rank = [], 0, 0
        for a, b, scale in zip(as_, bs, scales):
            d_b = _mm32(dy[:, row:row + b.shape[0]].t(), xa[:, rank:rank + b.shape[1]]) * scale
            grads += [d_a[rank:rank + b.shape[1]].to(a.dtype), d_b.to(b.dtype)]
            row, rank = row + b.shape[0], rank + b.shape[1]
        dx = None
        if ctx.needs_input_grad[0]:
            full = dense(weights, ctx.states, dtype)
            wide = ctx.x_dtype == FP32
            # the adapters' part, each back through its own mask
            part = through_dropout_sum(dyb, torch.cat(as_).to(dtype), ps, seed, _mm32 if wide else torch.mm,
                                       FP32 if wide else dtype, ranks)
            dx = _mm32(dy, full, part) if wide else part.addmm_(dy, full).to(ctx.x_dtype)
            dx = dx.view(ctx.shape)
        return (dx, *grads, None, None, None, None, None)


def _adapters(attention, x):
    layers = [attention._modules.get(name) for name in NAMES]
    if not all(layer is not None and is_qlora_layer(layer) for layer in layers):
        return None
    found = []
    for layer in layers:
        name = _covered(layer, x, {})
        if not name or layer.base_layer.bias is not None:
            return None
        weight = layer.base_layer.weight
        found.append((layer.lora_A[name].weight, layer.lora_B[name].weight, weight, weight.quant_state,
                      float(layer.scaling[name]), dropout_p(layer, name)))
    return found


def project(attention, x):
    """[q | k | v] of x in one step, or None when a projection is not covered (bias, no adapter, ...)."""
    found = _adapters(attention, x)
    if found is None:
        return None
    dtype = _compute_dtype(attention.q_proj, x)
    flat = [t for a, b, *_ in found for t in (a, b)]
    with torch.autocast(x.device.type, enabled=False):
        return _QLoRAGroup.apply(x, *flat, tuple(f[2] for f in found), tuple(f[3] for f in found),
                                 tuple(f[4] for f in found), dtype, tuple(f[5] for f in found))


def attention_forward(self, hidden_states, position_embeddings, attention_mask=None, past_key_values=None,
                      **kwargs):
    qkv = project(self, hidden_states)
    if qkv is None:
        return self.carlegid_attention_fallback(hidden_states, position_embeddings, attention_mask,
                                                past_key_values=past_key_values, **kwargs)
    input_shape = hidden_states.shape[:-1]
    hidden_shape = (*input_shape, -1, self.head_dim)
    sizes = [self._modules[name].base_layer.out_features for name in NAMES]
    q, k, v = (part.view(hidden_shape) for part in qkv.split(sizes, -1))
    return attend(self, sys.modules[type(self).__module__], q, k, v, input_shape, position_embeddings,
                  attention_mask, past_key_values, **kwargs)


def attend(self, family, q, k, v, input_shape, position_embeddings, attention_mask, past_key_values, **kwargs):
    """The family's attention after the projections, q / k / v [B, T, H, D]: q / k norms and rotation (in one
    pass when qk_norm_rope is on), the cache, the attention implementation, o_proj."""
    q, k = norm_rope(self, family, q, k, position_embeddings)
    v = v.transpose(1, 2)
    if past_key_values is not None:
        k, v = past_key_values.update(k, v, self.layer_idx)
    from transformers.modeling_utils import ALL_ATTENTION_FUNCTIONS
    interface = ALL_ATTENTION_FUNCTIONS.get_interface(self.config._attn_implementation, family.eager_attention_forward)
    extra = {}
    if hasattr(self, "sliding_window"):                         # Qwen2 / Qwen3
        extra["sliding_window"] = self.sliding_window
    elif getattr(self.config, "model_type", "") == "mistral":
        extra["sliding_window"] = getattr(self.config, "sliding_window", None)
    dropout = 0.0 if not self.training else self.attention_dropout
    out, weights = interface(self, q, k, v, attention_mask, dropout=dropout,
                             scaling=self.scaling, **extra, **kwargs)
    out = out.reshape(*input_shape, -1).contiguous()
    return self.o_proj(out), weights
