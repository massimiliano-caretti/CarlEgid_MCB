"""
WHICH layers keep their routed experts in RAM when not every expert fits in the VRAM (profile.plan_cpu_moe says how
many), and how llama-server is told (server_args.build_server_args). Learned from colibrì's measurement on this
computer (docs/research/2026-12-07-colibri-compared.md, "What we took into our llama.cpp backend").

Benefit per byte: a layer's experts read on the CPU cost, per token, (times the layer runs per token) x (its active
expert bytes); its active bytes are a fixed share of its expert bytes (experts used / experts), so the time a GPU
byte saves is proportional to how many times the layer runs per token. An ordinary model runs every layer once: every
byte is worth the same, and the order is llama.cpp's own (--n-cpu-moe N keeps the FIRST N layers' experts in RAM, so
the last layers go to the GPU first), exactly as before. A looped model (GGUF metadata <arch>.loop.start / .loop.end
(exclusive) / .loop.count, e.g. inkling2_loop: layers 6-17 run 3 times per token) puts the loop's experts on the GPU
first: Inkling-2-Mini Q4_K_M on 8 GB measured 20-22 generated tok/s with loop layers 6-13 on the GPU against 12 with
every expert in RAM.

The placement follows ONE priority order (gpu_order), so the count of CPU layers decides the set: everything that
plans or reports by count (turn_context.speed_context, the calibration, the status) is unchanged.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from engine.llm.backends.llamacpp.profile import ModelProfile


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None and not isinstance(value, (list, dict)) else None
    except (TypeError, ValueError):
        return None


def layer_runs(info: dict, architecture: str, block_count: int) -> list[int]:
    """How many times each layer runs per token, from the GGUF metadata of a looped architecture (<arch>.loop.start,
    .loop.end exclusive, .loop.count passes); [] when every layer runs once (no loop, or one out of range)."""
    start, end, count = (_int(info.get(f"{architecture}.loop.{key}")) for key in ("start", "end", "count"))
    if count is None or count < 2 or start is None or end is None or not 0 <= start < end <= block_count:
        return []
    return [count if start <= layer < end else 1 for layer in range(block_count)]


def runs_of(profile: ModelProfile, layer: int) -> int:
    runs = profile.layer_runs or []
    return int(runs[layer]) if layer < len(runs) and runs[layer] else 1


def gpu_order(profile: ModelProfile) -> list[int]:
    """The layers in the order their experts go to the GPU: most runs per token first (benefit per byte), ties in
    llama.cpp's own order (the last layers first). Every layer running once: L-1, L-2, ..., 0."""
    count = len(profile.expert_bytes) or profile.block_count
    return sorted(range(count), key=lambda layer: (-runs_of(profile, layer), -layer))


def cpu_expert_layers(profile: ModelProfile, cpu_layers: int) -> list[int]:
    """The `cpu_layers` layers whose experts stay in RAM (sorted): the last ones of gpu_order. Every layer running
    once: 0 .. cpu_layers-1, the prefix --n-cpu-moe keeps."""
    if cpu_layers <= 0:
        return []
    order = gpu_order(profile)
    return sorted(order[max(0, len(order) - cpu_layers):])


def gpu_expert_bytes(profile: ModelProfile, cpu_layers: int) -> int:
    """Expert bytes left on the GPU when `cpu_layers` layers keep theirs in RAM."""
    experts = profile.expert_bytes or []
    in_ram = set(cpu_expert_layers(profile, cpu_layers))
    return sum(size for layer, size in enumerate(experts) if layer not in in_ram)


def is_prefix(layers: list[int]) -> bool:
    return layers == list(range(len(layers)))


def placement_args(profile: ModelProfile, cpu_layers: int, features) -> list[str]:
    """
    The llama-server options that keep the experts of `cpu_layers` layers in RAM: --cpu-moe (all of them) or
    --n-cpu-moe N when the set is the first N layers (as before); otherwise, or on builds without those options,
    --override-tensor with the CPU layers named (every other expert tensor follows -ngl to the GPU, so no device name
    is needed: the same option works on CUDA, ROCm, Vulkan and Metal builds).
    """
    if cpu_layers <= 0:
        return []
    layers = cpu_expert_layers(profile, cpu_layers)
    if is_prefix(layers):
        if cpu_layers >= profile.block_count and features.has("--cpu-moe"):
            return ["--cpu-moe"]
        if features.has("--n-cpu-moe"):
            return ["--n-cpu-moe", str(cpu_layers)]
    names = "|".join(str(layer) for layer in layers)
    return ["--override-tensor", rf"blk\.({names})\.ffn_.*_exps\.=CPU"]


def describe(profile: ModelProfile, cpu_layers: int) -> str:
    """The CPU layers for a log line: "0-5" style ranges ("" = none)."""
    layers = cpu_expert_layers(profile, cpu_layers)
    spans: list[str] = []
    for layer in layers:
        if spans and spans[-1].split("-")[-1] == str(layer - 1):
            spans[-1] = f"{spans[-1].split('-')[0]}-{layer}"
        else:
            spans.append(str(layer))
    return ",".join(spans)
