"""Constants, errors and the SteeredModel record of the steering backend, and the helpers of its chat chunks."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

import httpx

from engine.core.i18n import msg
from engine.llm.activation_steering.directions import LayerSpecError, parse_layers


logger = logging.getLogger("engine.llm.activation_steering.backend")

PROJECT_ROOT = Path(__file__).resolve().parents[4]        # backend/ is a sub-package: one level deeper
SUFFIX = ":steered"
QUANTIZATIONS = ("none", "8bit", "4bit")
DEVICES = ("auto", "cuda", "cpu")
TOKEN_HEADER = "X-Steering-Token"
DURATIONS = ("prompt_eval_duration", "eval_duration")       # timed by the worker (P1-7), in ns like Ollama
SCALE_LIMIT = 100.0                                 # like ds4's /steer: -100..100 (useful range: about -1..2)


async def _stop_quietly(worker) -> None:
    try:
        await worker.stop()
    except Exception as exc:                          # already gone: nothing to free
        logger.debug("Steering worker stop after a failed start: %s", exc)


class SteeringError(RuntimeError):
    """A steered model cannot answer (worker missing, model too big, bad direction file...)."""


class _NeverRaised(Exception):
    """OllamaClient falls back to Ollama on backend.Unavailable: a steered model has no Ollama copy."""


def steered_name(name: str) -> str:
    name = (name or "").strip()
    return name if name.endswith(SUFFIX) else f"{name}{SUFFIX}"


def plain_name(name: str) -> str:
    """The name without the ':steered' suffix (a registered name as the owner typed it)."""
    name = (name or "").strip()
    return name[:-len(SUFFIX)].strip() if name.endswith(SUFFIX) else name


def model_name(name: str, direction: str = "") -> str:
    """The name a registered folder is listed and routed under (FEAT-3).

    '<name>:steered' only when a direction file is set; with no direction the model is the folder itself (a
    fine-tuning run's adapter or model, any Hugging Face folder), listed under its plain name. The plain name never
    collides with an Ollama model: Ollama lists every model with its tag ('<name>:latest'), and the save route
    refuses a name another source already lists (engine/api/routes/integrations/steering.py, name_taken).
    """
    return steered_name(name) if (direction or "").strip() else plain_name(name)


@dataclass
class SteeredModel:
    name: str
    path: str
    direction: str = ""                 # .f32 (ds4-compatible) / .npy / .safetensors ("" = the plain model, no suffix)
    ffn_scale: float = 1.0              # default 1 when a direction file is set (like ds4 --dir-steering-ffn)
    attn_scale: float = 0.0             # default 0 (like ds4 --dir-steering-attn)
    quantization: str = "none"          # none | 8bit | 4bit (needs bitsandbytes + accelerate in the worker env)
    device: str = "auto"                # auto | cuda | cpu
    dtype: str = "auto"
    max_context: int = 8192
    schedule: Any = None                # None, a list of per-token values, or {"type": "linear", ...}
    layers: str = ""                    # decoder layers steered: "" / "all" = every layer, or "8-20,24" (0-based)

    @classmethod
    def from_dict(cls, data: dict) -> "SteeredModel":
        known = {f.name for f in fields(cls)}
        item = cls(**{k: v for k, v in dict(data).items() if k in known})
        item.name = model_name(item.name or Path(item.path).name, item.direction)
        item.ffn_scale, item.attn_scale = float(item.ffn_scale), float(item.attn_scale)
        if item.quantization not in QUANTIZATIONS:
            raise ValueError(msg("Unknown quantization: {value}", value=item.quantization))
        if item.device not in DEVICES:
            raise ValueError(msg("Unknown device: {value}", value=item.device))
        item.layers = str(item.layers or "").strip()
        item.layers = "" if item.layers.lower() == "all" else item.layers
        try:
            parse_layers(item.layers)                                    # syntax only: the shape is checked by validate
        except LayerSpecError as exc:
            raise ValueError(msg("Invalid layers: {error}", error=exc)) from exc
        return item

    def to_dict(self) -> dict:
        return asdict(self)

    def worker_spec(self, device: str) -> dict:
        return {"path": self.path, "direction": self.direction, "layers": self.layers, "device": device,
                "dtype": self.dtype, "quantization": self.quantization}


def _chunk(model: str, kind: str, text: str) -> dict:
    message = {"role": "assistant", "content": text if kind == "content" else ""}
    if kind == "thinking":
        message["thinking"] = text
    return {"model": model, "message": message, "done": False}


def _error_text(response: httpx.Response, body: str | None = None) -> str:
    text = body if body is not None else response.text
    try:
        return str(json.loads(text).get("error") or text)[:500]
    except (ValueError, AttributeError):
        return text[:500]
