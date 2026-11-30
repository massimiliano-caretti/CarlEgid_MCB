"""
Selective recomputation for the fine-tuning worker (I213 A2): gradient checkpointing on only the decoder layers that
do not fit, not all-or-none. The plan (lora_memory.layers_without_recompute) says how many layers the measured free
memory holds WITHOUT recomputation; those are the LAST layers (their activations are the first the backward needs,
so they are freed soonest), every other layer is recomputed. The gradients are the same either way (recomputation
replays the forward with the same RNG state); test_lora_recompute.py checks it on a tiny model.

When layers are kept, carlegid_triton's offload of saved activations is switched off (it would move every kept
activation to pinned RAM and back); `retreat` undoes both after an out-of-memory error, so a plan whose estimate
was too bold goes on with every layer recomputed instead of failing.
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


def _kernels_holder(model: Any) -> Any:
    return model.get_base_model() if hasattr(model, "get_base_model") else model


def keep_layers(model: Any, full_layers: int) -> int:
    """selective_recompute, and with layers kept, carlegid_triton's offload off (remembered for `retreat`)."""
    kept = selective_recompute(model, full_layers)
    holder = _kernels_holder(model)
    applied = getattr(holder, "carlegid_kernels", None)
    if kept and isinstance(applied, list) and "offload" in applied:
        applied.remove("offload")
        holder.carlegid_offload_paused = True
    return kept


def out_of_memory(error: BaseException) -> bool:
    """A GPU out-of-memory error: torch's OutOfMemoryError, or a kernel launch that failed for memory (Triton raises
    a plain RuntimeError "Triton Error [CUDA]: out of memory")."""
    return type(error).__name__ == "OutOfMemoryError" or "out of memory" in str(error).lower()


def retreat(model: Any, parameters: list) -> bool:
    """
    After an out-of-memory error: every layer recomputed again, the offload back on, every gradient of the window
    dropped (a backward cut short may have added part of its batch); False when no layer was kept (nothing to give
    back: the error is real).
    """
    if all(recomputed(model)):
        return False
    selective_recompute(model, 0)
    holder = _kernels_holder(model)
    if getattr(holder, "carlegid_offload_paused", False):
        holder.carlegid_kernels.append("offload")
        holder.carlegid_offload_paused = False
    for parameter in parameters:
        parameter.grad = None
    return True
