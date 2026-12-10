"""
NF4 dequantisation of a bitsandbytes 4-bit weight in ONE Triton launch, giving the same bits as bitsandbytes'
dequantize_4bit (written from the format's definition, not from any library's kernel).

The format: each byte holds two 4-bit codes (the high nibble first), each code indexes a 16-value table (NF4 or FP4,
quant_state.code); every `blocksize` consecutive values share one scale (absmax). With double quantisation (the
"nested" state, bnb_4bit_use_double_quant) the scales are themselves stored as 8-bit codes: scale = table2[code] *
absmax2[block2] + offset, in fp32. The value is table[code] * scale in fp32, rounded once to the output dtype.

bitsandbytes does a nested weight in three launches and two passes over the scales (decode them to an fp32 tensor,
add the offset in place, then decode the nibbles) plus the Python around them; here the scale of each element is
decoded in registers next to its nibble. The two fp32 products are made with round-to-nearest multiplies that the
compiler can never fuse with the add into an FMA, so the scale has the same two roundings as bitsandbytes' and the
result is bit-for-bit the same (the tests check torch.equal on real NF4 weights).

Anything else (no Triton, CPU, ROCm, CARLEGID_KERNELS=fallback, an unusual layout) goes to bitsandbytes' own
dequantize_4bit: the same bits either way.
"""

from __future__ import annotations

import torch

from carlegid_kernels.runtime import fell_back, tl, triton, triton_ok

BLOCK = 2048                                       # output values per program (1 KB of packed codes)
WARPS = 4
DTYPES = (torch.bfloat16, torch.float16, torch.float32)

if triton is not None:
    from triton.language.extra.cuda import libdevice

    @triton.jit
    def _nf4(PACKED, ABSMAX, ABSMAX2, CODE2, OFFSET, CODE, OUT, n, SHIFT: tl.constexpr, SHIFT2: tl.constexpr,
             NESTED: tl.constexpr, BLOCK: tl.constexpr):
        index = tl.program_id(0) * BLOCK + tl.arange(0, BLOCK)            # int32: n < 2**31 (checked by the caller)
        inside = index < n
        byte = tl.load(PACKED + (index >> 1), mask=inside, other=0).to(tl.int32)
        nibble = (byte >> ((1 - (index & 1)) * 4)) & 15                    # even index: the high nibble
        block = index >> SHIFT
        if NESTED:
            q = tl.load(ABSMAX + block, mask=inside, other=0).to(tl.int32)
            scale = libdevice.mul_rn(tl.load(CODE2 + q), tl.load(ABSMAX2 + (block >> SHIFT2), mask=inside, other=0.0))
            scale = libdevice.add_rn(scale, tl.load(OFFSET))
        else:
            scale = tl.load(ABSMAX + block, mask=inside, other=0.0).to(tl.float32)
        value = libdevice.mul_rn(tl.load(CODE + nibble), scale)
        tl.store(OUT + index, value.to(OUT.dtype.element_ty), mask=inside)


def _log2(value: int) -> int:
    """log2 of a power of two, else -1."""
    value = int(value)
    return value.bit_length() - 1 if value > 0 and value & (value - 1) == 0 else -1


def _fits(weight: torch.Tensor, state, out: torch.Tensor | None) -> bool:
    if not triton_ok(weight) or _plan(weight, state) is None:
        return False
    return out is None or (out.dtype == state.dtype and out.numel() == _plan(weight, state)[0] and
                           out.is_contiguous() and out.device == weight.device)


def _on(tensor: torch.Tensor, device) -> torch.Tensor:
    return tensor if tensor.device == device else tensor.to(device)


def _plan(weight: torch.Tensor, state):
    """(values, the kernel's tensor arguments, its constants) for this weight, or None when the kernel does not
    cover it; worked out once per weight and kept on its quant state (a frozen weight's state does not change)."""
    key = (weight.data_ptr(), weight.device)
    held = getattr(state, "carlegid_nf4", None)
    if held is not None and held[0] == key:
        return held[1]
    plan = _make_plan(weight, state)
    state.carlegid_nf4 = (key, plan)
    return plan


def _make_plan(weight: torch.Tensor, state):
    if torch.version.hip is not None or weight.dtype != torch.uint8 or not weight.is_contiguous():
        return None
    if state.dtype not in DTYPES or state.quant_type not in ("nf4", "fp4") or _log2(state.blocksize) < 0:
        return None
    if state.code is None or state.code.numel() != 16 or weight.dim() == 2 and weight.shape[0] == 1 and \
            weight.shape[1] != 1:                     # bitsandbytes' transposed form: left to it
        return None
    n = 1
    for size in state.shape:
        n *= int(size)
    if n >= (1 << 31) or weight.numel() * 2 < n:
        return None
    device = weight.device
    code = _on(state.code.float(), device)
    if state.nested:
        inner = state.state2
        if _log2(inner.blocksize) < 0 or inner.code is None or inner.code.numel() != 256 or \
                state.absmax.dtype != torch.uint8 or inner.absmax.dtype != torch.float32:
            return None
        offset = state.offset if torch.is_tensor(state.offset) else torch.tensor(float(state.offset))
        tensors = (state.absmax, inner.absmax, _on(inner.code.float(), device),
                   _on(offset.reshape(1).float(), device), code)
        constants = {"SHIFT": _log2(state.blocksize), "SHIFT2": _log2(inner.blocksize), "NESTED": True}
    else:
        if state.absmax.dtype != torch.float32:
            return None
        tensors = (state.absmax, state.absmax, code, code, code)            # unused pointers when not nested
        constants = {"SHIFT": _log2(state.blocksize), "SHIFT2": 0, "NESTED": False}
    return n, tensors, constants


def dequantize(weight: torch.Tensor, state, out: torch.Tensor | None = None) -> torch.Tensor:
    """bitsandbytes' dequantize_4bit(weight, state[, out]): the [out x in] weight in state.dtype."""
    if not _fits(weight, state, out):
        fell_back("nf4")
        from bitsandbytes.functional import dequantize_4bit
        return dequantize_4bit(weight, state) if out is None else dequantize_4bit(weight, state, out=out)
    n, tensors, constants = _plan(weight, state)
    full = out if out is not None else torch.empty(tuple(state.shape), dtype=state.dtype, device=weight.device)
    _nf4[(triton.cdiv(n, BLOCK),)](weight, *tensors, full, n, **constants, BLOCK=BLOCK, num_warps=WARPS)
    return full
