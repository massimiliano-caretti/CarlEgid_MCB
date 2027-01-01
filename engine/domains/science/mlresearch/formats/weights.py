"""safetensors and GGUF: tensor headers read without loading the weights."""

from __future__ import annotations

import json
import math
import mmap
import struct
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.formats.common import (
    GGML_TYPES,
    GGUF_FILE_TYPES,
    MAX_ARRAY_KEEP,
    MAX_HEADER_BYTES,
    MAX_LISTED,
    FormatError,
)

# --------------------------------------------------------------------------- #
# safetensors
# --------------------------------------------------------------------------- #

def read_safetensors(path: str | Path) -> dict:
    file = Path(path)
    size = file.stat().st_size
    with file.open("rb") as handle:
        head = handle.read(8)
        if len(head) < 8:
            raise FormatError(f"{file.name}: too short for a safetensors file")
        (length,) = struct.unpack("<Q", head)
        if length <= 0 or length > min(MAX_HEADER_BYTES, size - 8):
            raise FormatError(f"{file.name}: not a safetensors file (header length {length})")
        try:
            header = json.loads(handle.read(length).decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise FormatError(f"{file.name}: invalid safetensors header ({exc})") from None
    if not isinstance(header, dict):
        raise FormatError(f"{file.name}: invalid safetensors header")
    metadata = header.pop("__metadata__", {}) or {}
    tensors, params, dtypes = [], 0, {}
    for name, info in header.items():
        shape = [int(v) for v in info.get("shape", [])]
        count = math.prod(shape) if shape else 1
        params += count
        dtype = str(info.get("dtype"))
        dtypes[dtype] = dtypes.get(dtype, 0) + count
        tensors.append({"name": name, "dtype": dtype, "shape": shape})
    return {"format": "safetensors", "file": str(file), "size_bytes": size, "tensors": len(tensors),
            "params": params, "dtypes": dtypes, "metadata": metadata,
            "listed": tensors[:MAX_LISTED], "safe_to_load": True,
            "note": "safetensors holds only tensors: safe to load whatever its source"}


# --------------------------------------------------------------------------- #
# GGUF
# --------------------------------------------------------------------------- #

class _Reader:
    def __init__(self, data: Any):
        self.data = data
        self.pos = 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.pos + n > len(self.data):
            raise FormatError("truncated file")
        chunk = self.data[self.pos:self.pos + n]
        self.pos += n
        return bytes(chunk)

    def unpack(self, fmt: str) -> Any:
        size = struct.calcsize(fmt)
        return struct.unpack(fmt, self.take(size))[0]


_GGUF_SCALARS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}


def _gguf_string(reader: _Reader, long_lengths: bool) -> str:
    length = reader.unpack("<Q" if long_lengths else "<I")
    if length > 64 * 1024 * 1024:
        raise FormatError("implausible GGUF string length")
    return reader.take(length).decode("utf-8", errors="replace")


def _gguf_value(reader: _Reader, kind: int, long_lengths: bool) -> Any:
    if kind in _GGUF_SCALARS:
        return reader.unpack(_GGUF_SCALARS[kind])
    if kind == 8:
        return _gguf_string(reader, long_lengths)
    if kind == 9:
        inner = reader.unpack("<I")
        count = reader.unpack("<Q" if long_lengths else "<I")
        if inner in _GGUF_SCALARS and count > MAX_ARRAY_KEEP:
            reader.pos += struct.calcsize(_GGUF_SCALARS[inner]) * count           # skipped, only counted
            if reader.pos > len(reader.data):
                raise FormatError("truncated GGUF array")
            return {"array_of": count}
        values = [_gguf_value(reader, inner, long_lengths) for _ in range(count)]
        return values if count <= MAX_ARRAY_KEEP else {"array_of": count, "first": values[:5]}
    raise FormatError(f"unknown GGUF value type {kind}")


def read_gguf(path: str | Path) -> dict:
    file = Path(path)
    size = file.stat().st_size
    with file.open("rb") as handle:
        if handle.read(4) != b"GGUF":
            raise FormatError(f"{file.name}: not a GGUF file (no GGUF magic)")
        handle.seek(0)
        with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
            reader = _Reader(data)
            reader.pos = 4
            version = reader.unpack("<I")
            long_lengths = version >= 2
            tensor_count = reader.unpack("<Q" if long_lengths else "<I")
            kv_count = reader.unpack("<Q" if long_lengths else "<I")
            if kv_count > 1_000_000 or tensor_count > 10_000_000:
                raise FormatError(f"{file.name}: implausible GGUF counts")
            metadata: dict[str, Any] = {}
            for _ in range(kv_count):
                key = _gguf_string(reader, long_lengths)
                metadata[key] = _gguf_value(reader, reader.unpack("<I"), long_lengths)
            tensors, params, types = [], 0, {}
            for _ in range(tensor_count):
                name = _gguf_string(reader, long_lengths)
                dims = [reader.unpack("<Q" if long_lengths else "<I") for _ in range(reader.unpack("<I"))]
                kind = GGML_TYPES.get(reader.unpack("<I"), "unknown")
                reader.unpack("<Q")                                                   # offset in the data block
                count = math.prod(dims) if dims else 1
                params += count
                types[kind] = types.get(kind, 0) + count
                tensors.append({"name": name, "type": kind, "shape": dims})
    file_type = metadata.get("general.file_type")
    return {"format": "gguf", "file": str(file), "version": version, "size_bytes": size, "tensors": tensor_count,
            "params": params, "tensor_types": types,
            "architecture": metadata.get("general.architecture"), "name": metadata.get("general.name"),
            "license": metadata.get("general.license"),
            "quantization": GGUF_FILE_TYPES.get(file_type, file_type) if file_type is not None else None,
            "context_length": next((v for k, v in metadata.items() if k.endswith(".context_length")), None),
            "vocab_size": (tokens.get("array_of") if isinstance(tokens := metadata.get("tokenizer.ggml.tokens"), dict)
                           else len(tokens) if isinstance(tokens, list) else None),
            "metadata": {k: (v if not isinstance(v, str) or len(v) <= 300 else f"<text of {len(v)} characters>")
                         for k, v in metadata.items()
                         if not k.startswith("tokenizer.ggml.") or not isinstance(v, (dict, list))},
            "listed": tensors[:MAX_LISTED], "safe_to_load": True,
            "note": "GGUF holds tensors and metadata only: no code"}
