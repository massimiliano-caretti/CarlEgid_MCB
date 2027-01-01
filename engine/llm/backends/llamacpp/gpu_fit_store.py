"""
What the starts of a local model taught about its GPU memory, per model + llama.cpp build + context + KV type + draft +
adapters, in data/llamacpp_gpu_fit.json (gpu_fit.py uses it):

  extra_mb        margin learned from out-of-memory failures (raised by what the retry had to drop, or when the first
                  prompt left less than SAFETY_MB free; lowered by one layer's cost when a first prompt left room for
                  one more layer), capped at gpu_fit.MAX_EXTRA_SHARE of the VRAM
  compute_mb      the compute buffers llama.cpp measured (its log at verbosity 4)
  worked_layers   the layer count that last served a first prompt (a retry never goes above it)
  failed_layers   the layer count that last ran out of memory
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from engine.llm.backends.llamacpp.common import logger
from engine.llm.backends.llamacpp.gpu_fit import SAFETY_MB, max_extra_mb

FILE_NAME = "llamacpp_gpu_fit.json"
MAX_ENTRIES = 32                         # the oldest go (a removed model or an old build leaves one behind)


def fit_key(model: str, build: str, context: int, cache_type: str, draft: str, adapters: int) -> str:
    return "|".join((model, build, str(int(context)), cache_type or "f16", os.path.basename(draft or "") or "-",
                     str(int(adapters))))


class GpuFitStore:
    def __init__(self, file: Path):
        self._file = Path(file)
        self._entries: dict[str, dict] = self._load()

    def _load(self) -> dict[str, dict]:
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            logger.warning("llama.cpp GPU fit file unreadable (%s): every model is sized from scratch", exc)
            return {}
        entries = data.get("entries") if isinstance(data, dict) else None
        return {str(k): v for k, v in (entries or {}).items() if isinstance(v, dict)}

    def get(self, key: str) -> dict:
        return dict(self._entries.get(key) or {})

    def failed(self, key: str, layers: int | None, shortfall_mb: int, total_mb: int) -> dict:
        """An out-of-memory failure at `layers`: the margin grows by what the retry drops."""
        state = self.get(key)
        state["extra_mb"] = min(int(state.get("extra_mb") or 0) + max(0, int(shortfall_mb)), max_extra_mb(total_mb))
        state["failed_layers"] = layers
        return self._put(key, state)

    def worked(self, key: str, layers: int | None, spare_mb: int, cost_mb: float, total_mb: int,
               compute_mb: int = 0) -> dict:
        """A first prompt served with `spare_mb` of VRAM still free (measured): the margin follows what was left."""
        state = self.get(key)
        extra = int(state.get("extra_mb") or 0)
        if spare_mb < SAFETY_MB:
            extra += SAFETY_MB - spare_mb
        elif extra > 0 and spare_mb >= SAFETY_MB + cost_mb:
            extra = max(0, extra - int(cost_mb))
        state["extra_mb"] = min(extra, max_extra_mb(total_mb))
        state["spare_mb"] = int(spare_mb)
        if layers is not None:
            state["worked_layers"] = int(layers)
        if compute_mb > 0:
            state["compute_mb"] = int(compute_mb)
        return self._put(key, state)

    def _put(self, key: str, state: dict) -> dict:
        state["updated"] = time.time()
        self._entries[key] = state
        if len(self._entries) > MAX_ENTRIES:
            oldest = sorted(self._entries, key=lambda k: float(self._entries[k].get("updated") or 0))
            for stale in oldest[:len(self._entries) - MAX_ENTRIES]:
                self._entries.pop(stale, None)
        from engine.core.atomic_write import atomic_write

        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self._file, json.dumps({"entries": self._entries}, indent=1, sort_keys=True))
        except OSError as exc:
            logger.warning("llama.cpp GPU fit not saved: %s", exc)
        return dict(state)
