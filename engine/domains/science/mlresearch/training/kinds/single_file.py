"""
FEAT-15: the headers of single-file checkpoints (the standard library only: the engine and the training Python both
import this module). Nothing here reads a weight: a safetensors file is an 8-byte length + a JSON header (name ->
dtype, shape, offsets), a GGUF file a fixed header + key / value metadata + the tensor infos (name, dims, type), both
before the data.

  safetensors_header(path)   {name: (dtype, shape)} and the "__metadata__" mapping apart
  gguf_header(path)          ({name: (type name, shape)} in PyTorch order, {metadata key: value})
  header(path)               the right one of the two by the suffix: ({name: (dtype, shape)}, metadata)
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any, BinaryIO

MAX_SAFETENSORS_HEADER = 100 * 1024 * 1024
GGUF_MAGIC = b"GGUF"
# GGUF metadata value types (gguf spec): 0 u8, 1 i8, 2 u16, 3 i16, 4 u32, 5 i32, 6 f32, 7 bool, 8 string, 9 array,
# 10 u64, 11 i64, 12 f64
_SCALARS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}
GGML_TYPES = {0: "F32", 1: "F16", 2: "Q4_0", 3: "Q4_1", 6: "Q5_0", 7: "Q5_1", 8: "Q8_0", 9: "Q8_1", 10: "Q2_K",
              11: "Q3_K", 12: "Q4_K", 13: "Q5_K", 14: "Q6_K", 15: "Q8_K", 30: "BF16"}
MAX_ARRAY = 1_000_000


def safetensors_header(path: str | Path) -> tuple[dict[str, tuple[str, tuple[int, ...]]], dict]:
    with open(path, "rb") as handle:
        raw = handle.read(8)
        if len(raw) != 8:
            raise ValueError(f"{Path(path).name}: not a safetensors file")
        (size,) = struct.unpack("<Q", raw)
        if size <= 0 or size > MAX_SAFETENSORS_HEADER:
            raise ValueError(f"{Path(path).name}: not a safetensors file (header of {size} bytes)")
        data = json.loads(handle.read(size).decode("utf-8"))
    metadata = data.pop("__metadata__", {}) or {}
    return {name: (str(info.get("dtype")), tuple(int(n) for n in info.get("shape") or ())) for name, info in
            data.items() if isinstance(info, dict)}, metadata


def _read(handle: BinaryIO, fmt: str) -> Any:
    size = struct.calcsize(fmt)
    raw = handle.read(size)
    if len(raw) != size:
        raise ValueError("truncated GGUF header")
    return struct.unpack(fmt, raw)[0]


def _string(handle: BinaryIO) -> str:
    length = _read(handle, "<Q")
    if length > MAX_SAFETENSORS_HEADER:
        raise ValueError("GGUF string too long")
    return handle.read(length).decode("utf-8", errors="replace")


def _value(handle: BinaryIO, kind: int) -> Any:
    if kind in _SCALARS:
        return _read(handle, _SCALARS[kind])
    if kind == 8:
        return _string(handle)
    if kind == 9:
        inner, count = _read(handle, "<I"), _read(handle, "<Q")
        if count > MAX_ARRAY:
            raise ValueError("GGUF array too long")
        values = [_value(handle, inner) for _ in range(count)]
        return values if len(values) <= 64 else f"<{len(values)} values>"
    raise ValueError(f"GGUF value type {kind}")


def gguf_header(path: str | Path) -> tuple[dict[str, tuple[str, tuple[int, ...]]], dict]:
    """The tensor infos (shape reversed to PyTorch's order: GGUF lists the fastest dimension first)."""
    with open(path, "rb") as handle:
        if handle.read(4) != GGUF_MAGIC:
            raise ValueError(f"{Path(path).name}: not a GGUF file")
        version = _read(handle, "<I")
        if version < 2:
            raise ValueError(f"{Path(path).name}: GGUF version {version} (2 or later is read)")
        tensors, entries = _read(handle, "<Q"), _read(handle, "<Q")
        metadata = {}
        for _ in range(entries):
            key = _string(handle)
            metadata[key] = _value(handle, _read(handle, "<I"))
        found = {}
        for _ in range(tensors):
            name = _string(handle)
            dims = [_read(handle, "<Q") for _ in range(_read(handle, "<I"))]
            kind = _read(handle, "<I")
            _read(handle, "<Q")                                   # the data offset
            found[name] = (GGML_TYPES.get(kind, f"type{kind}"), tuple(reversed(dims)))
    return found, metadata


def header(path: str | Path) -> tuple[dict[str, tuple[str, tuple[int, ...]]], dict]:
    return gguf_header(path) if str(path).lower().endswith(".gguf") else safetensors_header(path)


__all__ = ["gguf_header", "header", "safetensors_header"]
