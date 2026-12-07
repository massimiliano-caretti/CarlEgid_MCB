"""
INF-9: the layers an NF4 (4-bit) load of the PyTorch path keeps in bf16 (steering.nf4_keep_bf16).

NF4 costs most of its quality in a few places: measured on Qwen3-1.7B, keeping v_proj and down_proj in bf16 lowers
the KL divergence from the bf16 model from 0.141 to 0.079 for about +588 MB (the study of 2026-11-25), 0.271 -> 0.136
for +563 MB in the spot check of docs/research/2026-12-01-inference-nf4-keep-bf16.md. Two choices:

  vproj_downproj   every layer's v_proj and down_proj (also written v_proj_down_proj; the planned default, off until
                   its decode-speed run is measured; applied only when the free VRAM allows it)
  edge_layers      every linear layer of the first and the last two decoder layers

The list is handed to BitsAndBytesConfig(llm_int8_skip_modules=...) as FULL module names ("model.layers.3.mlp.
down_proj"): an exact name is matched the same way by the older transformers (equality) and the newer ones (a regex
at the start of the name), where a bare "down_proj" or a "model.layers.1" prefix is not (the latter also matches
layers 10-19). A skip list replaces transformers' default one, so lm_head is listed too, as the default does.
Only the decoder-only families with the usual names are handled; any other model is loaded in plain NF4 (reason
given). Torch-free: the engine plans the memory with it, the worker builds the load options with it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

MODES = ("off", "vproj_downproj", "edge_layers")
ALIASES = {"v_proj_down_proj": "vproj_downproj"}           # the spelling of the TODO item, accepted as the same mode
DEFAULT = "vproj_downproj"            # the setting's default once measured (eval/off_status.yaml: off until then)
EDGE_LAYERS = 2                       # the first and the last N decoder layers
PROJ = (("self_attn", "v_proj"), ("mlp", "down_proj"))
LINEARS = (("self_attn", "q_proj"), ("self_attn", "k_proj"), ("self_attn", "v_proj"), ("self_attn", "o_proj"),
           ("mlp", "gate_proj"), ("mlp", "up_proj"), ("mlp", "down_proj"))
# Decoder-only families whose layers are model.layers.<i>.self_attn.{q,k,v,o}_proj / mlp.{gate,up,down}_proj
FAMILIES = frozenset({"llama", "mistral", "qwen2", "qwen3", "gemma", "gemma2", "gemma3_text", "olmo2", "granite"})
NF4_BYTES = 0.5 + 1 / 64 + 4 / (64 * 256)      # 4 bits + double-quantised absmax: about 0.516 bytes per weight
BF16_BYTES = 2
MB = 1024 * 1024


@dataclass
class KeepPlan:
    mode: str = "off"                                     # what is applied: off when nothing can be kept
    modules: list[str] = field(default_factory=list)      # llm_int8_skip_modules ([] = plain NF4)
    params: int = 0                                       # weights kept in bf16
    extra_mb: int = 0                                     # memory on top of the plain NF4 load
    reason: str = ""                                      # why the wanted mode is not applied ("" = applied)


def read_config(path: str | Path) -> dict:
    """config.json of a model folder (an adapter folder: its local base's); {} when unreadable."""
    folder = Path(path).expanduser()
    try:
        from engine.llm.activation_steering.model_files import adapter_base
        folder = adapter_base(folder) or folder
        return json.loads((folder / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _shape(config: dict, name: str) -> tuple[int, int]:
    """(in, out) features of one linear layer of a decoder layer."""
    hidden = int(config.get("hidden_size") or 0)
    heads = int(config.get("num_attention_heads") or 0)
    head_dim = int(config.get("head_dim") or (hidden // heads if heads else 0))
    kv = int(config.get("num_key_value_heads") or heads)
    inter = int(config.get("intermediate_size") or 0)
    return {"q_proj": (hidden, heads * head_dim), "k_proj": (hidden, kv * head_dim), "v_proj": (hidden, kv * head_dim),
            "o_proj": (heads * head_dim, hidden), "gate_proj": (hidden, inter), "up_proj": (hidden, inter),
            "down_proj": (inter, hidden)}[name]


def normalise(mode) -> str:
    """The mode of a setting value: YAML's bare off (False), None and "" are off; an alias becomes its mode."""
    text = str(mode or "off").strip().lower() or "off"
    return ALIASES.get(text, text)


def keep_plan(config: dict, mode: str) -> KeepPlan:
    """The modules kept in bf16 for that mode, their weight count and the extra memory (config: config.json)."""
    mode = normalise(mode)
    if mode == "off":
        return KeepPlan()
    if mode not in MODES:
        return KeepPlan(reason=f"unknown nf4_keep_bf16 value {mode!r} (off | vproj_downproj | edge_layers)")
    if "text_config" in config:
        return KeepPlan(reason="a multimodal model: its language layers have other names, plain NF4 kept")
    family = str(config.get("model_type") or "")
    layers = int(config.get("num_hidden_layers") or 0)
    if family not in FAMILIES or not layers or not config.get("hidden_size") or not config.get("intermediate_size"):
        return KeepPlan(reason=f"model type {family or '?'} is not one whose layer names are known: plain NF4 kept")
    if mode == "vproj_downproj":
        chosen = [(i, part, name) for i in range(layers) for part, name in PROJ]
    else:
        edges = sorted(set(range(min(EDGE_LAYERS, layers))) | set(range(max(0, layers - EDGE_LAYERS), layers)))
        chosen = [(i, part, name) for i in edges for part, name in LINEARS]
    params = sum(a * b for _, _, name in chosen for a, b in [_shape(config, name)])
    modules = [f"model.layers.{i}.{part}.{name}" for i, part, name in chosen] + ["lm_head"]
    return KeepPlan(mode=mode, modules=modules, params=params,
                    extra_mb=int(round(params * (BF16_BYTES - NF4_BYTES) / MB)))


def bnb_options(quantization: str, compute_dtype, keep: KeepPlan | None = None) -> dict:
    """The BitsAndBytesConfig keyword arguments of the steering worker's 8/4-bit load; with keep off (or 8-bit)
    exactly the arguments of before."""
    options = {"load_in_8bit": quantization == "8bit", "load_in_4bit": quantization == "4bit",
               "bnb_4bit_compute_dtype": compute_dtype}
    if quantization == "4bit" and keep is not None and keep.modules:
        options["llm_int8_skip_modules"] = list(keep.modules)
    return options
