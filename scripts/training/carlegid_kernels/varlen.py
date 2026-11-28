"""
Padding-free training steps from padded batches: the right-padded rows of a batch become one packed row of only
their real tokens, and attention runs per example with a variable-length causal kernel. Nothing changes in the
maths: with right padding a real token never attends to a pad (causal order), each example keeps positions 0..n-1,
and the (token, next-token label) pairs are those of the padded batch (labels are shifted BEFORE packing, so the
last real token of a row keeps its pad / IGNORE target). Every token-wise layer (norms, projections, MLP) then does
the real tokens only, and attention needs no mask tensor.

Attention: torch.nn.attention.varlen.varlen_attn (FlashAttention's variable-length kernel inside PyTorch) where it
runs, else PyTorch's SDPA once per example (CPU, Mac, or a GPU without it). It is registered as the attention
implementation "carlegid_varlen" of the model; a call without the packed lengths (an evaluation, a generation) goes
to transformers' SDPA function with its usual mask, so only CarlEgid's packed training step takes the new path.
A batch that is not right-padded, or a model with sliding-window or dropout attention, is never packed.
"""

from __future__ import annotations

import torch

NAME = "carlegid_varlen"
_PACKED = {"on": False}                  # set while a packed forward builds its masks: it needs none


def _mask(*args, **kwargs):
    """transformers' SDPA mask, except for CarlEgid's packed forward (its attention reads the lengths instead)."""
    if _PACKED["on"]:
        return None
    from transformers.masking_utils import sdpa_mask
    return sdpa_mask(*args, **kwargs)


class packed_forward:
    """Context of one packed forward call (the masks are built in it; recomputed layers never build them)."""

    def __enter__(self):
        _PACKED["on"] = True
        return self

    def __exit__(self, *exc):
        _PACKED["on"] = False
        return False


def _kernel():
    try:
        from torch.nn.attention.varlen import varlen_attn
    except ImportError:                                      # pragma: no cover - older torch
        return None
    return varlen_attn


def _per_example(q, k, v, starts, scale):
    """[tokens, heads, dim] attention example by example (the fallback)."""
    groups = q.shape[1] // k.shape[1]
    out = torch.empty_like(q)
    bounds = starts.tolist()
    for begin, end in zip(bounds[:-1], bounds[1:]):
        qq = q[begin:end].transpose(0, 1)[None]
        kk = k[begin:end].repeat_interleave(groups, 1).transpose(0, 1)[None]
        vv = v[begin:end].repeat_interleave(groups, 1).transpose(0, 1)[None]
        out[begin:end] = torch.nn.functional.scaled_dot_product_attention(qq, kk, vv, is_causal=True,
                                                                          scale=scale)[0].transpose(0, 1)
    return out


def packed_attention(q, k, v, starts, longest, scale):
    """Causal attention of the packed examples; q [tokens, heads, dim], k / v [tokens, kv heads, dim]."""
    kernel = _kernel()
    if kernel is not None and q.is_cuda and q.dtype in (torch.bfloat16, torch.float16):
        return kernel(q, k, v, starts, starts, longest, longest, scale=scale, window_size=(-1, 0))
    return _per_example(q, k, v, starts, scale)


def attention(module, query, key, value, attention_mask, dropout=0.0, scaling=None, sliding_window=None, **kwargs):
    """transformers' attention interface: [batch, heads, tokens, dim] in, ([batch, tokens, heads, dim], None) out."""
    starts = kwargs.get("cu_seq_lens_q")
    if starts is None:
        from transformers.integrations.sdpa_attention import sdpa_attention_forward
        return sdpa_attention_forward(module, query, key, value, attention_mask, dropout=dropout, scaling=scaling,
                                      sliding_window=sliding_window, **kwargs)
    q, k, v = (t[0].transpose(0, 1) for t in (query, key, value))
    if q.dtype != v.dtype or k.dtype != v.dtype:                # fp32 rotary output under autocast
        dtype = torch.get_autocast_dtype("cuda") if torch.is_autocast_enabled("cuda") else v.dtype
        q, k, v = q.to(dtype), k.to(dtype), v.to(dtype)
    out = packed_attention(q, k, v, starts, int(kwargs["max_length_q"]), scaling)
    return out[None], None


def register(model) -> bool:
    """Makes "carlegid_varlen" the model's attention (its unpacked calls stay transformers' SDPA)."""
    from transformers import AttentionInterface
    from transformers.masking_utils import ALL_MASK_ATTENTION_FUNCTIONS
    config = getattr(model, "config", None)
    text = getattr(config, "text_config", None) or config
    if getattr(text, "sliding_window", None) and getattr(text, "use_sliding_window", True):
        return False
    if float(getattr(text, "attention_dropout", 0.0) or 0.0) > 0.0:
        return False
    if getattr(text, "_attn_implementation", "") not in ("sdpa", NAME):
        return False
    AttentionInterface.register(NAME, attention)
    ALL_MASK_ATTENTION_FUNCTIONS.register(NAME, _mask)
    for item in {id(c): c for c in (config, text)}.values():
        item._attn_implementation = NAME
    return True


def right_padded(mask: torch.Tensor) -> torch.Tensor:
    """Per row: True when its ones are a prefix (real tokens first, padding after)."""
    lengths = mask.sum(-1, keepdim=True)
    return (mask.bool() == (torch.arange(mask.shape[-1], device=mask.device) < lengths)).all(-1)


def pack(inputs: dict, shifted: torch.Tensor) -> tuple[dict, torch.Tensor] | None:
    """(packed model inputs, packed shifted labels), or None when the batch cannot be packed exactly."""
    ids, mask = inputs.get("input_ids"), inputs.get("attention_mask")
    if ids is None or ids.dim() != 2 or any(inputs.get(k) is not None for k in ("position_ids", "inputs_embeds")):
        return None
    if mask is None:
        mask = torch.ones_like(ids)
    if not bool(right_padded(mask).all()):
        return None
    lengths = mask.sum(-1)
    keep = mask.reshape(-1).bool()
    positions = torch.arange(ids.shape[1], device=ids.device).expand_as(ids).reshape(-1)[keep]
    starts = torch.zeros(lengths.numel() + 1, dtype=torch.int32, device=ids.device)
    starts[1:] = lengths.cumsum(0)
    packed = {"input_ids": ids.reshape(-1)[keep][None], "position_ids": positions[None], "cu_seq_lens_q": starts,
              "cu_seq_lens_k": starts, "max_length_q": int(lengths.max()), "max_length_k": int(lengths.max())}
    return packed, shifted.reshape(-1)[keep]
