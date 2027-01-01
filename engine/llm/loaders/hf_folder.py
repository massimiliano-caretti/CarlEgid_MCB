"""
What a Hugging Face model folder holds, read from its files only (no torch, no transformers, nothing imported):
config.json (architecture, model type, MLX quantisation) and the safetensors headers (every tensor's dtype and shape:
the exact parameter count, the source precision, the bytes). Pickle checkpoints (.bin / .pt) are never read.

A folder is a chat model when its architecture is a causal language model (…ForCausalLM / …LMHeadModel) or a
vision-language model (…ForConditionalGeneration with a text_config). An MLX-quantised folder (config.json
"quantization": {bits, group_size}) runs only on MLX: the GGUF converter cannot read its packed weights.
"""

from __future__ import annotations

import json
import os
import struct
from collections import Counter
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path

from engine.core.i18n import msg

HEADER_LIMIT = 100 * 1024 * 1024          # a safetensors header larger than this is not a model file
CAUSAL_SUFFIXES = ("ForCausalLM", "LMHeadModel")
VISION_SUFFIX = "ForConditionalGeneration"
DTYPE_BYTES = {"F64": 8, "F32": 4, "F16": 2, "BF16": 2, "I64": 8, "I32": 4, "I16": 2, "I8": 1, "U8": 1, "BOOL": 1,
               "F8_E4M3": 1, "F8_E5M2": 1}
OUTPUT_SUFFIX = "-GGUF"                    # <models_dir>/<folder>-GGUF/: what a conversion makes (never the source)


@dataclass
class HfFolder:
    name: str
    path: str
    architecture: str = ""
    model_type: str = ""
    kind: str = ""                         # text | vision | "" (not a chat model)
    mlx_quantized: bool = False            # packed MLX weights: MLX only
    parameter_count: int = 0
    dtype: str = ""                        # the most common tensor dtype (BF16, F16, F32...)
    weights_bytes: int = 0
    files: int = 0                         # safetensors files
    tokenizer: bool = False
    chat_template: bool = False
    converted: list[str] = field(default_factory=list)    # GGUFs already made beside it (<name>-GGUF/*.gguf)
    problem: str = ""                      # why it cannot be used ("" = fine)

    @property
    def chat(self) -> bool:
        return bool(self.kind) and not self.problem

    def to_dict(self) -> dict:
        data = asdict(self)
        data["parameters"] = data.pop("parameter_count")      # the API's key stays "parameters"
        return data


def read_header(path: Path) -> dict:
    """The JSON header of one safetensors file (ValueError when it is not one)."""
    with path.open("rb") as handle:
        raw = handle.read(8)
        if len(raw) != 8:
            raise ValueError("too short")
        (length,) = struct.unpack("<Q", raw)
        if not 2 <= length <= HEADER_LIMIT:
            raise ValueError("not a safetensors header")
        data = json.loads(handle.read(length))
    if not isinstance(data, dict):
        raise ValueError("not a safetensors header")
    return data


@lru_cache(maxsize=1024)
def _tensors(path: str, size: int, mtime_ns: int) -> tuple[int, tuple[tuple[str, int], ...]]:
    """(parameters, ((dtype, parameters), ...)) of one file, read once per file version."""
    header = read_header(Path(path))
    count: Counter = Counter()
    for name, tensor in header.items():
        if name == "__metadata__" or not isinstance(tensor, dict):
            continue
        elements = 1
        for dimension in tensor.get("shape") or []:
            elements *= int(dimension)
        count[str(tensor.get("dtype") or "?")] += elements
    return sum(count.values()), tuple(count.items())


def _kind(config: dict) -> tuple[str, str]:
    architectures = [str(item) for item in config.get("architectures") or [] if item]
    architecture = architectures[0] if architectures else ""
    if architecture.endswith(CAUSAL_SUFFIXES):
        return architecture, "text"
    if architecture.endswith(VISION_SUFFIX) and isinstance(config.get("text_config"), dict):
        return architecture, "vision"
    return architecture, ""


def converted_beside(folder: Path) -> list[str]:
    out = folder.parent / f"{folder.name}{OUTPUT_SUFFIX}"
    try:
        return sorted(str(path) for path in out.glob("*.gguf") if not path.name.endswith(".partial.gguf"))
    except OSError:
        return []


def inspect(folder: Path) -> HfFolder | None:
    """The folder's description, None when it is no Hugging Face model folder (no config.json or no safetensors)."""
    config_file = folder / "config.json"
    weights = sorted(folder.glob("*.safetensors"))
    if not config_file.is_file() or not weights:
        return None
    found = HfFolder(name=folder.name, path=str(folder), files=len(weights))
    try:
        config = json.loads(config_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        found.problem = msg("config.json is not readable")
        return found
    if not isinstance(config, dict):
        found.problem = msg("config.json is not readable")
        return found
    found.architecture, found.kind = _kind(config)
    found.model_type = str(config.get("model_type") or "")
    quantization = config.get("quantization") or config.get("quantization_config") or {}
    found.mlx_quantized = isinstance(quantization, dict) and "bits" in quantization and "group_size" in quantization
    found.tokenizer = any((folder / name).is_file() for name in ("tokenizer.json", "tokenizer.model"))
    found.chat_template = (folder / "chat_template.jinja").is_file() or _has_template(folder / "tokenizer_config.json")
    dtypes: Counter = Counter()
    for path in weights:
        try:
            stat = path.stat()
            parameters, by_dtype = _tensors(str(path), stat.st_size, stat.st_mtime_ns)
        except (OSError, ValueError):
            found.problem = msg("{file} is not a readable safetensors file", file=path.name)
            continue
        found.parameter_count += parameters
        found.weights_bytes += stat.st_size
        dtypes.update(dict(by_dtype))
    found.dtype = dtypes.most_common(1)[0][0] if dtypes else ""
    if not found.kind and not found.problem:
        found.problem = msg("Not a chat model ({architecture})", architecture=found.architecture or "?")
    elif not found.tokenizer and not found.problem:
        found.problem = msg("No tokenizer file")
    found.converted = converted_beside(folder)
    return found


def _has_template(path: Path) -> bool:
    try:
        return path.is_file() and "chat_template" in json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False


def folder_stamp(folder: Path) -> tuple:
    """What changes when the folder's files change (the scan's cache key): its mtime and its output folder's."""
    stamps = []
    for path in (folder, folder.parent / f"{folder.name}{OUTPUT_SUFFIX}"):
        try:
            stamps.append(os.stat(path).st_mtime_ns)
        except OSError:
            stamps.append(0)
    return tuple(stamps)


__all__ = ["DTYPE_BYTES", "HfFolder", "OUTPUT_SUFFIX", "converted_beside", "folder_stamp", "inspect", "read_header"]
