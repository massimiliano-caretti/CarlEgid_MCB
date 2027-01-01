"""
What the next model needs free on the GPU (RT-2's coordinator, coordinator.py; moved out of it for its size and
re-exported there): its weights in MB (a file, a folder's files, the model file a Strata run config names), or a share
of the card (vLLM's --gpu-memory-utilization, which it needs free or it fails to start).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from engine.llm.engines import VLLM

MB = 1024 * 1024


@dataclass
class Need:
    """What the next model needs free on the GPU: its weights (MB), or a share of the card (vLLM)."""
    weights_mb: int = 0
    card_share: float = 0.0

    def mb(self, total_mb: int) -> int:
        return max(int(self.weights_mb), int(self.card_share * total_mb) if total_mb else 0)


_SIZES: dict[tuple[str, int], int] = {}
WEIGHT_FILES_MAX = 5000


def path_mb(path: str) -> int:
    """MB of the weights at `path`: a file, a folder's files, or the model file a Strata run config names (0 =
    unknown). Cached by path and modification time."""
    path = os.path.expanduser(str(path or ""))
    try:
        stamp = os.stat(path)
    except OSError:
        return 0
    key = (path, stamp.st_mtime_ns)
    if key in _SIZES:
        return _SIZES[key]
    if os.path.isdir(path):
        total, seen = 0, 0
        for folder, _, files in os.walk(path):
            for name in files:
                seen += 1
                if seen > WEIGHT_FILES_MAX:
                    break
                try:
                    total += os.path.getsize(os.path.join(folder, name))
                except OSError:
                    pass
        size = total
    elif path.endswith(".json"):
        from engine.llm.engines.identity import strata_config

        found = strata_config(path)
        file = os.path.expanduser(found.model_file) if found is not None and found.model_file else ""
        size = os.path.getsize(file) if file and os.path.isfile(file) else 0
    else:
        size = stamp.st_size
    _SIZES[key] = size // MB
    return size // MB


def need_of(engine: str, argv: list[str] | None, values: dict[str, Any] | None) -> Need:
    """What `engine` started with this command needs free (Need)."""
    if engine == VLLM:
        share = 0.9                                   # vLLM's default gpu_memory_utilization
        for index, part in enumerate(argv or []):
            text = part.split("=", 1)[1] if part.startswith("--gpu-memory-utilization=") else \
                (argv[index + 1] if part == "--gpu-memory-utilization" and index + 1 < len(argv) else "")
            try:
                share = float(text) if text else share
            except ValueError:
                pass
        return Need(card_share=share)
    return Need(weights_mb=path_mb(str((values or {}).get("model_path") or "")))


__all__ = ["Need", "need_of", "path_mb"]
