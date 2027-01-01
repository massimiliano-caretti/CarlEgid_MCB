"""
Selective recomputation for the fine-tuning worker (I213 A2): gradient checkpointing on only the decoder layers that
do not fit, not all-or-none. The plan (lora_memory.recompute_plan) says how many layers the measured free memory
holds WITHOUT recomputation; those are the LAST layers (their activations are the first the backward needs, so they
are freed soonest), every other layer is recomputed. The gradients are the same either way (recomputation replays
the forward with the same RNG state); test_lora_recompute.py checks it on a tiny model.

carlegid_triton's offload (carlegid_kernels/offload.py) follows the same plan, by layer: it moves to pinned RAM only
the checkpointed inputs of the first `offload_layers` recomputed layers (those the room does not hold), never a kept
layer's activations and never the last layer's input. With layers kept and nothing to move it is off for the run
(the default: the plan moves inputs only with lora_memory.OFFLOAD_BY_BUDGET, measured as a tie and left off).
`retreat` after an out-of-memory error goes to the plan's floor: every layer recomputed and every input but the last
layer's moved, so a plan whose estimate was too bold goes on instead of failing.
When carlegid_triton's cache of dequantised weights (carlegid_kernels/dequant_cache.py) holds anything, the
first retreat gives that back instead (and turns it off), keeping the layers.
"""

from __future__ import annotations

import sys
from typing import Any

from lora_memory import offloadable


def _decoder(model: Any) -> tuple[Any, list]:
    """(the decoder module, its layer list) of an HF causal LM (PEFT-wrapped or not); (None, []) when not found."""
    base = model.get_base_model() if hasattr(model, "get_base_model") else model
    for path in (("model", "layers"), ("model", "language_model", "layers"), ("transformer", "h"),
                 ("model", "decoder", "layers")):
        parent, node = None, base
        for name in path:
            parent, node = node, getattr(node, name, None)
            if node is None:
                break
        if node is not None:
            return parent, list(node)
    return None, []


def decoder_layers(model: Any) -> list:
    """The decoder's layer list of an HF causal LM (PEFT-wrapped or not); [] when not found."""
    return _decoder(model)[1]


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


def _offload_applied(holder: Any) -> list | None:
    """carlegid_triton's applied kernels when its offload is on or paused, else None."""
    applied = getattr(holder, "carlegid_kernels", None)
    if isinstance(applied, list) and ("offload" in applied or getattr(holder, "carlegid_offload_paused", False)):
        return applied
    return None


def _offload(model: Any, moved: int | None) -> int:
    """
    carlegid_triton's offload on the first `moved` recomputed layers (None: all it may move); with none to move it
    is off for the run (remembered for `retreat`). Returns the layers moved (0 when the offload is not applied).
    """
    holder = _kernels_holder(model)
    applied = _offload_applied(holder)
    if applied is None:
        return 0
    decoder, layers = _decoder(model)
    flags = recomputed(model)
    kept = len(flags) - sum(flags)
    most = offloadable(len(flags), kept)
    moved = most if moved is None else max(0, min(int(moved), most))
    if decoder is not None and layers:
        from carlegid_kernels.offload import follow_layers
        plan = follow_layers(decoder, layers)
        plan.moved = [index < moved for index in range(len(layers))]
        plan.outside = kept == 0                      # the head's tensors too only when nothing is kept (as before)
    if moved and "offload" not in applied:
        applied.append("offload")
        holder.carlegid_offload_paused = False
    elif not moved and "offload" in applied:
        applied.remove("offload")
        holder.carlegid_offload_paused = True
    return moved


def keep_layers(model: Any, full_layers: int, offload_layers: int | None = None) -> int:
    """
    selective_recompute, and carlegid_triton's offload on the first `offload_layers` recomputed layers (None, a
    plan of before: all it may move when nothing is kept, none when layers are kept).
    """
    kept = selective_recompute(model, full_layers)
    _offload(model, offload_layers if offload_layers is not None else (None if kept == 0 else 0))
    return kept


def offloaded_layers(model: Any) -> int:
    """How many layers' inputs the offload moves now (for the run's record and the tests)."""
    holder = _kernels_holder(model)
    if "offload" not in (getattr(holder, "carlegid_kernels", None) or []):
        return 0
    decoder, _ = _decoder(model)
    plan = getattr(decoder, "carlegid_offload_plan", None)
    return sum(plan.moved) if plan is not None else offloadable(len(recomputed(model)), 0)


def out_of_memory(error: BaseException) -> bool:
    """A GPU out-of-memory error: torch's OutOfMemoryError, or a kernel launch that failed for memory (Triton raises
    a plain RuntimeError "Triton Error [CUDA]: out of memory")."""
    return type(error).__name__ == "OutOfMemoryError" or "out of memory" in str(error).lower()


def retreat(model: Any, parameters: list) -> str:
    """
    After an out-of-memory error, what is given back: "cache" (the cache of dequantised weights dropped and turned
    off, when it held anything), else "layers" (the plan's floor: every layer recomputed and the offload on every
    input it may move); every gradient of the window is dropped (a backward cut short may have added part of its
    batch). "" when the run is already at the floor with nothing cached: the error is real.
    """
    cache = sys.modules.get("carlegid_kernels.dequant_cache")    # loaded only when the fused steps run
    if cache is not None and cache.drop(off=True):
        given = "cache"
    else:
        flags = recomputed(model)
        room = offloadable(len(flags), 0) - offloaded_layers(model) if _offload_applied(_kernels_holder(model)) else 0
        if all(flags) and room <= 0:
            return ""
        selective_recompute(model, 0)
        _offload(model, None)
        given = "layers"
    for parameter in parameters:
        parameter.grad = None
    return given

