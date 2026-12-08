"""What a GGUF model needs: tensor sizes, KV cache, compute buffer, CPU offload of MoE experts (which layers:
moe_placement.py), and whether llama.cpp's op offload still fits beside them."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field


from engine.llm.context.kv_cache import KvLayout, attention_widths_from_tensors, kv_layout

from engine.llm.backends.llamacpp.common import MB
from engine.llm.backends.llamacpp.moe_placement import cpu_expert_layers, gpu_expert_bytes, layer_runs, runs_of


EXPERT_TENSOR = re.compile(r"^blk\.(\d+)\.ffn_[a-z_]*_exps\.")
LAYER_TENSOR = re.compile(r"^blk\.(\d+)\.")
CACHE_BYTES_PER_ELEMENT = {"f32": 4.0, "f16": 2.0, "bf16": 2.0, "q8_0": 34 / 32, "q5_1": 24 / 32, "q5_0": 22 / 32,
                           "q4_1": 20 / 32, "q4_0": 18 / 32, "iq4_nl": 18 / 32}
# (elements per block, bytes per block) of the ggml tensor types
GGML_TYPE_SIZES = {
    "F32": (1, 4), "F16": (1, 2), "BF16": (1, 2), "F64": (1, 8), "I8": (1, 1), "I16": (1, 2), "I32": (1, 4), "I64": (1, 8),
    "Q4_0": (32, 18), "Q4_1": (32, 20), "Q5_0": (32, 22), "Q5_1": (32, 24), "Q8_0": (32, 34), "Q8_1": (32, 36),
    "Q2_K": (256, 84), "Q3_K": (256, 110), "Q4_K": (256, 144), "Q5_K": (256, 176), "Q6_K": (256, 210), "Q8_K": (256, 292),
    "IQ2_XXS": (256, 66), "IQ2_XS": (256, 74), "IQ2_S": (256, 82), "IQ3_XXS": (256, 98), "IQ3_S": (256, 110),
    "IQ1_S": (256, 50), "IQ1_M": (256, 56), "IQ4_NL": (32, 18), "IQ4_XS": (256, 136), "TQ1_0": (256, 54),
    "TQ2_0": (256, 66), "MXFP4": (32, 17),
}


# ---------------------------------------------------------------------------
# Model profile (from Ollama's /api/show)
# ---------------------------------------------------------------------------

@dataclass
class ModelProfile:
    name: str
    gguf_path: str | None = None
    file_bytes: int = 0
    architecture: str = ""
    expert_count: int = 0
    block_count: int = 0
    context_length: int = 0
    kv_heads: int = 0
    key_length: int = 0
    value_length: int = 0
    dense_bytes: int = 0                              # everything except the routed experts (stays on the GPU)
    expert_bytes: list[int] = field(default_factory=list)   # routed-expert bytes of every layer
    has_vision: bool = False
    kv: KvLayout | None = None                        # KV cache per token at f16 (hybrid / sliding-window aware)
    layer_bytes: list[int] = field(default_factory=list)    # all the bytes of every layer (dense GPU plan: -ngl)
    output_bytes: int = 0                             # the output head (on the GPU only when every layer is)
    layer_runs: list[int] = field(default_factory=list)     # times each layer runs per token ([] = once each)

    @property
    def is_moe(self) -> bool:
        return self.expert_count > 1 or any(self.expert_bytes)


def gguf_path_from_show(shown: dict) -> str | None:
    """Path of the model GGUF in Ollama's blob store (first FROM of the Modelfile that is a file)."""
    candidates = [shown.get("model_path")] if shown.get("model_path") else []
    for line in (shown.get("modelfile") or "").splitlines():
        if line.upper().startswith("FROM "):
            candidates.append(line[5:].strip().strip('"'))
    for candidate in candidates:
        if candidate and os.path.isabs(candidate):
            return candidate
    return None


