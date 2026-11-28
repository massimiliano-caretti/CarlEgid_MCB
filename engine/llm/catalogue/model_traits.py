"""
What the model panel tells about a model beyond its capabilities (UNS-13): its quantisation, whether it is a
fine-tuned model, the sampling its own package sets, and whether Ollama renders its prompt in code.

  fine-tuned      an Ollama model whose Modelfile has an ADAPTER line (a LoRA on a base: what
                  scripts/training/lora_ollama.py exports), or a llama.cpp alias that applies one of its adapters
                  (llamacpp.local_models "<name>-<key>"). The value says which: "adapter" or the adapter's key
  quantisation    Ollama's details.quantization_level; for a GGUF served by llama.cpp its general.file_type
  own sampling    the PARAMETER lines of the Modelfile (Ollama packages the vendor's defaults there): the family
                  defaults of chat turns never replace them (engine/llm/catalogue/family_chat_sampling.py)
  renderer        RENDERER line: Ollama formats the prompt in its own code, its TEMPLATE is unused

Pure functions over what /api/show or a GGUF header already gave: no request of their own.
"""

from __future__ import annotations

from typing import Any

# llama.h LLAMA_FTYPE_* (general.file_type of a GGUF) -> the usual name
FILE_TYPES = {0: "F32", 1: "F16", 2: "Q4_0", 3: "Q4_1", 7: "Q8_0", 8: "Q5_0", 9: "Q5_1", 10: "Q2_K", 11: "Q3_K_S",
              12: "Q3_K_M", 13: "Q3_K_L", 14: "Q4_K_S", 15: "Q4_K_M", 16: "Q5_K_S", 17: "Q5_K_M", 18: "Q6_K",
              19: "IQ2_XXS", 20: "IQ2_XS", 21: "Q2_K_S", 22: "IQ3_XS", 23: "IQ3_XXS", 24: "IQ1_S", 25: "IQ4_NL",
              26: "IQ3_S", 27: "IQ3_M", 28: "IQ2_S", 29: "IQ2_M", 30: "IQ4_XS", 31: "IQ1_M", 32: "BF16",
              36: "TQ1_0", 37: "TQ2_0", 38: "MXFP4_MOE"}
# Sampling keys a Modelfile may set (Ollama's option names)
SAMPLING_PARAMETERS = ("temperature", "top_p", "top_k", "min_p", "typical_p", "repeat_penalty", "repeat_last_n",
                       "presence_penalty", "frequency_penalty")
ADAPTER = "adapter"


def _lines(modelfile: str | None):
    for line in (modelfile or "").splitlines():
        parts = line.strip().split(None, 1)
        if parts and not parts[0].startswith("#"):
            yield parts[0].upper(), (parts[1].strip() if len(parts) > 1 else "")


def fine_tuned_of_modelfile(modelfile: str | None) -> str | None:
    """"adapter" when the Modelfile applies a LoRA adapter, else None."""
    return ADAPTER if any(word == "ADAPTER" and value for word, value in _lines(modelfile)) else None


def renderer_of_modelfile(modelfile: str | None) -> str:
    """The RENDERER of the Modelfile ("" = the TEMPLATE renders the prompt)."""
    return next((value for word, value in _lines(modelfile) if word == "RENDERER"), "")


def _number(text: str) -> float | int | None:
    try:
        value = float(text)
    except ValueError:
        return None
    return int(value) if value.is_integer() and "." not in text and "e" not in text.lower() else value


def sampling_of_parameters(parameters: str | None) -> dict[str, Any]:
    """The sampling keys of /api/show "parameters" ("top_k 20" lines) with their values."""
    found: dict[str, Any] = {}
    for line in (parameters or "").splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[0] in SAMPLING_PARAMETERS:
            value = _number(parts[1].strip().strip('"'))
            if value is not None:
                found[parts[0]] = value
    return found


def quantization_of_gguf(model_info: dict | None) -> str | None:
    """The quantisation a GGUF header states (general.file_type), None when it states none."""
    value = (model_info or {}).get("general.file_type")
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return FILE_TYPES.get(value, f"type {value}")


__all__ = ["ADAPTER", "FILE_TYPES", "SAMPLING_PARAMETERS", "fine_tuned_of_modelfile", "quantization_of_gguf",
           "renderer_of_modelfile", "sampling_of_parameters"]
