"""
Torch-free reading of a Hugging Face model folder (config.json, tokenizer files, safetensors sizes).

Used by the engine to validate a steered model before any worker is started: layer count and
hidden size (direction file shape), chat-template features (tools, enable_thinking), weight size
(VRAM estimate).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

MB = 1024 * 1024
# Bytes per parameter of the loaded weights relative to the bf16/fp16 safetensors on disk
QUANTIZATION_FACTOR = {"none": 1.0, "8bit": 0.55, "4bit": 0.32}
# Activations, CUDA context and a moderate KV cache on top of the weights
OVERHEAD_FACTOR = 1.15
OVERHEAD_MB = 600


class ModelFolderError(ValueError):
    """The folder is not a usable Hugging Face causal language model."""


@dataclass
class ModelFolder:
    path: str
    model_type: str = ""
    architectures: tuple[str, ...] = ()
    n_layers: int = 0
    hidden: int = 0
    context_length: int = 0
    weight_bytes: int = 0
    torch_dtype: str = ""
    has_tools: bool = False
    has_thinking: bool = False

    def to_dict(self) -> dict:
        data = asdict(self)
        data["architectures"] = list(self.architectures)
        return data

    def parameter_count(self) -> float:
        """Parameters from the weight bytes on disk: 4 bytes each in float32, 2 in bf16/fp16 (review 2026-10-29)."""
        return self.weight_bytes / (4 if self.torch_dtype in ("float32", "torch.float32") else 2)

    def estimated_vram_mb(self, quantization: str = "none") -> int:
        factor = QUANTIZATION_FACTOR.get(quantization or "none", 1.0)
        weights = self.weight_bytes
        if self.torch_dtype in ("float32", "torch.float32"):
            weights //= 2                           # loaded as bf16/fp16 on the GPU
        return int(weights * factor * OVERHEAD_FACTOR / MB) + OVERHEAD_MB


def _text_config(config: dict) -> dict:
    """Multimodal configs (e.g. Gemma 3, Qwen-VL) keep the language model under text_config."""
    text = config.get("text_config")
    return {**config, **text} if isinstance(text, dict) else config


def _chat_template(folder: Path) -> str:
    texts = []
    for name in ("chat_template.jinja", "chat_template.json"):
        file = folder / name
        if file.is_file():
            texts.append(file.read_text(encoding="utf-8", errors="replace"))
    try:
        tokenizer_config = json.loads((folder / "tokenizer_config.json").read_text(encoding="utf-8"))
        template = tokenizer_config.get("chat_template")
        if isinstance(template, list):
            texts += [str(t.get("template", "")) for t in template if isinstance(t, dict)]
        elif template:
            texts.append(str(template))
    except (OSError, ValueError):
        pass
    return "\n".join(texts)


def read_model_folder(path: str | Path) -> ModelFolder:
    folder = Path(path).expanduser()
    config_file = folder / "config.json"
    if not config_file.is_file():
        raise ModelFolderError(f"{folder}: config.json not found (expected a Hugging Face model folder)")
    try:
        config = _text_config(json.loads(config_file.read_text(encoding="utf-8")))
    except ValueError as exc:
        raise ModelFolderError(f"{config_file}: invalid JSON ({exc})") from exc
    n_layers = int(config.get("num_hidden_layers") or config.get("n_layer") or config.get("num_layers") or 0)
    hidden = int(config.get("hidden_size") or config.get("n_embd") or config.get("d_model") or 0)
    if not n_layers or not hidden:
        raise ModelFolderError(f"{config_file}: num_hidden_layers / hidden_size not found")
    weights = sum(f.stat().st_size for f in folder.glob("*.safetensors"))
    if not weights:
        weights = sum(f.stat().st_size for f in folder.glob("*.bin"))
    if not weights:
        raise ModelFolderError(f"{folder}: no *.safetensors weights found")
    template = _chat_template(folder)
    return ModelFolder(
        path=str(folder), model_type=str(config.get("model_type") or ""),
        architectures=tuple(config.get("architectures") or ()), n_layers=n_layers, hidden=hidden,
        context_length=int(config.get("max_position_embeddings") or 0), weight_bytes=weights,
        torch_dtype=str(config.get("torch_dtype") or config.get("dtype") or ""),
        has_tools="tools" in template, has_thinking="enable_thinking" in template,
    )
