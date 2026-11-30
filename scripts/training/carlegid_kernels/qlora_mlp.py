"""
The whole QLoRA MLP of the Llama / Qwen families in one autograd step: down(silu(gate(x)) * up(x)) with each
projection a 4-bit base weight plus its LoRA adapter (qlora_linear.py does one projection; this does the three).

What it changes against three separate projections and an activation:
  - gate and up are ONE GEMM: their 4-bit weights are dequantised side by side into one [2I x H] buffer, so the
    output is [g | u] in one [tokens x 2I] tensor, and their adapters are one [2r x H] A and a block-diagonal B;
  - silu(g) * u reads the two halves of that tensor (swiglu.halves_forward); it is not kept: the backward makes it
    again from g and u (one element-wise pass instead of tokens x I values held);
  - the backward writes [dg | du] over [g | u] (swiglu.halves_backward), which makes dx ONE GEMM with K = 2I
    against the same side-by-side weights (no second GEMM, no add), plus the adapters' part;
  - the adapter gradients come out of cuBLAS in fp32 (qlora_linear._mm32), dx in fp32 when x is fp32 (the fp32
    residual stream), and with carlegid_wide_output (patch.py, fp32_residual) the output too.
  - when a checkpointed layer is recomputed in the backward, the down projection's GEMM is skipped: its output
    is not needed there (the backward of the MLP needs its input, the activation, and its adapter product), so
    the recomputation does a quarter less of the layer's GEMM work; only for an MLP that patch.py marks
    carlegid_last_saver: the last op of its decoder layer that keeps tensors for the backward (the stock Llama /
    Qwen / Mistral layer, checkpointed one layer at a time), so nothing recomputed after it reads the output;
  - LoRA dropout: each adapter's own mask on its own input (gate and up on x, down on the activation), made again
    from the call's seed in the backward (qlora_linear.dropped), never stored; with dropout the gate and up
    adapters read x through different masks, so their A products are two small GEMMs instead of one.
Rounding points are those of the plain path (each projection's output rounded once to the compute dtype, the
activation in fp32 inside), so the numerics match it; the tests compare both on odd shapes.
"""

from __future__ import annotations

import torch

from carlegid_kernels.qlora_linear import (FP32, _compute_dtype, _covered, _dequantize, _mm32, dropout_p,
                                           dropout_seed, dropped, is_qlora_layer, through_dropout)
from carlegid_kernels.swiglu import halves_backward, halves_forward


def _side_by_side(weights, states, dtype, hidden):
    from bitsandbytes.functional import dequantize_4bit
    sizes = [state.shape[0] for state in states]
    full = torch.empty(sum(sizes), hidden, dtype=dtype, device=weights[0].device)
    start = 0
    for weight, state, size in zip(weights, states, sizes):
        part = full[start:start + size]
        if state.dtype == dtype:
            dequantize_4bit(weight, state, out=part)
        else:
            part.copy_(_dequantize(weight, state, dtype))
        start += size
    return full


def _block_b(b_gate, b_up, scales, dtype):
    """The block-diagonal B of the gate / up adapters, each block scaled: [2I x (r_gate + r_up)]."""
    rows, ranks = b_gate.shape[0] + b_up.shape[0], b_gate.shape[1] + b_up.shape[1]
    block = torch.zeros(rows, ranks, dtype=dtype, device=b_gate.device)
    block[:b_gate.shape[0], :b_gate.shape[1]] = (b_gate * scales[0]).to(dtype)
    block[b_gate.shape[0]:, b_gate.shape[1]:] = (b_up * scales[1]).to(dtype)
    return block


def recomputing() -> bool:
    """True inside the backward: a gradient-checkpointed layer is being run again only to get back what its
    backward needs (torch.utils.checkpoint, non-reentrant), and nothing reads that run's output."""
    return torch._C._current_graph_task_id() != -1            # (a Function's forward runs without grad mode)


