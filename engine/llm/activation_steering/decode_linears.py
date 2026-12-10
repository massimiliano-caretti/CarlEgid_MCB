"""
INF-7: the linear layers of the own decode loop (decode_loop.py), each turned once into a plain callable.

  nn.Linear            F.linear on its weight and bias (what its forward does)
  bitsandbytes 4-bit   INF-7, "the 4-bit GEMV called directly": for one token, bitsandbytes' gemv_4bit op with the
                       double-quantised scales decoded ONCE at build time (bnb.matmul_4bit decodes them on every
                       call, and the newer releases route one token through their GEMM); checked once against
                       bnb.matmul_4bit on a random row, else matmul_4bit is kept. Several tokens (the prompt):
                       the module itself
  peft LoRA            the base layer's callable + B(A(x)) * scaling per active adapter, as peft computes it (eval:
                       no dropout); DoRA or a merged layer of another kind raises Unsupported
Anything else is called as a module (correct, perhaps not capturable in a CUDA graph: the capture then fails and the
loop falls back, logged once).
"""

from __future__ import annotations

from typing import Callable

import torch
import torch.nn.functional as F

Linear = Callable[[torch.Tensor], torch.Tensor]
BNB_CLASSES = ("Linear4bit", "LinearNF4", "LinearFP4")


class Unsupported(RuntimeError):
    """A model or a layer the own decode loop does not cover: the current path answers instead."""


def one_row(x: torch.Tensor) -> bool:
    return x.numel() == x.shape[-1]


def dense(module: torch.nn.Linear) -> Linear:
    weight, bias = module.weight, module.bias
    return lambda x: F.linear(x, weight, bias)


def nf4(module) -> Linear:
    """A bitsandbytes 4-bit layer: one token through gemv_4bit with the scales decoded once."""
    import bitsandbytes as bnb
    weight = module.weight
    state = weight.quant_state
    op = getattr(getattr(torch.ops, "bitsandbytes", None), "gemv_4bit", None)
    compute = getattr(module, "compute_dtype", None)
    bias = module.bias

    def through_module(x: torch.Tensor) -> torch.Tensor:
        return module(x)

    if op is None or state is None or len(getattr(state, "shape", ())) != 2 or not weight.is_cuda:
        return through_module
    absmax = state.absmax
    if state.nested:
        absmax = bnb.functional.dequantize_blockwise(state.absmax, state.state2) + state.offset
    shape, code, blocksize = list(state.shape), state.code, state.blocksize
    packed = weight.data

    def direct(x: torch.Tensor) -> torch.Tensor:
        if not one_row(x):
            return module(x)
        source = x.dtype
        if compute is not None and x.dtype != compute:
            x = x.to(compute)
        y = op.default(x, packed, shape, absmax, code, blocksize)
        if bias is not None:
            y = y + bias.to(y.dtype)
        return y.to(source)

    probe = torch.randn((1, 1, int(shape[1])), dtype=compute or torch.bfloat16, device=weight.device)
    expected = bnb.matmul_4bit(probe, weight.t(), quant_state=state, bias=bias)
    got = direct(probe)
    error = float((got.float() - expected.float()).norm() / expected.float().norm().clamp_min(1e-6))
    return direct if error < 2e-2 else through_module


def lora(module, base: Linear) -> Linear:
    """peft's LoRA layer: base(x) + sum of B(A(x)) * scaling over the active adapters, in the adapters' dtype."""
    if getattr(module, "disable_adapters", False) or getattr(module, "merged", False):
        return base
    terms = []
    for name in module.active_adapters:
        if name not in module.lora_A:
            continue
        if (getattr(module, "use_dora", {}) or {}).get(name):
            raise Unsupported("a DoRA adapter")
        a, b = module.lora_A[name], module.lora_B[name]
        terms.append((a.weight, a.bias, b.weight, b.bias, float(module.scaling[name])))

    def forward(x: torch.Tensor) -> torch.Tensor:
        y = base(x)
        result_dtype = y.dtype
        for a_weight, a_bias, b_weight, b_bias, scaling in terms:
            low = F.linear(x.to(a_weight.dtype), a_weight, a_bias)
            y = y + F.linear(low, b_weight, b_bias) * scaling
        return y.to(result_dtype)
    return forward


def is_lora(module) -> bool:
    return hasattr(module, "base_layer") and hasattr(module, "lora_A") and hasattr(module, "lora_B")


def is_nf4(module) -> bool:
    return type(module).__name__ in BNB_CLASSES and hasattr(getattr(module, "weight", None), "quant_state")


def build(module) -> Linear:
    """The callable of one linear layer."""
    if is_lora(module):
        return lora(module, build(module.base_layer))
    if is_nf4(module):
        return nf4(module)
    if type(module) is torch.nn.Linear:
        return dense(module)
    return module