def tensor_bytes(tensor_type: str, shape: list[int], fallback_bytes_per_element: float) -> int:
    elements = 1
    for dimension in shape or []:
        elements *= int(dimension)
    block = GGML_TYPE_SIZES.get(str(tensor_type).upper())
    if not block:
        return int(elements * fallback_bytes_per_element)
    per_block, size = block
    return -(-elements // per_block) * size


def profile_from_show(name: str, shown: dict, file_bytes: int) -> ModelProfile:
    info = shown.get("model_info") or {}
    architecture = str(info.get("general.architecture") or (shown.get("details") or {}).get("family") or "")

    def value(key: str, default: int = 0) -> int:
        raw = info.get(f"{architecture}.{key}")
        if isinstance(raw, list):                  # per-layer values (e.g. head_count_kv of some models)
            raw = max(raw) if raw else default
        try:
            return int(raw) if raw is not None else default
        except (TypeError, ValueError):
            return default

    profile = ModelProfile(
        name=name, gguf_path=gguf_path_from_show(shown), file_bytes=file_bytes, architecture=architecture,
        expert_count=value("expert_count"), block_count=value("block_count"), context_length=value("context_length"),
        kv_heads=value("attention.head_count_kv") or value("attention.head_count"),
        has_vision="vision" in (shown.get("capabilities") or []),
    )
    head_dim = value("embedding_length") // max(value("attention.head_count"), 1)
    profile.key_length = value("attention.key_length") or head_dim
    profile.value_length = value("attention.value_length") or head_dim

    tensors = shown.get("tensors") or []
    total_elements = sum(_elements(t.get("shape")) for t in tensors) or 1
    fallback = file_bytes / total_elements if file_bytes else 1.0
    experts = [0] * profile.block_count
    layers = [0] * profile.block_count
    dense = 0
    for tensor in tensors:
        size = tensor_bytes(tensor.get("type", ""), tensor.get("shape") or [], fallback)
        _add_to_layer(layers, tensor.get("name", ""), size, profile)
        match = EXPERT_TENSOR.match(tensor.get("name", ""))
        if match:
            layer = int(match.group(1))
            if layer >= len(experts):
                experts += [0] * (layer + 1 - len(experts))
            experts[layer] += size
        else:
            dense += size
    if not tensors and profile.expert_count > 1 and profile.block_count:
        # No tensor list: the routed experts are most of a MoE model, spread evenly over the layers
        expert_total = int(file_bytes * 0.9)
        experts = [expert_total // profile.block_count] * profile.block_count
        dense = file_bytes - expert_total
    profile.expert_bytes, profile.dense_bytes = experts, dense
    profile.layer_bytes = layers if any(layers) else []
    profile.block_count = profile.block_count or len(experts)
    profile.layer_runs = layer_runs(info, architecture, profile.block_count)     # a looped architecture's passes
    layout = kv_layout(info, "f16", attention_widths_from_tensors(tensors))
    profile.kv = layout if layout.known else None
    return profile


def _add_to_layer(layers: list[int], name: str, size: int, profile: ModelProfile) -> None:
    """A tensor's bytes counted in its layer (blk.N.*) or in the output head."""
    match = LAYER_TENSOR.match(name)
    if match:
        layer = int(match.group(1))
        if layer >= len(layers):
            layers += [0] * (layer + 1 - len(layers))
        layers[layer] += size
    elif name.startswith("output."):
        profile.output_bytes += size


def _elements(shape) -> int:
    count = 1
    for dimension in shape or []:
        count *= int(dimension)
    return count


# ---------------------------------------------------------------------------
# Memory plan and server arguments
# ---------------------------------------------------------------------------

def kv_cache_bytes(profile: ModelProfile, context: int, cache_type: str) -> int:
    """
    KV cache of the context. From the model's layout when it was read (hybrid models cache only their attention layers,
    sliding-window layers only their window); otherwise every layer is counted as full attention (the safe side).
    """
    per_element = CACHE_BYTES_PER_ELEMENT.get((cache_type or "f16").lower(), 2.0)
    if profile.kv is not None:
        return int(profile.kv.bytes_for(context) * per_element / 2.0)
    per_token = profile.block_count * profile.kv_heads * (profile.key_length + profile.value_length)
    return int(per_token * context * per_element)


def compute_buffer_bytes(context: int) -> int:
    """Rough size of llama.cpp's GPU work buffers (grows slowly with the context)."""
    return int((256 + context / 1024 * 8) * MB)


def auto_reserve_mb(total_vram_mb: int) -> int:
    """VRAM left free for the CUDA context, the desktop and small Ollama models (titles, embeddings)."""
    return max(1024, int(total_vram_mb * 0.08))


def expert_budget_bytes(profile: ModelProfile, available_vram_mb: int, context: int, cache_type: str,
                        reserve_mb: int) -> int:
    """VRAM left for routed experts once the reserve, KV cache, compute buffers and dense part are counted."""
    return (available_vram_mb - reserve_mb) * MB - kv_cache_bytes(profile, context, cache_type) \
        - compute_buffer_bytes(context) - profile.dense_bytes


def plan_cpu_moe(profile: ModelProfile, available_vram_mb: int, context: int, cache_type: str,
                 reserve_mb: int) -> int | None:
    """
    How many layers keep their experts in RAM; WHICH ones is moe_placement.cpu_expert_layers (the first N layers,
    --n-cpu-moe N, unless a looped model's loop layers go to the GPU first). 0 = the whole model fits (llama.cpp
    brings nothing over Ollama); None = not even attention + KV cache fit in the VRAM.
    """
    budget = expert_budget_bytes(profile, available_vram_mb, context, cache_type, reserve_mb)
    if budget < 0:
        return None
    count = len(profile.expert_bytes) or profile.block_count
    for cpu_layers in range(count + 1):
        if gpu_expert_bytes(profile, cpu_layers) <= budget:
            return cpu_layers
    return count


# llama.cpp's op offload: for a prompt batch, an op whose weights sit in RAM runs on the GPU with the weights copied
# there. The copy of a layer that runs again later in the same graph (a loop's next pass) stays allocated until its
# last pass, so every such layer's copy is held together in the compute buffer. Measured with Inkling-2-Mini (loop
# layers 6-17, 3 passes, every expert in RAM, 16k context): a 7,840 MiB compute buffer = the loop layers' experts
# (7,528 MiB) + the usual buffer; the start failed on 8 GB and worked with --no-op-offload (2.2 GB, colibrì comparison
# of 2026-12-08). A layer that runs once frees its copy before the next one: inside the usual estimate.
NO_OP_OFFLOAD = "--no-op-offload"
OP_OFFLOAD_MODES = ("auto", "on", "off")


def op_offload_copy_bytes(profile: ModelProfile, cpu_layers: int) -> int:
    """VRAM the op offload holds beyond the usual compute buffer: RAM experts of layers that run twice or more."""
    experts = profile.expert_bytes or []
    return sum(experts[layer] for layer in cpu_expert_layers(profile, cpu_layers)
               if layer < len(experts) and runs_of(profile, layer) > 1)


def op_offload_fits(profile: ModelProfile, cpu_layers: int, available_vram_mb: int, context: int, cache_type: str,
                    reserve_mb: int) -> bool:
    """The op offload's copies fit in what the plan leaves free (always true for a model whose layers run once)."""
    copies = op_offload_copy_bytes(profile, cpu_layers)
    if copies <= 0:
        return True
    left = expert_budget_bytes(profile, available_vram_mb, context, cache_type, reserve_mb) \
        - gpu_expert_bytes(profile, cpu_layers)
    return copies <= left


def op_offload_mode(value) -> str:
    """llamacpp.op_offload as auto | on | off (YAML reads a bare on / off as a boolean)."""
    if isinstance(value, bool):
        return "on" if value else "off"
    text = str(value or "auto").strip().lower()
    return text if text in OP_OFFLOAD_MODES else "auto"


def op_offload_args(mode, features, profile: ModelProfile, cpu_layers: int, available_vram_mb: int, context: int,
                    cache_type: str, reserve_mb: int) -> list[str]:
    """
    ["--no-op-offload"] when this llama-server lists the option and either llamacpp.op_offload is off, or it is auto,
    experts stay in RAM and the op offload's copies would not fit (op_offload_fits); [] otherwise (on: llama.cpp's
    default, kept; an ordinary MoE never needs it, so its command line is unchanged).
    """
    mode = op_offload_mode(mode)
    if mode == "on" or not features.has(NO_OP_OFFLOAD):
        return []
    if mode == "off":
        return [NO_OP_OFFLOAD]
    if cpu_layers > 0 and not op_offload_fits(profile, cpu_layers, available_vram_mb, context, cache_type, reserve_mb):
        return [NO_OP_OFFLOAD]
    return []


def plan_gpu_layers(profile: ModelProfile, available_vram_mb: int, context: int, cache_type: str, reserve_mb: int,
                    extra_bytes: int = 0, per_layer_bytes: float = 0, compute_bytes: int = 0) -> int:
    """
    -ngl of a dense model that does not fit: how many of its LAST layers (llama.cpp's order) go to the GPU, with the
    KV cache of those layers (hybrid models cache only their attention layers), the compute buffers (compute_bytes
    when llama.cpp measured them, else estimated), extra_bytes (a speculative draft, kept whole on the GPU) and
    per_layer_bytes (what each offloaded layer brings along: its share of the LoRA adapters). block_count + 1 = every
    layer and the output head; 0 = CPU only.
    """
    layers = profile.layer_bytes or ([profile.file_bytes // profile.block_count] * profile.block_count
                                     if profile.block_count else [])
    if not layers:
        return 0
    budget = (available_vram_mb - reserve_mb) * MB - (compute_bytes or compute_buffer_bytes(context)) - extra_bytes
    kv_per_layer = kv_cache_bytes(profile, context, cache_type) / len(layers) + per_layer_bytes
    total = len(layers)
    for gpu in range(total, 0, -1):
        cost = sum(layers[total - gpu:]) + kv_per_layer * gpu + (profile.output_bytes if gpu == total else 0)
        if cost <= budget:
            return gpu + 1 if gpu == total else gpu
    return 0