class _QLoRAMLP(torch.autograd.Function):
    @staticmethod
    def forward(ctx, x, a_gate, b_gate, a_up, b_up, a_down, b_down, weights, states, scales, dtype, wide, last,
                ps=(0.0, 0.0, 0.0)):
        rows = x.reshape(-1, x.shape[-1])
        rows = rows if rows.dtype == dtype else rows.to(dtype)
        seed = dropout_seed(ps)
        if ps[0] > 0 or ps[1] > 0:                            # gate and up read x through their own masks
            xa = torch.cat([dropped(rows, ps[0], seed, 0) @ a_gate.to(dtype).t(),
                            dropped(rows, ps[1], seed, 1) @ a_up.to(dtype).t()], 1)
        else:
            xa = rows @ torch.cat([a_gate, a_up]).to(dtype).t()
        gu = xa @ _block_b(b_gate, b_up, scales, dtype).t()
        gu.addmm_(rows, _side_by_side(weights[:2], states[:2], dtype, rows.shape[1]).t())
        h = halves_forward(gu)
        ha = dropped(h, ps[2], seed, 2) @ a_down.to(dtype).t()
        ctx.save_for_backward(rows, xa, gu, ha, a_gate, b_gate, a_up, b_up, a_down, b_down, *weights)
        ctx.states, ctx.scales, ctx.dtype, ctx.x_dtype, ctx.shape = states, scales, dtype, x.dtype, x.shape
        ctx.ps, ctx.seed = ps, seed
        shape = (*x.shape[:-1], b_down.shape[0])
        if last and recomputing():                            # the output is never read: skip its GEMM
            return torch.empty(shape, dtype=FP32 if wide else dtype, device=x.device)
        if wide:                                              # fp32 output for the fp32 residual stream
            out = _mm32(h, _dequantize(weights[2], states[2], dtype).t(), _mm32(ha, (b_down * scales[2]).to(dtype).t()))
        else:
            out = ha @ (b_down * scales[2]).to(dtype).t()
            out.addmm_(h, _dequantize(weights[2], states[2], dtype).t())
        return out.view(shape)

    @staticmethod
    def backward(ctx, grad):
        rows, xa, gu, ha, a_gate, b_gate, a_up, b_up, a_down, b_down, *weights = ctx.saved_tensors
        dtype, scales, states, ps, seed = ctx.dtype, ctx.scales, ctx.states, ctx.ps, ctx.seed
        dy = grad.reshape(-1, grad.shape[-1])
        dy = dy if dy.dtype == dtype else dy.to(dtype)
        # down projection
        dyb = dy @ (b_down * scales[2]).to(dtype)
        h = halves_forward(gu)
        d_a_down = _mm32(dyb.t(), dropped(h, ps[2], seed, 2)).to(a_down.dtype)
        d_b_down = (_mm32(dy.t(), ha) * scales[2]).to(b_down.dtype)
        del h
        dh = through_dropout(dyb @ a_down.to(dtype), ps[2], seed, 2).addmm_(dy, _dequantize(weights[2], states[2], dtype))
        # the activation, then gate and up together
        dgu = halves_backward(dh, gu)
        del dh
        width, rank = b_gate.shape[0], b_gate.shape[1]
        d_b_gate = (_mm32(dgu[:, :width].t(), xa[:, :rank]) * scales[0]).to(b_gate.dtype)
        d_b_up = (_mm32(dgu[:, width:].t(), xa[:, rank:]) * scales[1]).to(b_up.dtype)
        dgu_b = dgu @ _block_b(b_gate, b_up, scales, dtype)
        masked = ps[0] > 0 or ps[1] > 0
        if masked:
            d_a_gate = _mm32(dgu_b[:, :rank].t(), dropped(rows, ps[0], seed, 0)).to(a_gate.dtype)
            d_a_up = _mm32(dgu_b[:, rank:].t(), dropped(rows, ps[1], seed, 1)).to(a_up.dtype)
        else:
            d_a = _mm32(dgu_b.t(), rows)
            d_a_gate, d_a_up = d_a[:rank].to(a_gate.dtype), d_a[rank:].to(a_up.dtype)
        dx = None
        if ctx.needs_input_grad[0]:
            full = _side_by_side(weights[:2], states[:2], dtype, rows.shape[1])
            wide = ctx.x_dtype == FP32
            mm = _mm32 if wide else torch.mm
            if masked:                                        # each adapter's part back through its own mask
                part = through_dropout(mm(dgu_b[:, :rank], a_gate.to(dtype)), ps[0], seed, 0)
                part += through_dropout(mm(dgu_b[:, rank:], a_up.to(dtype)), ps[1], seed, 1)
            else:
                part = mm(dgu_b, torch.cat([a_gate, a_up]).to(dtype))
            dx = _mm32(dgu, full, part) if wide else part.addmm_(dgu, full).to(ctx.x_dtype)
            dx = dx.view(ctx.shape)
        return dx, d_a_gate, d_b_gate, d_a_up, d_b_up, d_a_down, d_b_down, None, None, None, None, None, None, None


PROJECTIONS = ("gate_proj", "up_proj", "down_proj")


def _adapters(mlp, x):
    """The three (A, B, 4-bit weight, state, scale) when the fused step reproduces the MLP exactly, else None."""
    layers = [getattr(mlp, name, None) for name in PROJECTIONS]
    if not all(layer is not None and is_qlora_layer(layer) for layer in layers):
        return None
    if type(getattr(mlp, "act_fn", None)).__name__ not in ("SiLU", "SiLUActivation"):
        return None
    found = []
    for layer in layers:
        name = _covered(layer, x, {})
        if not name or layer.base_layer.bias is not None:
            return None
        weight = layer.base_layer.weight
        found.append((layer.lora_A[name].weight, layer.lora_B[name].weight, weight, weight.quant_state,
                      float(layer.scaling[name]), dropout_p(layer, name)))
    if found[0][0].shape[0] != found[1][0].shape[0]:
        return None
    return found


def fused_forward(self, x):
    found = _adapters(self, x)
    if found is None:
        return self.carlegid_mlp_fallback(x)
    dtype = _compute_dtype(self.gate_proj, x)
    (ag, bg, wg, sg, cg, pg), (au, bu, wu, su, cu, pu), (ad, bd, wd, sd, cd, pd) = found
    with torch.autocast(x.device.type, enabled=False):
        return _QLoRAMLP.apply(x, ag, bg, au, bu, ad, bd, (wg, wu, wd), (sg, su, sd), (cg, cu, cd), dtype,
                               getattr(self, "carlegid_wide_output", False),
                               getattr(self, "carlegid_last_saver", False), (pg, pu, pd))
