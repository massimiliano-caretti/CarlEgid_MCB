"""
The header of a GGUF file read directly (metadata + tensor list, no weights), shaped like Ollama's /api/show answer
({"model_info", "tensors", "template", "capabilities"}) so a local model is profiled by the same code as an Ollama one
(profile.profile_from_show, kv_cache.kv_layout). Only the start of the file is read, through mmap.
"""

from __future__ import annotations

import mmap
import os
import struct
from typing import Any


# ggml tensor type ids -> names (the GGML_TYPE_SIZES keys of profile.py)
GGML_TYPE_NAMES = {0: "F32", 1: "F16", 2: "Q4_0", 3: "Q4_1", 6: "Q5_0", 7: "Q5_1", 8: "Q8_0", 9: "Q8_1", 10: "Q2_K",
                   11: "Q3_K", 12: "Q4_K", 13: "Q5_K", 14: "Q6_K", 15: "Q8_K", 16: "IQ2_XXS", 17: "IQ2_XS",
                   18: "IQ3_XXS", 19: "IQ1_S", 20: "IQ4_NL", 21: "IQ3_S", 22: "IQ2_S", 23: "IQ4_XS", 24: "I8",
                   25: "I16", 26: "I32", 27: "I64", 28: "F64", 29: "IQ1_M", 30: "BF16", 34: "TQ1_0", 35: "TQ2_0",
                   39: "MXFP4"}
SCALARS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}
STRING, ARRAY = 8, 9
KEPT_ARRAY = 4096                     # longer arrays (the tokenizer's) are skipped, not kept
TEMPLATE_KEY = "tokenizer.chat_template"


class GgufError(ValueError):
    """Not a GGUF file, or a truncated / implausible header."""


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

class _Cursor:
    def __init__(self, data):
        self.data, self.pos = data, 0

    def unpack(self, fmt: str):
        size = struct.calcsize(fmt)
        if self.pos + size > len(self.data):
            raise GgufError("truncated GGUF header")
        value = struct.unpack_from(fmt, self.data, self.pos)[0]
        self.pos += size
        return value

    def string(self) -> str:
        length = self.unpack("<Q")
        if length > 64 << 20 or self.pos + length > len(self.data):
            raise GgufError("implausible GGUF string")
        text = bytes(self.data[self.pos:self.pos + length]).decode("utf-8", "replace")
        self.pos += length
        return text

    def value(self, kind: int) -> Any:
        if kind in SCALARS:
            return self.unpack(SCALARS[kind])
        if kind == STRING:
            return self.string()
        if kind != ARRAY:
            raise GgufError(f"unknown GGUF value type {kind}")
        inner, count = self.unpack("<I"), self.unpack("<Q")
        if count > KEPT_ARRAY and inner in SCALARS:
            self.pos += struct.calcsize(SCALARS[inner]) * count        # skipped whole
            return None
        values = [self.value(inner) for _ in range(count)]
        return values if count <= KEPT_ARRAY else None


def read_header(path: str) -> dict:
    """{"model_info": metadata without the tokenizer arrays, "tensors": [{name, type, shape}], "template": str}."""
    with open(path, "rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if data[:4] != b"GGUF":
            raise GgufError(f"{os.path.basename(path)}: not a GGUF file")
        cursor = _Cursor(data)
        cursor.pos = 4
        if cursor.unpack("<I") < 2:
            raise GgufError("GGUF version 1 is not supported")
        tensor_count, kv_count = cursor.unpack("<Q"), cursor.unpack("<Q")
        if kv_count > 1_000_000 or tensor_count > 10_000_000:
            raise GgufError("implausible GGUF counts")
        info: dict[str, Any] = {}
        for _ in range(kv_count):
            key = cursor.string()
            value = cursor.value(cursor.unpack("<I"))
            if value is not None:
                info[key] = value
        tensors = []
        for _ in range(tensor_count):
            name = cursor.string()
            shape = [cursor.unpack("<Q") for _ in range(cursor.unpack("<I"))]
            kind = cursor.unpack("<I")
            cursor.unpack("<Q")                                        # offset in the data block
            tensors.append({"name": name, "type": GGML_TYPE_NAMES.get(kind, str(kind)), "shape": shape})
    template = info.pop(TEMPLATE_KEY, "") or ""
    info = {k: v for k, v in info.items() if not (k.startswith("tokenizer.") and isinstance(v, list))}
    return {"model_info": info, "tensors": tensors, "template": template}


def as_show(path: str, thinking: bool = True) -> dict:
    """The header as an /api/show answer (capabilities: tools when the template calls tools, thinking when asked)."""
    header = read_header(path)
    template = header["template"]
    capabilities = ["completion"] + (["tools"] if "tool" in template else []) + (["thinking"] if thinking else [])
    return {**header, "model_path": path, "capabilities": capabilities,
            "details": {"family": str(header["model_info"].get("general.architecture") or "")}}


def read_general(path: str, max_keys: int = 512) -> dict:
    """The metadata keys before the tokenizer's (general.*, the architecture's, adapter.*, clip.*): a quick look that
    tells a model from a projector or an adapter without walking the vocabulary arrays."""
    with open(path, "rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if data[:4] != b"GGUF":
            raise GgufError(f"{os.path.basename(path)}: not a GGUF file")
        cursor = _Cursor(data)
        cursor.pos = 4
        if cursor.unpack("<I") < 2:
            raise GgufError("GGUF version 1 is not supported")
        cursor.unpack("<Q")                                            # tensor count
        info: dict[str, Any] = {}
        for _ in range(min(cursor.unpack("<Q"), max_keys)):
            key = cursor.string()
            if key.startswith("tokenizer."):
                break
            value = cursor.value(cursor.unpack("<I"))
            if value is not None:
                info[key] = value
    return info
