"""
Quantization policy for small models (item 22).

Quantization hurts small models much more than large ones: a 70B model at Q4 loses little, a 4B model at Q4/Q3
loses noticeably in code (wrong identifiers, broken indentation, malformed tool calls), and a q4_0 KV cache adds
its own error on top. Memory permitting, a small model should run at Q6/Q8 with a q8_0 (or f16) KV cache.

  quantization_advice(model, free_bytes)  advice text when a small model runs at Q4 or below and a Q8_0 (or Q6_K)
                                          variant would fit in the given memory (None otherwise);
  preferred_variant(candidates, fits)     among installed variants of the SAME model (same base name, different
                                          quantization tags) the highest precision that fits;
  kv_cache_floor(profile)                 "q8_0" for small models (never a q4 KV cache), "" = no floor;
  apply_kv_floor(cache_type, profile)     the cache type raised to the floor (llamacpp_backend cache_type).

Bits per weight are the usual llama.cpp averages (K-quants include their scales). Sizes are estimates:
params * bits / 8 plus LOAD_OVERHEAD for the KV cache of a small context and the compute buffers.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Callable

from engine.llm.catalogue.model_profile import SMALL, ModelProfile, profile_of, wants

logger = logging.getLogger(__name__)

BITS_PER_WEIGHT = {
    "q2_k": 2.6, "iq2_xxs": 2.1, "iq2_xs": 2.3, "iq2_s": 2.5, "iq2_m": 2.7, "iq3_xxs": 3.1, "iq3_s": 3.4,
    "iq3_m": 3.7, "q3_k_s": 3.5, "q3_k_m": 3.9, "q3_k_l": 4.3, "iq4_xs": 4.3, "iq4_nl": 4.5, "q4_0": 4.5,
    "q4_1": 5.0, "q4_k_s": 4.6, "q4_k_m": 4.85, "q5_0": 5.5, "q5_1": 6.0, "q5_k_s": 5.5, "q5_k_m": 5.7,
    "q6_k": 6.6, "q8_0": 8.5, "fp8": 8.0, "mxfp4": 4.25, "f16": 16.0, "bf16": 16.0, "fp16": 16.0, "f32": 32.0,
}
QUANT_TAG = re.compile(r"(?:^|[-_:.])((?:i?q\d(?:_[a-z0-9]+)*)|bf16|fp16|f16|f32|fp8|mxfp4)(?=$|[-_.])", re.IGNORECASE)
# Ollama's library default when nothing says otherwise
DEFAULT_BITS = 4.85
LOW_PRECISION_MAX_BITS = 5.0                  # Q4 and below
LOAD_OVERHEAD = 1.15
SUGGESTED = (("q8_0", 8.5), ("q6_K", 6.6))
KV_FLOOR = "q8_0"
LOW_KV_TYPES = {"q4_0", "q4_1", "iq4_nl", "q5_0", "q5_1"}


def quant_tag(model: Any) -> str:
    """Lower-case quantization of a model ("q4_k_m"): the quantization field, else the tag of the name."""
    level = str(getattr(model, "quantization", "") or "").strip().lower()
    if level:
        return level
    name = str(getattr(model, "name", "") or "")
    tag = name.split(":", 1)[1] if ":" in name else name
    match = QUANT_TAG.search(tag)
    return match.group(1).lower() if match else ""


def bits_per_weight(model: Any) -> float | None:
    tag = quant_tag(model)
    if not tag:
        return None
    if tag in BITS_PER_WEIGHT:
        return BITS_PER_WEIGHT[tag]
    digit = re.match(r"i?q(\d)", tag)
    return float(digit.group(1)) + 0.5 if digit else None


def estimated_bytes(params_b: float, bits: float) -> int:
    return int(params_b * 1e9 * bits / 8 * LOAD_OVERHEAD)


def base_name(model: Any) -> str:
    """Name without the quantization part of the tag: qwen3:4b-q8_0 -> qwen3:4b, qwen3:4b-instruct-q4_K_M -> qwen3:4b-instruct."""
    name = str(getattr(model, "name", "") or "")
    if ":" not in name:
        return name
    repo, tag = name.split(":", 1)
    match = QUANT_TAG.search(tag)
    if match:
        tag = (tag[:match.start()] + tag[match.end():]).strip("-_.")
    return f"{repo}:{tag or 'latest'}"


def quantization_advice(model_info: Any, free_memory_bytes: int | None, settings: Any = None) -> str | None:
    """
    Advice (English text, for a log line or a card) when a small model runs at Q4 or below and a higher-precision
    variant would fit in free_memory_bytes (the memory the model could use: free memory plus what it takes now).
    """
    try:
        profile = profile_of(model_info, settings)
        bits = bits_per_weight(model_info) or DEFAULT_BITS
        if (profile.size_class != SMALL or not wants("quant_advice", profile, settings) or not profile.params_b
                or bits > LOW_PRECISION_MAX_BITS or not free_memory_bytes):
            return None
        for tag, suggested_bits in SUGGESTED:
            needed = estimated_bytes(profile.params_b, suggested_bits)
            if needed <= free_memory_bytes:
                current = quant_tag(model_info).upper() or "Q4"
                return (f"{profile.name} runs at {current}: small models make noticeably more mistakes in code at "
                        f"4 bits or less. A {tag.upper()} variant (~{needed / 1e9:.1f} GB) would fit in the free "
                        f"memory: install it with `ollama pull {base_name(model_info)}-{tag}` if the library "
                        "offers that tag, and select it.")
    except Exception as exc:                          # a help: never a reason to fail
        logger.debug("Quantization advice skipped: %s", exc)
    return None


def same_model(a: Any, b: Any) -> bool:
    return base_name(a) == base_name(b)


def preferred_variant(candidates: list[Any], fits: Callable[[Any], bool]) -> Any | None:
    """
    The highest-precision variant that fits (fits(model) -> bool, from the caller's memory planner); when none
    fits, the smallest one. Only the variants of the first candidate's model are considered. None when empty.
    """
    if not candidates:
        return None
    variants = [model for model in candidates if same_model(model, candidates[0])]
    ranked = sorted(variants, key=lambda model: bits_per_weight(model) or DEFAULT_BITS, reverse=True)
    for model in ranked:
        try:
            if fits(model):
                return model
        except Exception as exc:                      # unsure: try the next, smaller one
            logger.debug("Fit check failed for %s: %s", getattr(model, "name", "?"), exc)
    return ranked[-1]


def kv_cache_floor(profile: ModelProfile, settings: Any = None) -> str:
    """Lowest KV cache type allowed for the model: "q8_0" for small models, "" (no floor) otherwise."""
    return KV_FLOOR if wants("kv_cache_floor", profile, settings) and profile.size_class == SMALL else ""


def apply_kv_floor(cache_type: str, profile: ModelProfile, settings: Any = None) -> str:
    """cache_type, raised to the floor of the model when it is a lower-precision type (q4_0 -> q8_0)."""
    floor = kv_cache_floor(profile, settings)
    requested = (cache_type or "f16").lower()
    return floor if floor and requested in LOW_KV_TYPES else (cache_type or "f16")
