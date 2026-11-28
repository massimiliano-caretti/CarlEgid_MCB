"""
The q / k / v projections of an attention layer as ONE QLoRA GEMM: their 4-bit weights dequantised side by side
([Q + K + V] x H), their adapters one stacked A and one block-diagonal B, the output one [tokens x (Q + K + V)]
tensor that q, k and v are views of. The backward gets the three gradients back side by side (autograd's split
backward) and makes dx with one GEMM of K = Q + K + V (fp32 output when x is fp32: the fp32 residual stream),
where three projections make three GEMMs and two adds. The adapter gradients come out in fp32.

attention_forward replaces the forward of a Llama / Qwen2 / Qwen3 / Mistral attention module whose q / k / v
are peft LoRA layers around 4-bit Linears; the rest of the forward (q / k norms when the family has them, the
rotary embedding, the cache, the attention implementation, o_proj) is the family's own code path, reproduced.
"""

from __future__ import annotations

import sys

import torch

from carlegid_kernels.qlora_linear import FP32, _compute_dtype, _covered, _mm32, is_qlora_layer
from carlegid_kernels.qlora_mlp import _side_by_side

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
    def forward(ctx, x, a1, b1, a2, b2, a3, b3, weights, states, scales, dtype):
        rows = x.reshape(-1, x.shape[-1])
        rows = rows if rows.dtype == dtype else rows.to(dtype)
        a = torch.cat([a1, a2, a3]).to(dtype)
        xa = rows @ a.t()
        out = xa @ _block((b1, b2, b3), scales, dtype).t()
        out.addmm_(rows, _side_by_side(weights, states, dtype, rows.shape[1]).t())
        ctx.save_for_backward(rows, xa, a1, b1, a2, b2, a3, b3, *weights)
        ctx.states, ctx.scales, ctx.dtype, ctx.x_dtype, ctx.shape = states, scales, dtype, x.dtype, x.shape
        return out.view(*x.shape[:-1], out.shape[-1])

    @staticmethod
    def backward(ctx, grad):
        rows, xa, a1, b1, a2, b2, a3, b3, *weights = ctx.saved_tensors
        dtype, scales = ctx.dtype, ctx.scales
        dy = grad.reshape(-1, grad.shape[-1])
        dy = dy if dy.dtype == dtype else dy.to(dtype)
        bs, as_ = (b1, b2, b3), (a1, a2, a3)
        dyb = dy @ _block(bs, scales, dtype)
        d_a = _mm32(dyb.t(), rows)
        grads, row, rank = [], 0, 0
        for a, b, scale in zip(as_, bs, scales):
            d_b = _mm32(dy[:, row:row + b.shape[0]].t(), xa[:, rank:rank + b.shape[1]]) * scale
            grads += [d_a[rank:rank + b.shape[1]].to(a.dtype), d_b.to(b.dtype)]
            row, rank = row + b.shape[0], rank + b.shape[1]
        dx = None
        if ctx.needs_input_grad[0]:
            a = torch.cat(as_).to(dtype)
            full = _side_by_side(weights, ctx.states, dtype, rows.shape[1])
            if ctx.x_dtype == FP32:
                dx = _mm32(dy, full, _mm32(dyb, a))
            else:
                dx = (dyb @ a).addmm_(dy, full).to(ctx.x_dtype)
            dx = dx.view(ctx.shape)
        return (dx, *grads, None, None, None, None)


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
                      float(layer.scaling[name])))
    return found


def project(attention, x):
    """[q | k | v] of x in one step, or None when a projection is not covered (bias, dropout, no adapter)."""
    found = _adapters(attention, x)
    if found is None:
        return None
    dtype = _compute_dtype(attention.q_proj, x)
    flat = [t for a, b, *_ in found for t in (a, b)]
    with torch.autocast(x.device.type, enabled=False):
        return _QLoRAGroup.apply(x, *flat, tuple(f[2] for f in found), tuple(f[3] for f in found),
                                 tuple(f[4] for f in found), dtype)


def attention_forward(self, hidden_states, position_embeddings, attention_mask=None, past_key_values=None,
                      **kwargs):
    qkv = project(self, hidden_states)
    if qkv is None:
        return self.carlegid_attention_fallback(hidden_states, position_embeddings, attention_mask,
                                                past_key_values=past_key_values, **kwargs)
    family = sys.modules[type(self).__module__]
    input_shape = hidden_states.shape[:-1]
    hidden_shape = (*input_shape, -1, self.head_dim)
    sizes = [self._modules[name].base_layer.out_features for name in NAMES]
    q, k, v = (part.view(hidden_shape) for part in qkv.split(sizes, -1))
    if "q_norm" in self._modules:
        q, k = self.q_norm(q), self.k_norm(k)
    q, k, v = q.transpose(1, 2), k.transpose(1, 2), v.transpose(1, 2)
    cos, sin = position_embeddings
    q, k = family.apply_rotary_pos_emb(q, k, cos, sin)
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
