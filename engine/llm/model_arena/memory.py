"""
The memory side of a Model Arena run, on any machine.

  snapshot   what Ollama has loaded before the run (name, context, embedding or not), and the client's own context
             record of the two models (put back afterwards)
  together   both models can stay loaded at once (residency.can_coexist True): then nothing is unloaded between
             them. Unknown (None) or False: one after the other, never both loaded
  make_room  a model that would not fit beside the loaded ones: they are unloaded first (and waited for), so the
             model loads whole and its load time and VRAM are its own, not Ollama's eviction
  restore    the arena's models that were not loaded before are unloaded; the chat models loaded before and missing
             now are loaded again with the context they had (an empty chat request, as the warm-up does). Skipped
             while a chat turn runs: that turn loads what it needs itself. An embedding model unloaded to make room
             loads again at its next use, as after an image generation.

Ollama's own models only: CarlEgid's llama-server and the remote models are never unloaded here.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

UNLOAD_WAIT_S = 60.0                     # Ollama frees a large model in tens of seconds
POLL_S = 0.5
EMBEDDING_HINTS = ("embed", "bge", "minilm", "e5-")     # as residency.LoadedModel.is_embedding
MB = 1024 * 1024


@dataclass(frozen=True)
class Loaded:
    name: str
    size: int = 0
    size_vram: int = 0
    context: int | None = None

    @property
    def embedding(self) -> bool:
        return any(hint in self.name.lower() for hint in EMBEDDING_HINTS)


def _entry(row: dict) -> Loaded:
    return Loaded(name=str(row.get("name") or row.get("model") or ""), size=int(row.get("size") or 0),
                  size_vram=int(row.get("size_vram") or 0), context=row.get("context_length") or None)


class ArenaMemory:
    def __init__(self, services: "ModelAccess", *, wait_s: float = UNLOAD_WAIT_S, poll_s: float = POLL_S,
                 clock: Callable[[], float] = time.monotonic):
        self.ollama = services.ollama
        self.residency = getattr(services, "residency", None)
        self.planner = getattr(services, "memory_planner", None)
        self.wait_s, self.poll_s, self.clock = wait_s, poll_s, clock
        self.before: list[Loaded] = []
        self.models: tuple[str, ...] = ()
        self._contexts: dict[str, int | None] = {}

    # ------------------------------------------------------------------ reading
    async def loaded(self) -> list[Loaded]:
        """Ollama's /api/ps now (never the client's 2-second cache)."""
        try:
            rows = await self.ollama.loaded_models(max_age=0)
        except Exception as exc:                       # Ollama busy: nothing known, nothing unloaded
            logger.debug("Model Arena: /api/ps not read: %s", exc)
            return []
        return [entry for entry in map(_entry, rows or []) if entry.name]

    async def entry(self, name: str) -> Loaded | None:
        return next((model for model in await self.loaded() if model.name == name), None)

    async def snapshot(self, models: tuple[str, str]) -> list[Loaded]:
        self.models = tuple(dict.fromkeys(models))
        self.before = sorted(await self.loaded(), key=lambda model: model.size, reverse=True)
        record = getattr(self.ollama, "_loaded_context", None)
        self._contexts = {name: (record or {}).get(name) for name in self.models}
        return self.before

    def was_loaded(self, name: str) -> bool:
        return any(model.name == name for model in self.before)

    async def together(self) -> bool:
        if self.residency is None or len(self.models) < 2:
            return len(self.models) < 2
        self.residency.invalidate()
        try:
            return await self.residency.can_coexist(list(self.models)) is True
        except Exception as exc:
            logger.debug("Model Arena: can_coexist failed: %s", exc)
            return False

    async def planned_mb(self, info: Any, num_ctx: int) -> int | None:
        """The memory planner's estimate of weights + KV cache at this context (no decision is recorded)."""
        if self.planner is None or info is None:
            return None
        try:
            estimate = await self.planner.fit_estimate(info, num_ctx)
        except Exception as exc:
            logger.debug("Model Arena: no planner estimate for %s: %s", getattr(info, "name", "?"), exc)
            return None
        needed = estimate.get("needed_mb")
        return int(needed) if isinstance(needed, (int, float)) else None

    # ------------------------------------------------------------------ unloading
    def _busy(self, name: str) -> bool:
        running = getattr(self.residency, "chat_turn_running", None)
        return bool(running and running(name))

    async def _unload(self, names: list[str]) -> list[str]:
        done = []
        for name in names:
            try:
                await self.ollama.unload_model(name)
                done.append(name)
            except Exception as exc:
                logger.warning("Model Arena: %s not unloaded: %s", name, exc)
        if done:
            await self._wait_gone(set(done))
        if self.residency is not None:
            self.residency.invalidate()
        return done

    async def _wait_gone(self, names: set[str]) -> None:
        deadline = self.clock() + self.wait_s
        while names & {model.name for model in await self.loaded()}:
            if self.clock() >= deadline:
                logger.info("Model Arena: %s still loaded after %.0f s", ", ".join(sorted(names)), self.wait_s)
                return
            await asyncio.sleep(self.poll_s)

    async def make_room(self, name: str) -> list[str]:
        """Unloads the models `name` would evict (none when it fits beside them, or when it cannot be told)."""
        if self.residency is None:
            return []
        self.residency.invalidate()
        try:
            if await self.residency.fits_alongside(name):
                return []
        except Exception as exc:
            logger.debug("Model Arena: fits_alongside failed: %s", exc)
            return []
        others = [model.name for model in await self.loaded() if model.name != name and not self._busy(model.name)]
        return await self._unload(others)

    async def free(self, name: str) -> list[str]:
        """Between the two answers: the first model goes when the two cannot stay loaded together."""
        if self.was_loaded(name) or self._busy(name) or await self.entry(name) is None:
            return []
        return await self._unload([name])

    # ------------------------------------------------------------------ restoring
    async def restore(self, chat_running: bool) -> dict:
        now = {model.name for model in await self.loaded()}
        extra = [name for name in self.models if name in now and not self.was_loaded(name) and not self._busy(name)]
        unloaded = await self._unload(extra) if extra else []
        reloaded = []
        if not chat_running:
            present = {model.name for model in await self.loaded()} if unloaded else now
            for model in self.before:
                if model.embedding or model.name in present:
                    continue
                options = {"num_ctx": int(model.context)} if model.context else None
                try:
                    await self.ollama.chat(model.name, [], options=options)      # only loads it (warm_up.py)
                    reloaded.append(model.name)
                except Exception as exc:
                    logger.warning("Model Arena: %s not loaded again: %s", model.name, exc)
        record = getattr(self.ollama, "_loaded_context", None)
        if isinstance(record, dict):
            for name, context in self._contexts.items():
                if context is None:
                    record.pop(name, None)
                else:
                    record[name] = context
        if self.residency is not None:
            self.residency.invalidate()
        return {"unloaded": unloaded, "reloaded": reloaded, "skipped": "chat" if chat_running else ""}
