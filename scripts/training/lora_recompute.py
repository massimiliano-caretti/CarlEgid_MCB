"""
Selective recomputation for the fine-tuning worker (I213 A2): gradient checkpointing on only the decoder layers that
do not fit, not all-or-none. The plan (lora_memory.layers_without_recompute) says how many layers the measured free
memory holds WITHOUT recomputation; those are the LAST layers (their activations are the first the backward needs,
so they are freed soonest), every other layer is recomputed. The gradients are the same either way (recomputation
replays the forward with the same RNG state); test_lora_recompute.py checks it on a tiny model.

Adaptive offload of saved activations to pinned RAM is not built (it needs the GPU to be measured).
"""

from __future__ import annotations

from typing import Any


def decoder_layers(model: Any) -> list:
    """The decoder's layer list of an HF causal LM (PEFT-wrapped or not); [] when not found."""
    base = model.get_base_model() if hasattr(model, "get_base_model") else model
    for path in (("model", "layers"), ("model", "language_model", "layers"), ("transformer", "h"),
                 ("model", "decoder", "layers")):
        node = base
        for name in path:
            node = getattr(node, name, None)
            if node is None:
                break
        if node is not None:
            return list(node)
    return []


def selective_recompute(model: Any, full_layers: int) -> int:
    """
    After gradient_checkpointing_enable(): the last `full_layers` decoder layers keep their activations (no
    recomputation). Returns how many layers are left un-recomputed (0 when the layers are not checkpointable).
    """
    layers = [layer for layer in decoder_layers(model) if hasattr(layer, "gradient_checkpointing")]
    keep = max(0, min(int(full_layers), len(layers)))
    for index, layer in enumerate(layers):
        layer.gradient_checkpointing = index < len(layers) - keep
    return keep


def recomputed(model: Any) -> list[bool]:
    """Per decoder layer: recomputed in the backward (for the run's record and the tests)."""
    return [bool(getattr(layer, "gradient_checkpointing", False)) for layer in decoder_layers(model)]
