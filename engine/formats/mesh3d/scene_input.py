"""
The scene a model writes, read as it comes (live 2026-11-05, lfm2.5:8b asked for STL objects): JSON text, or the part
list written as Python ("[{'shape': 'box', ...}]"); a part whose shape is nested with its type ({"shape": {"type":
"box", "size": [...]}}) is flattened. Anything else is left as it is for scene.build_scene to explain.
"""

from __future__ import annotations

import ast
import json
from typing import Any


def parsed(text: str) -> Any:
    """The scene of a text: JSON, else a Python literal; raises ValueError (the JSON error) when it is neither."""
    try:
        return json.loads(text)
    except ValueError as error:
        try:
            return ast.literal_eval(text.strip())
        except (ValueError, SyntaxError, MemoryError, RecursionError):
            raise error from None


def as_scene(data: Any) -> Any:
    """A bare part list as a scene ({"parts": [...]}); anything else unchanged."""
    return {"parts": data} if isinstance(data, list) else data


def flat(spec: dict) -> dict:
    """A part with its shape nested ({"shape": {"type": "box", ...}}) as a flat part; any other part unchanged."""
    if not isinstance(spec.get("shape"), dict):
        return spec
    nested = spec["shape"]
    return {**nested, **{key: value for key, value in spec.items() if key != "shape"},
            "shape": nested.get("shape") or nested.get("type") or "box"}


__all__ = ["as_scene", "flat", "parsed"]
