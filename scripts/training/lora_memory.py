"""
Memory and disk estimates of a LoRA run (used by train_lora.py's plan; pure arithmetic, no torch).

The logits term follows the loss path: the plain HF loss keeps the full token x vocab logits in the model's dtype,
their fp32 copy and its gradient; the chunked loss (lora_loss.py, I213 A1) keeps one chunk of fp32 logits and its
gradient plus the fp32-free gradient of the head's input. The recomputation term (A2) adds, for every decoder layer
that is NOT recomputed in the backward, that layer's working activations; the offload term takes away, for every
recomputed layer whose checkpointed input carlegid_triton moves to pinned RAM, that input.
"""

from __future__ import annotations

import math

MB = 1024 * 1024
CUDA_OVERHEAD_MB = 900              # CUDA context, cuBLAS workspaces, allocator fragmentation
WORKING_FACTOR = 34                 # bytes per token x hidden of one decoder layer's saved activations (bf16)
# carlegid_triton saves less per layer (fused MLP / QKV steps, no copies of the activation, varlen attention, no
# dropout mask): measured 2026-11-30, Qwen3-1.7B QLoRA, 2048 tokens, 100 MiB a layer in the bench, 108 in the
# worker (dropout 0.05: 5216 MB with 28 layers kept, 2178 with none), 116 on chat data = 12.5-14.5 bytes per
# token x hidden; 15 keeps a margin
OWN_KERNELS_WORKING_FACTOR = 15
RECOMPUTE_MARGIN = 0.8              # selective recomputation spends at most this share of the room left
# Offload by budget (I213 A2, carlegid_triton): moving a recomputed layer's checkpointed input to RAM frees only part
# of it at the peak (measured 2026-11-30, Qwen3-1.7B, 2048 tokens: 6.4-6.5 MB of its 8 MB with layers kept), while a
# kept layer costs ~100 MB for ~1% speed and moving ~17 inputs costs 0-2.5%: under a capped budget the plan with
# the offload (6 kept, 17 moved) ran as fast as the plan without it (4 kept) with ~100 MB more memory. OFF: the plan
# keeps what fits without moving inputs (docs/research/2026-11-30-trk2-E.md); recompute_plan(offload=True) is kept.
OFFLOAD_BY_BUDGET = False
OFFLOAD_SHARE = 0.8                 # the share of a moved input the peak really loses (measured 0.8)
OUTER_MODULES = ("lm_head", "embed_tokens")   # adapted once (vocab x hidden), not per decoder layer
DORA_WIDTH = 5.5                    # DoRA: the widest adapted matrix ~ hidden x (this x hidden), bf16, x2 (W + BA)
# Bytes per base parameter: "none" 16-bit, "4bit" the plan's own QLoRA (NF4 + double quantisation), and the FEAT-16
# variants (hyperparams.QUANTIZATIONS): 4-bit scales in fp32 without double quantisation add 32 bits per block of 64
# (0.5 bit a weight against 0.127), int8 is one byte a weight plus a scale per row; the parts left in 16 bits
# (embeddings, norms, head) are inside the margin
BASE_BYTES = {"none": 2.0, "4bit": 0.55, "nf4_dq": 0.55, "fp4_dq": 0.55, "nf4": 0.6, "fp4": 0.6, "int8": 1.1}


def chunk_tokens(tokens: int, hidden: int, vocab: int) -> int:
    """Same rule as lora_loss.chunk_tokens (kept torch-free here): a chunk of logits ~ the batch's hidden states."""
    chunks = max(1, math.ceil(vocab / max(1, hidden)))
    size = max(1, math.ceil(max(1, tokens) / chunks))
    return min(max(1, tokens), 1 << (size - 1).bit_length())


def logits_bytes(tokens: int, hidden: int, vocab: int, chunked: bool) -> float:
    """Peak bytes of the loss: full logits (fp32 + gradient, x2 margin as before) or one chunk + d hidden."""
    if not chunked:
        return tokens * vocab * 4 * 2
    chunk = chunk_tokens(tokens, hidden, vocab)
    return chunk * vocab * 4 * 2 + tokens * hidden * 2


def layer_working_bytes(model, tokens: int, backend: str = "") -> float:
    """One decoder layer's activations kept for the backward when it is not recomputed (per backend: CarlEgid's
    kernels keep fewer)."""
    factor = OWN_KERNELS_WORKING_FACTOR if backend == "carlegid_triton" else WORKING_FACTOR
    return tokens * model.hidden * 2 * factor


def input_bytes(model, tokens: int) -> float:
    """What moving one recomputed layer's checkpointed input (the residual stream, bf16) to RAM frees at the peak."""
    return tokens * model.hidden * 2 * OFFLOAD_SHARE


def offloadable(n_layers: int, kept: int) -> int:
    """The layers whose input the offload may move: the recomputed ones, never the last layer (lora_recompute)."""
    return max(0, n_layers - kept - (1 if kept == 0 else 0))


