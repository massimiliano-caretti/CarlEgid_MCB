"""
Will it run, and how (UNS-9)? The memory estimate of a Hub model before any download, from the file sizes the Hub
lists and the shape in its config.json or its GGUF header. The math is CarlEgid's own, not a new one:

  running      the model guide's fit (engine/llm/catalogue/model_catalogue.fit: the context planner with the KV
               cache layout of engine/llm/context/kv_cache.kv_layout): whole on the GPU with the largest context the
               planner would choose, split (n of N layers on the GPU), CPU only, or too big; for THIS computer (the
               memory planner's measured GPU and RAM, its reserves) and for the usual GPU sizes (hardware-agnostic:
               the same RAM, another card)
  at a context the memory the weights + KV cache + compute buffers take at 4k, 8k, 32k, 128k tokens (up to the
               model's own maximum): what to expect before choosing one
  fine-tuning  the fine-tuning memory planner (budget.py, UNS-4) for QLoRA and LoRA at a 2048-token sequence with
               gradient checkpointing, from the config and the safetensors size

machine_of(services) reads the computer once per call (no polling).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from engine.core.service_views import ModelAccess
from engine.llm.catalogue.model_catalogue import CatalogueModel, Machine, fit
from engine.llm.context.context_plan import MB, compute_buffer_mb
from engine.llm.context.kv_cache import kv_layout

GPU_SIZES_GB = (4, 6, 8, 12, 16, 24, 32, 48, 80)
CONTEXTS = (4096, 8192, 32768, 131072)
ARCH = "hub"


@dataclass(frozen=True)
class Room:
    """A computer the estimate is made for: its GPU and RAM, and the planner's reserves on them."""

    machine: Machine
    vram_reserve_mb: float
    ram_reserve_mb: float
    floor: int = 2048
    cache_type: str = "f16"


class HubModel(CatalogueModel):
    """A catalogue entry whose KV layout comes from the Hub metadata (the header keys as /api/show gives them)."""

    def model_info(self) -> dict[str, Any]:
        return dict(self.extra.get("model_info") or super().model_info())


# --------------------------------------------------------------------------- #
# The shape
# --------------------------------------------------------------------------- #

