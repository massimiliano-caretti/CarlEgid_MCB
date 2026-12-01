"""
torch.compile as a backend option of the fine-tuning worker (I213 A4), OFF by default: one compile region per decoder
layer (max-autotune off: its tuning would multiply the first step's compile time by the number of shapes), used only
for batches of a fixed shape. The padded batches are cut to a few widths (multiples of BUCKET tokens) so that the
compiled layers see at most seq_len / BUCKET shapes; packed rows (variable-length attention, data-dependent offsets)
stay eager. Written from scratch (clean room: from the ideas document, section 6.1, not from any other code).

  compile_layers(model, torch, backend)   every decoder layer compiled in place (nn.Module.compile: the gradient
                                          checkpointing wrapper and the hooks stay outside the region); returns the
                                          number of layers compiled (0 when the model has none we know)
  bucket_width(width, seq_len, bucket)    the padded width of a batch whose longest row has `width` tokens
  shapes(seq_len, bucket)                 how many widths a run can meet (the recompile budget)

The A/B on the RTX 3070 Laptop (Qwen3-1.7B, QLoRA, carlegid_triton) and its command:
docs/research/2026-11-30-training-engine-measured.md (I213 A4); off unless that A/B shows a gain.
"""

from __future__ import annotations

from typing import Any

BUCKET = 256                    # padded widths: multiples of this many tokens (a few shapes, little padding)
MIN_RECOMPILES = 8              # torch's own default cache size per code object


def bucket_width(width: int, seq_len: int, bucket: int = BUCKET) -> int:
    """`width` rounded up to a multiple of `bucket`, never past seq_len (bucket <= 0: the width itself)."""
    width = max(1, int(width))
    if bucket <= 0:
        return width
    padded = -(-width // bucket) * bucket
    return max(width, min(padded, int(seq_len))) if seq_len else padded


def shapes(seq_len: int, bucket: int = BUCKET) -> int:
    """The distinct widths a run can meet with these buckets (one more for a seq_len that is not a multiple)."""
    if bucket <= 0 or seq_len <= 0:
        return 0
    return -(-int(seq_len) // bucket)


def compile_layers(model: Any, torch: Any, backend: str = "inductor", seq_len: int = 0,
                   bucket: int = BUCKET) -> int:
    """Each decoder layer compiled in place (default mode: no max-autotune, no CUDA graphs); the recompile budget
    raised to the number of bucketed widths so that no width falls back to eager mid-run."""
    from lora_recompute import decoder_layers

    layers = [layer for layer in decoder_layers(model) if hasattr(layer, "compile")]
    if not layers:
        return 0
    config = torch._dynamo.config
    wanted = max(MIN_RECOMPILES, shapes(seq_len, bucket) + 1)
    for name in ("recompile_limit", "cache_size_limit"):     # the name changed across torch releases
        if hasattr(config, name) and getattr(config, name) < wanted:
            setattr(config, name, wanted)
    for layer in layers:
        layer.compile(backend=backend, dynamic=False)
    return len(layers)
