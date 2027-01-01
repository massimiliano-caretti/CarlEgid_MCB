"""
The metadata of a GGUF file from its first bytes only (UNS-9): the Hub page reads a few megabytes of a remote GGUF
(an HTTP Range request, the owner's press) and gets the layer count, heads, context and quantisation the memory
estimate needs, without downloading the weights. The key/value section is parsed with the readers of
formats/weights.py; a section cut by the end of the bytes keeps the keys read so far (the architecture keys come
before the tokenizer's long vocabulary in every converter).
"""

from __future__ import annotations

from typing import Any

from engine.domains.science.mlresearch.formats.common import GGUF_FILE_TYPES, FormatError
from engine.domains.science.mlresearch.formats.weights import _Reader, _gguf_string, _gguf_value

MAX_KEYS = 100_000


def read_head(data: bytes) -> dict[str, Any]:
    """{"version", "metadata" (the keys read), "complete" (every key read), "architecture", "quantization",
    "context_length", "model_info" (the keys in the /api/show layout the KV-cache planner reads)}."""
    if data[:4] != b"GGUF":
        raise FormatError("not a GGUF file (no GGUF magic)")
    reader = _Reader(memoryview(data))
    reader.pos = 4
    version = reader.unpack("<I")
    long_lengths = version >= 2
    reader.unpack("<Q" if long_lengths else "<I")                       # tensor count
    keys = reader.unpack("<Q" if long_lengths else "<I")
    if keys > MAX_KEYS:
        raise FormatError("implausible GGUF key count")
    metadata: dict[str, Any] = {}
    complete = True
    for _ in range(keys):
        try:
            key = _gguf_string(reader, long_lengths)
            metadata[key] = _gguf_value(reader, reader.unpack("<I"), long_lengths)
        except FormatError:
            complete = False
            break
    architecture = str(metadata.get("general.architecture") or "")
    file_type = metadata.get("general.file_type")
    info = {key: value for key, value in metadata.items()
            if key == "general.architecture" or (architecture and key.startswith(architecture + "."))}
    return {"version": version, "complete": complete, "keys_read": len(metadata), "architecture": architecture,
            "name": str(metadata.get("general.name") or ""), "licence": str(metadata.get("general.license") or ""),
            "quantization": GGUF_FILE_TYPES.get(file_type, file_type) if file_type is not None else None,
            "context_length": metadata.get(f"{architecture}.context_length"),
            "parameters": metadata.get("general.size_label") or "", "model_info": info}
