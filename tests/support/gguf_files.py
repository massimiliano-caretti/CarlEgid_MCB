"""Tiny GGUF files for tests: a header with string metadata, no tensors and no weights."""

from __future__ import annotations

import struct
from pathlib import Path


def _string(text: str) -> bytes:
    data = text.encode()
    return struct.pack("<Q", len(data)) + data


def write_gguf(path: Path, **meta: str) -> Path:
    """A GGUF v3 with these string keys ('general_type' -> 'general.type'), followed by a tokenizer key."""
    keys = [(key.replace("_", "."), value) for key, value in meta.items()]
    keys.append(("tokenizer.ggml.model", "gpt2"))
    out = b"GGUF" + struct.pack("<IQQ", 3, 0, len(keys))
    for key, value in keys:
        out += _string(key) + struct.pack("<I", 8) + _string(value)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(out)
    return path


def model(path: Path, arch: str = "qwen35", name: str = "") -> Path:
    return write_gguf(path, general_architecture=arch, general_type="model", general_name=name)


def projector(path: Path) -> Path:
    return write_gguf(path, general_architecture="clip", general_type="mmproj")


def lora(path: Path, arch: str = "qwen35") -> Path:
    return write_gguf(path, general_architecture=arch, general_type="adapter", adapter_type="lora")
