"""
The size of a model in billions of parameters, from what Ollama reports ("7.6B", "494.03M") or, without it, from the
size tag of its name ("qwen3:4b", "qwen2.5-coder:1.5b-instruct"). Moved down from engine.agents.tool_choice.few_shot
(G:001.0073, C4): the model profiles of the catalogue read it.
"""

from __future__ import annotations

import re

SIZE_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*([KMBT])\b", re.IGNORECASE)
NAME_SIZE_PATTERN = re.compile(r"(?:^|[:\-_])(\d+(?:\.\d+)?)b\b", re.IGNORECASE)
SCALE = {"k": 1e-6, "m": 1e-3, "b": 1.0, "t": 1e3}


def parameters_in_billions(parameter_size: str | None, model_name: str = "") -> float | None:
    """'7.6B' -> 7.6, '494.03M' -> 0.494; without parameter_size the tag of the name ('qwen3:4b'); None = unknown."""
    match = SIZE_PATTERN.search(parameter_size or "")
    if match:
        return float(match.group(1)) * SCALE[match.group(2).lower()]
    match = NAME_SIZE_PATTERN.search(model_name or "")
    return float(match.group(1)) if match else None


__all__ = ["NAME_SIZE_PATTERN", "SCALE", "SIZE_PATTERN", "parameters_in_billions"]
