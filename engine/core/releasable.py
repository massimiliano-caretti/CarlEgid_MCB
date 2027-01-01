"""
What holds memory now, and freeing it on request (I217 M4 b; the owner: "load modules when needed and drop them when
they are no longer needed, so they do not take RAM or video RAM").

Each component that keeps something loaded registers a Releasable at start-up (engine/app/release.py): Python
kernels, terminals, browser sessions, Julia sessions, the accurate speech model, the cloned-voice worker, ComfyUI's
memory, the models Ollama keeps loaded. Their own idle timers stay as they were (same thresholds); this registry
adds the read-out (GET /api/system/loaded) and "free it now" (POST /api/system/release), which releases only what is
IDLE: a kernel running code, a transcription in progress, a model while a turn runs are never touched.
"""

from __future__ import annotations

import inspect
import logging
from dataclasses import dataclass
from typing import Any, Callable

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Releasable:
    name: str                                         # what the owner reads ("Python kernels")
    feature: str                                      # engine/core/features.py
    loaded: Callable[[], Any]                         # how much is loaded now (a count, or names); 0 / [] = nothing
    release: Callable[[], Any]                        # frees what is idle now (sync or async); returns what it freed


class ReleaseRegistry:
    def __init__(self) -> None:
        self._items: dict[str, Releasable] = {}

    def register(self, item: Releasable) -> None:
        self._items[item.name] = item

    def names(self) -> list[str]:
        return list(self._items)

    async def loaded(self) -> list[dict]:
        """[{name, feature, loaded}] of every registered component (a failing probe reads as "unknown")."""
        rows = []
        for item in self._items.values():
            try:
                value = await _maybe_await(item.loaded())
            except Exception as exc:                       # a probe never breaks the read-out
                logger.debug("Release: %s not probed: %s", item.name, exc)
                value = "unknown"
            rows.append({"name": item.name, "feature": item.feature, "loaded": value})
        return rows

    async def release_idle(self) -> list[dict]:
        """Frees what is idle in every component; [{name, freed}] (an error is reported, the others go on)."""
        results = []
        for item in self._items.values():
            try:
                freed = await _maybe_await(item.release())
            except Exception as exc:
                logger.warning("Release: %s not freed: %s", item.name, exc)
                freed = f"error: {exc}"
            results.append({"name": item.name, "freed": freed})
        return results


async def _maybe_await(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value
