"""
KV cache layout of a model, read from its architecture (engine/llm/residency/memory_planner/ uses it to size the context).

The bytes of KV cache per token of context come from /api/show: the layers, the KV heads and head sizes, the
sliding-window layers (they keep only `window` tokens), the recurrent/hybrid layers (no attention cache) and,
when /api/show lists the tensors, the shapes of the K/V projections (the most exact source). The KV cache type
(f16 / q8_0 / q4_0) scales the bytes per element. An architecture that cannot be read falls back to a typical
7-8B GQA model (KvLayout.known = False).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# KV cache size when the architecture is unknown: ~ a 7-8B GQA model (32 layers x 8 KV heads x 128 x K+V, f16)
FALLBACK_KV_BYTES_PER_TOKEN = 2 * 32 * 8 * 128 * 2
FALLBACK_LAYERS = 32
KV_BYTES_PER_ELEMENT = {"f16": 2.0, "q8_0": 1.0625, "q4_0": 0.5625}
# Sliding-window layers: llama.cpp / Ollama keep only `window` tokens of cache for them. When the GGUF does not
# say which layers slide, every Nth layer is global in these architectures (unknown ones: all global, safe side)
SWA_GLOBAL_EVERY = {"gemma2": 2, "gemma3": 6, "gemma3n": 5, "gptoss": 2, "gpt-oss": 2, "cohere2": 4}
ATTENTION_K = re.compile(r"^blk\.(\d+)\.attn_k\.weight$")
ATTENTION_V = re.compile(r"^blk\.(\d+)\.attn_v\.weight$")


def architecture_of(model_info: dict) -> str:
    """general.architecture, else the prefix of the (text) block_count key."""
    arch = model_info.get("general.architecture")
    if isinstance(arch, str) and arch:
        return arch
    for key in model_info:
        if key.endswith(".block_count") and ".vision." not in key and ".audio." not in key:
            return key[: -len(".block_count")]
    return ""


def _info_value(model_info: dict, arch: str, suffix: str):
    """Value of `<arch>.<suffix>`; without an architecture, the first key ending with it (vision keys excluded)."""
    if arch and f"{arch}.{suffix}" in model_info:
        return model_info[f"{arch}.{suffix}"]
    for key, value in model_info.items():
        if key.endswith("." + suffix) and ".vision." not in key and ".audio." not in key:
            return value
    return None


def cache_can_be_cut_back(model_info: dict | None) -> bool:
    """
    True when the runtime can keep a cached prefix and drop what followed it (every layer is full attention): a side
    request that extends the chat's prompt leaves that prompt reusable for the next turn. False for hybrid / recurrent
    models (their state cannot be rewound without checkpoints), sliding-window layers and unreadable architectures.
    """
    info = model_info or {}
    arch = architecture_of(info)
    if not arch or not _as_int(_info_value(info, arch, "block_count")):
        return False
    if _as_int(_info_value(info, arch, "full_attention_interval")) > 1:
        return False
    if any(".ssm." in key or key.endswith(".wkv.head_size") or "linear_attn" in key for key in info):
        return False
    if _as_int(_info_value(info, arch, "attention.sliding_window")) > 0:
        return False
    heads_kv = _info_value(info, arch, "attention.head_count_kv")
    if isinstance(heads_kv, list) and any(not h for h in heads_kv):
        return False
    return True


def rereads_whole_prompt(model_info: dict | None) -> bool:
    """
    True only with positive evidence that any change before the end of a prompt re-reads it WHOLE: hybrid or recurrent
    layers (full_attention_interval > 1, SSM / RWKV / linear-attention / short-convolution keys, or layers with no KV
    head: LFM2's convolution blocks, 18 of lfm2.5:8b's 24) or sliding-window attention. An unreadable architecture is
    not such evidence (the context window then plans as before).
    """
    info = model_info or {}
    arch = architecture_of(info)
    if not arch:
        return False
    heads_kv = _info_value(info, arch, "attention.head_count_kv")
    return (_as_int(_info_value(info, arch, "full_attention_interval")) > 1
            or any(".ssm." in key or key.endswith(".wkv.head_size") or "linear_attn" in key or ".shortconv." in key
                   for key in info)
            or (isinstance(heads_kv, list) and any(not h for h in heads_kv) and any(heads_kv))
            or _as_int(_info_value(info, arch, "attention.sliding_window")) > 0)


def _as_int(value) -> int:
    if isinstance(value, list):
        value = max((v for v in value if isinstance(v, (int, float))), default=0)
    try:
        return int(value) if value is not None else 0
    except (TypeError, ValueError):
        return 0


def attention_widths_from_tensors(tensors: list[dict] | None) -> dict[int, int]:
    """
    K+V elements per token of every attention layer, from the shapes of the K/V projections (the most exact
    source: it covers GQA, per-layer head counts and hybrid models whose metadata arrays /api/show omits).
    Empty when the model has no separate K/V projections (fused QKV, MLA): the metadata are used instead.
    """
    keys: dict[int, int] = {}
    values: dict[int, int] = {}
    for tensor in tensors or []:
        name, shape = str(tensor.get("name") or ""), tensor.get("shape") or []
        if len(shape) < 2:
            continue
        match = ATTENTION_K.match(name)
        if match:
            keys[int(match.group(1))] = int(shape[-1])
            continue
        match = ATTENTION_V.match(name)
        if match:
            values[int(match.group(1))] = int(shape[-1])
    return {layer: width + values.get(layer, width) for layer, width in keys.items()}


@dataclass
class KvLayout:
    """KV cache of a model: bytes per token of the layers that cache the whole context and of the sliding ones."""
    global_bytes_per_token: float
    window_bytes_per_token: float = 0.0
    window: int = 0                    # tokens kept by the sliding-window layers
    layers: int = FALLBACK_LAYERS      # transformer blocks of the model
    known: bool = True                 # False: the architecture could not be read (fallback size)

    def bytes_for(self, context: int, parallel: int = 1) -> int:
        sliding = min(context, self.window) if self.window else context
        return int((self.global_bytes_per_token * context + self.window_bytes_per_token * sliding) * max(parallel, 1))

    @property
    def per_token(self) -> float:
        """Marginal bytes per token of context (sliding-window layers stop growing at their window)."""
        return self.global_bytes_per_token


def kv_layout(model_info: dict | None, cache_type: str = "f16", attention_widths: dict[int, int] | None = None) -> KvLayout:
    """KV cache layout from /api/show model_info (and the K/V widths from the tensor list, when available)."""
    info = model_info or {}
    arch = architecture_of(info)
    element = KV_BYTES_PER_ELEMENT.get(cache_type, 2.0)
    layers = _as_int(_info_value(info, arch, "block_count"))
    widths: dict[int, int] = dict(attention_widths or {})
    if not widths:
        heads = _as_int(_info_value(info, arch, "attention.head_count"))
        heads_kv_raw = _info_value(info, arch, "attention.head_count_kv")
        width = _as_int(_info_value(info, arch, "embedding_length"))
        key_length = _as_int(_info_value(info, arch, "attention.key_length")) or (width // heads if heads else 0)
        value_length = _as_int(_info_value(info, arch, "attention.value_length")) or key_length
        if layers and key_length:
            if isinstance(heads_kv_raw, list):           # per-layer heads: 0 = a layer without attention cache
                widths = {i: int(h) * (key_length + value_length) for i, h in enumerate(heads_kv_raw)
                          if isinstance(h, (int, float)) and h}
            else:
                heads_kv = _as_int(heads_kv_raw) or heads
                interval = _as_int(_info_value(info, arch, "full_attention_interval"))
                recurrent = any(".ssm." in key or key.endswith(".wkv.head_size") for key in info)
                if interval > 1:                         # hybrid: one attention layer every `interval`
                    attention = [i for i in range(layers) if (i + 1) % interval == 0]
                elif recurrent and not heads_kv:
                    attention = []
                else:
                    attention = list(range(layers))
                if heads_kv or not attention:
                    widths = {i: heads_kv * (key_length + value_length) for i in attention}
    if not layers or (not widths and not any(".ssm." in key for key in info)):
        return KvLayout(FALLBACK_KV_BYTES_PER_TOKEN * element / 2.0, layers=layers or FALLBACK_LAYERS, known=False)
    window = _as_int(_info_value(info, arch, "attention.sliding_window"))
    sliding: set[int] = set()
    if window > 0:
        pattern = _info_value(info, arch, "attention.sliding_window_pattern")
        if isinstance(pattern, list) and pattern:
            sliding = {i for i, flag in enumerate(pattern) if flag}
        else:
            every = _as_int(pattern) if isinstance(pattern, (int, float)) and not isinstance(pattern, bool) else 0
            every = every if every > 1 else SWA_GLOBAL_EVERY.get(arch.lower(), 0)
            if every > 1:
                sliding = {i for i in range(layers) if (i + 1) % every != 0}
    global_width = sum(w for layer, w in widths.items() if layer not in sliding)
    sliding_width = sum(w for layer, w in widths.items() if layer in sliding)
    return KvLayout(global_width * element, sliding_width * element, window if sliding else 0, layers, True)


def kv_bytes_per_token(model_info: dict | None, cache_type: str, attention_widths: dict[int, int] | None = None) -> float:
    """KV cache bytes per token of context from the /api/show model_info (fallback: a typical 7-8B model)."""
    return kv_layout(model_info, cache_type, attention_widths).per_token


def active_share(info: dict) -> float:
    """Share of the parameters used per token (Mixture of Experts: a fraction of the experts)."""
    arch = architecture_of(info)
    experts = _as_int(_info_value(info, arch, "expert_count"))
    used = _as_int(_info_value(info, arch, "expert_used_count"))
    return 0.1 + 0.9 * used / experts if experts > 1 and used else 1.0
