"""
The model calls of a recipe, through CarlEgid's own local client (services.ollama: Ollama, or CarlEgid's llama-server
for the models it serves) at background priority: the owner's chat always comes first.

Before every call (chat_first), the recipe waits while
  - a chat turn runs (any model), a benchmark holds the machine quiet (residency/quiet.py), or a GPU job holds the GPU
    (a generation, a fine-tuning run's lease: one GPU job at a time);
  - the call's model holds an active chat's prompt cache (residency D86: a call would overwrite it);
  - the model does not fit beside the loaded ones and CarlEgid is not idle (residency.idle_seconds): loading it would
    evict the chat's model, so it loads only once nobody is chatting.
The call itself runs as a SIDE CALL (residency/side_calls.py): a chat turn that starts on its model stops it at once
(Ollama drops the request) and the call is made again after the chat; it never runs to its end in front of a turn.

Concurrency is adaptive: the requests the model's server serves at once (parallel_slot.server_slots: Ollama's
OLLAMA_NUM_PARALLEL, llamacpp.parallel for CarlEgid's own server), one slot always left to the chat; one at a time on
a single-slot server. Remote models (remote_models) are used only when that setting is on AND the recipe says
allow_remote: true; by default a recipe is local only.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Protocol

from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

POLL_S = 1.0


class ModelRefused(ValueError):
    """The model cannot be used by a recipe (remote without allow_remote, or none configured)."""


@dataclass
class ModelReply:
    text: str
    prompt_tokens: int
    reply_tokens: int
    seconds: float


class ModelPort(Protocol):
    waiting: bool                     # True while a call waits for the chat (the run's status says so)

    def resolve(self, name: str, allow_remote: bool) -> str: ...

    def concurrency(self, model: str) -> int: ...

    async def chat(self, model: str, messages: list[dict], options: dict, schema: dict | None = None) -> ModelReply:
        ...


# --------------------------------------------------------------------------- #
# CarlEgid's local client
# --------------------------------------------------------------------------- #

def _estimate(text: str) -> int:
    from engine.llm.context.context_builder import estimate_text_tokens

    return estimate_text_tokens(text)


class LocalModels:
    def __init__(self, services: ModelAccess) -> None:
        self.services = services
        self.waiting = False
        self.yielded = 0                  # calls stopped by a chat turn and made again

    # ------------------------------------------------------------------ which model
    def resolve(self, name: str, allow_remote: bool) -> str:
        """The model to call: the recipe's, else the batch-jobs model, else the chat default (never "auto" here: a
        dataset names the model that made it)."""
        settings = self.services.settings
        chosen = (name or getattr(getattr(settings, "batch_jobs", None), "model", "") or
                  settings.ollama.default_model or "").strip()
        from engine.llm.catalogue.model_router import AUTO_MODEL

        if chosen == AUTO_MODEL:
            chosen = settings.router.fast_model
        if not chosen:
            raise ModelRefused("no model: name one in the recipe (model) or set ollama.default_model")
        remote = getattr(self.services, "remote_models", None)
        if remote is not None and remote.is_remote(chosen) and not allow_remote:
            raise ModelRefused(f"{chosen} is a remote model: a recipe is local only unless it says allow_remote: true")
        return chosen

    def concurrency(self, model: str) -> int:
        from engine.llm.residency.parallel_slot import server_slots

        try:
            slots = server_slots(self.services, model)
        except Exception:                                   # unknown: one at a time
            return 1
        return max(1, slots - 1)

    # ------------------------------------------------------------------ the chat first
    def _gpu_busy(self) -> bool:
        gpu = getattr(self.services, "gpu", None) or getattr(self.services.ollama, "gpu", None)
        holders = getattr(gpu, "background_holders", None)
        return bool(getattr(gpu, "generation_busy", False)) or (isinstance(holders, list) and bool(holders))

    async def _busy(self, model: str) -> bool:
        from engine.llm.residency import quiet

        residency = getattr(self.services, "residency", None)
        if quiet.active() or self._gpu_busy():
            return True
        if residency is None or not getattr(residency, "enabled", True):
            return False
        if residency.turn_active or await residency.cache_at_stake(model):
            return True
        return not residency.is_idle() and not await residency.fits_alongside(model)

    async def chat_first(self, model: str) -> None:
        while await self._busy(model):
            self.waiting = True
            await asyncio.sleep(POLL_S)
        self.waiting = False

    # ------------------------------------------------------------------ the call
    async def chat(self, model: str, messages: list[dict], options: dict, schema: dict | None = None) -> ModelReply:
        from engine.llm.residency.side_calls import SideCallYielded

        client = self.services.ollama
        residency = getattr(self.services, "residency", None)

        async def call() -> dict:
            return await client.chat(model, messages, think=False, options=options, format=schema)

        while True:
            await self.chat_first(model)
            started = time.perf_counter()
            try:
                reply = await (residency.side_calls.run(model, call) if residency is not None else call())
            except SideCallYielded:
                self.yielded += 1
                continue
            text = str((reply or {}).get("content") or "")
            prompt = sum(_estimate(str(m.get("content") or "")) for m in messages)
            return ModelReply(text, prompt, _estimate(text), time.perf_counter() - started)