def lora_params(model, rank: int, targets=None) -> float:
    """Adapter parameters: q,k,v,o,gate,up,down per layer (dims ~ hidden) by default, else the targets named."""
    if targets is None or targets == "all-linear":
        return rank * model.hidden * 2 * 7 * model.n_layers
    inner = [name for name in targets if name.rsplit(".", 1)[-1] not in OUTER_MODULES]
    outer = len(targets) - len(inner)
    return rank * model.hidden * 2 * len(inner) * model.n_layers + outer * rank * (model.vocab + model.hidden)


def dora_bytes(model) -> float:
    """DoRA's extra peak: the weight-norm copy of the widest adapted matrix (bf16, W and W + BA)."""
    return model.hidden * model.hidden * DORA_WIDTH * 2 * 2


def estimate_mb(model, quant: str, seq_len: int, batch: int, rank: int, chunked: bool = False,
                full_layers: int = 0, targets=None, dora: bool = False, backend: str = "", offload_layers: int = 0) -> int:
    """
    Rough peak VRAM of LoRA training with gradient checkpointing (weights + adapter state + activations + logits);
    full_layers = decoder layers kept without recomputation (selective recomputation); offload_layers = recomputed
    layers whose input is in RAM (carlegid_triton); targets / dora: UNS-4.
    """
    params = model.params_b * 1e9
    weights = params * BASE_BYTES.get(quant, 2.0)
    adapter = lora_params(model, rank, targets)
    adapter_state = adapter * 16                                      # weights, grads, Adam moments (fp32)
    tokens = seq_len * batch
    activations = tokens * model.hidden * model.n_layers * 2 * 2      # checkpointed layer inputs (bf16) x2 margin
    working = layer_working_bytes(model, tokens)                      # one layer recomputed during backward
    kept = layer_working_bytes(model, tokens, backend) * max(0, min(full_layers, model.n_layers))
    kept -= input_bytes(model, tokens) * max(0, min(offload_layers, offloadable(model.n_layers, full_layers)))
    logits = logits_bytes(tokens, model.hidden, model.vocab, chunked)
    extra = dora_bytes(model) if dora else 0
    return int((weights + adapter_state + activations + working + kept + logits + extra) / MB) + CUDA_OVERHEAD_MB


def layers_without_recompute(model, seq_len: int, batch: int, need_mb: int, budget_mb: int, backend: str = "") -> int:
    """
    Selective recomputation: how many decoder layers fit WITHOUT being recomputed in the room the plan leaves
    (budget - estimate with every layer recomputed), at most RECOMPUTE_MARGIN of that room, at most all layers.
    """
    room = (budget_mb - need_mb) * MB * RECOMPUTE_MARGIN
    per_layer = layer_working_bytes(model, seq_len * batch, backend)
    if room <= 0 or per_layer <= 0:
        return 0
    return int(min(model.n_layers, room // per_layer))


def recompute_plan(model, seq_len: int, batch: int, need_mb: int, budget_mb: int, backend: str = "",
                   offload: bool = False) -> tuple[int, int]:
    """
    (layers kept without recomputation, recomputed layers whose input moves to RAM) in the room the plan leaves.
    Without the offload: layers_without_recompute, none moved. With it (carlegid_triton): the most layers kept that
    fit once the inputs of the first recomputed layers are moved, and only as many moved as that needs; with no
    layer kept, every input it may move (the floor an out-of-memory retreat goes back to).
    """
    if not offload:
        return layers_without_recompute(model, seq_len, batch, need_mb, budget_mb, backend), 0
    room = max(0.0, (budget_mb - need_mb) * MB * RECOMPUTE_MARGIN)
    tokens = seq_len * batch
    per_layer, per_input = layer_working_bytes(model, tokens, backend), input_bytes(model, tokens)
    if per_layer <= 0 or per_input <= 0:
        return 0, 0
    for kept in range(model.n_layers, 0, -1):
        short = kept * per_layer - room
        moved = 0 if short <= 0 else math.ceil(short / per_input)
        if moved <= offloadable(model.n_layers, kept):
            return kept, moved
    return 0, offloadable(model.n_layers, 0)


def estimate_disk_mb(model, rank: int, keep: int = 2, targets=None) -> tuple[int, int]:
    """
    (the disk the run writes, what it still writes after a checkpoint): `keep` checkpoints (adapter fp32 + its Adam
    moments + tokenizer and trainer state), the adapter, the merged 16-bit model and a 4-bit GGUF of it (upper bound).
    """
    params = lora_params(model, rank, targets)
    adapter = params * 4 / MB
    checkpoint = params * 12 / MB + 50
    outputs = adapter + model.params_b * 1e9 * (2.0 + 0.6) / MB
    return int(max(1, keep) * checkpoint + outputs), int(outputs)