def info_from_config(config: dict) -> dict[str, Any]:
    """A Hugging Face config.json (text_config merged) as the GGUF keys the KV layout reads."""
    text = {**config, **config["text_config"]} if isinstance(config.get("text_config"), dict) else config
    layers = int(text.get("num_hidden_layers") or text.get("n_layer") or text.get("num_layers") or 0)
    hidden = int(text.get("hidden_size") or text.get("n_embd") or text.get("d_model") or 0)
    heads = int(text.get("num_attention_heads") or text.get("n_head") or 0)
    kv_heads = int(text.get("num_key_value_heads") or heads or 0)
    head_dim = int(text.get("head_dim") or (hidden // heads if heads else 0))
    info: dict[str, Any] = {"general.architecture": ARCH, f"{ARCH}.block_count": layers,
                            f"{ARCH}.embedding_length": hidden, f"{ARCH}.attention.head_count": heads,
                            f"{ARCH}.attention.head_count_kv": kv_heads, f"{ARCH}.attention.key_length": head_dim,
                            f"{ARCH}.attention.value_length": head_dim,
                            f"{ARCH}.context_length": int(text.get("max_position_embeddings") or 0)}
    window = int(text.get("sliding_window") or 0)
    pattern = int(text.get("sliding_window_pattern") or 0)
    if window and pattern:
        info[f"{ARCH}.attention.sliding_window"] = window
        info[f"{ARCH}.attention.sliding_window_pattern"] = pattern
    interval = int(text.get("full_attention_interval") or 0)
    if interval:
        info[f"{ARCH}.full_attention_interval"] = interval
    return info


def _value(info: dict, suffix: str) -> int:
    arch = str(info.get("general.architecture") or "")
    found = info.get(f"{arch}.{suffix}")
    return int(found) if isinstance(found, (int, float)) else 0


def shape_of(info: dict) -> dict[str, int]:
    return {"layers": _value(info, "block_count"), "heads": _value(info, "attention.head_count"),
            "kv_heads": _value(info, "attention.head_count_kv"), "context": _value(info, "context_length"),
            "head_dim": _value(info, "attention.key_length")}


# --------------------------------------------------------------------------- #
# Where it runs
# --------------------------------------------------------------------------- #

def _model(name: str, size_bytes: int, params: int, info: dict, context: int) -> HubModel:
    shape = shape_of(info)
    return HubModel(name=name, uses=(), size_gb=size_bytes / 1e9, params_b=(params or size_bytes / 2) / 1e9,
                    context=context or shape["context"] or 8192, licence="", layers=shape["layers"] or 32,
                    heads=shape["heads"], kv_heads=shape["kv_heads"], head_dim=shape["head_dim"],
                    extra={"model_info": info})


def _run(model: HubModel, room: Room) -> dict:
    result = fit(model, room.machine, vram_reserve_mb=room.vram_reserve_mb, ram_reserve_mb=room.ram_reserve_mb,
                 floor=room.floor, cache_type=room.cache_type)
    return {key: result.get(key) for key in ("verdict", "num_ctx", "usable_ctx", "gpu_layers", "total_layers",
                                             "weights_mb", "kv_mb", "limit")}


def other_rooms(room: Room) -> list[tuple[int, Room]]:
    """The usual GPU sizes with this computer's RAM (the reserve scaled as the planner scales it)."""
    rooms = []
    for size in GPU_SIZES_GB:
        total = size * 1024
        reserve = room.vram_reserve_mb if not room.machine.gpu_total_mb else \
            room.vram_reserve_mb * total / max(room.machine.gpu_total_mb, 1)
        machine = Machine(gpu_total_mb=total, gpu_available=True, ram_total_mb=room.machine.ram_total_mb,
                          cpus=room.machine.cpus)
        rooms.append((size, Room(machine, reserve, room.ram_reserve_mb, room.floor, room.cache_type)))
    return rooms


def at_contexts(size_bytes: int, info: dict, native: int, cache_type: str = "f16") -> list[dict]:
    kv = kv_layout(info, cache_type)
    weights_mb = size_bytes / MB
    top = native or max(CONTEXTS)
    return [{"context": context, "total_mb": round(weights_mb + kv.bytes_for(context) / MB + compute_buffer_mb(context)),
             "kv_mb": round(kv.bytes_for(context) / MB), "known": kv.known}
            for context in CONTEXTS if context <= top] or \
           [{"context": top, "total_mb": round(weights_mb + kv.bytes_for(top) / MB + compute_buffer_mb(top)),
             "kv_mb": round(kv.bytes_for(top) / MB), "known": kv.known}]


def estimate(name: str, size_bytes: int, params: int, info: dict, native: int, room: Room) -> dict:
    """The running estimate of one choice (a quantisation's files, or the 16-bit weights)."""
    model = _model(name, size_bytes, params, info, native)
    here = _run(model, room) if room.machine.gpu_total_mb or room.machine.ram_total_mb else {}
    return {"name": name, "size": size_bytes, "here": here, "shape_known": bool(shape_of(info)["layers"]),
            "gpus": [{"gb": gb, **_run(model, other)} for gb, other in other_rooms(room)],
            "contexts": at_contexts(size_bytes, info, model.context, room.cache_type)}


def fine_tuning(config: dict, weight_bytes: int, room: Room) -> dict:
    """QLoRA and LoRA memory of budget.py (UNS-4's planner) at a 2048-token sequence with checkpointing."""
    from engine.domains.science.mlresearch import budget

    try:
        shape = budget.shape_from_config(config, weight_bytes)
    except budget.BudgetError as exc:
        return {"unknown": str(exc)}
    free = max(0.0, room.machine.gpu_total_mb - room.vram_reserve_mb) if room.machine.gpu_available else 0.0
    rows = {}
    for mode in ("qlora", "lora"):
        setup = budget.Setup(mode=mode, dtype="bf16", batch=1, seq_len=2048, checkpointing=True)
        total = budget.estimate(shape, setup)["total_mb"]
        rows[mode] = {"total_mb": total, "fits_here": bool(free and total <= free * budget.USABLE_SHARE)}
    return {"params": shape.params, "seq_len": 2048, **rows}


async def room_of(services: ModelAccess) -> Room:
    """This computer as the memory planner sees it now (as the model guide reads it)."""
    from engine.llm.residency.gpu_memory import query_ram_memory
    from engine.llm.residency.memory_planner import (
        AUTO_VRAM_RESERVE_RATIO, FIT_MARGIN_MB, RAM_RESERVE_MB, RAM_RESERVE_RATIO, minimum_context,
        ollama_kv_cache_type,
    )

    planner = services.memory_planner
    gpu = await planner.gpu(fresh=True)
    ram = query_ram_memory()
    machine = Machine(gpu_total_mb=gpu.total_mb, gpu_available=gpu.available, ram_total_mb=ram.get("total_mb", 0),
                      cpus=os.cpu_count() or 0)
    reserve = planner.policy.vram_reserve_mb or (FIT_MARGIN_MB + gpu.total_mb * AUTO_VRAM_RESERVE_RATIO)
    return Room(machine, reserve, max(RAM_RESERVE_MB, machine.ram_total_mb * RAM_RESERVE_RATIO), minimum_context(),
                ollama_kv_cache_type())
