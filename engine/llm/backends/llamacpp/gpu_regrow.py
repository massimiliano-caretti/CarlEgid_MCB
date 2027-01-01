"""
A llama-server left split between GPU and CPU goes back whole on the GPU once there is room (part of LlamaCppBackend).

Measured 2026-12-28 (the coding trial of qwen3.5-9b-mtp): at the engine's start the embedding model was on the GPU for
two seconds, just while llama.cpp's --fit measured the free memory. 31 of 34 layers went to the GPU; the embedding model
left, 1.9 GB stayed free, and the server kept its 3 layers on the CPU for whole tasks, writing at about 58 tokens/s
where the whole model had written at about 120 in the same trial. --fit chooses once, at the start; the rule that
reloads a split chat model (engine/llm/residency/chat_priority.py) knew only Ollama's models.

  regrow            the server of `model` restarts when some of its layers are on the CPU and the free VRAM now holds
                    them (ROOM_MARGIN) beside what the plan keeps free (its --fit target: the reserve, the adapters, the
                    learned out-of-memory margin). Its prompt cache crosses the restart (slot_state.py), never the one
                    of a temporary chat: that slot is not written to disk, the prompt is read again
  regrow_early      the same from the watchdog, only for a server started less than EARLY_S ago that has served
                    nothing: the start-up race is repaired before the first message, with no cache to carry

Never touched: a server with a request running or held by a turn, starting or asleep; a plan the owner fixed
(n_gpu_layers), a mixture of experts (its split is planned: moe_placement.py), a build without --fit, the retry after
an out-of-memory failure (it has fewer layers on purpose), a server whose log does not tell its layers, a GPU that
cannot be measured. A restart that brings no more layers, or fails, is not tried again for RETRY_S.
"""

from __future__ import annotations

import math
import time

from engine.llm.backends.llamacpp.common import BackendUnavailable, logger

ROOM_MARGIN = 1.1                # the layers' estimated VRAM, plus this margin
EARLY_S = 90.0                   # regrow_early: only this long after a server's start
RETRY_S = 600.0                  # after a restart that did not help


class GpuRegrowMixin:
    """Needs _server, _active, _lock, held, served_name(), _gpu(), _stop_server(), _start_server() and
    _restart_with_slot() of the backend."""

    def _init_gpu_regrow(self) -> None:
        self._regrow_after: dict[str, float] = {}         # model -> no new attempt before this time
        # performance.chat_gpu_priority, set by attach_llamacpp_backend (None: the watchdog never restarts a server)
        self.regrow_on = None

    @staticmethod
    def _regrow_needs(server) -> tuple[int, int] | None:
        """(layers on the CPU, free VRAM in MB their return needs) of a server planned by --fit; None = whole, or not
        a server this rule may touch (module docstring)."""
        run = getattr(server, "gpu_fit", None)
        layers, total = getattr(server, "gpu_layers", None), getattr(server, "model_layers", None)
        if run is None or not run.auto or not run.plan.fit or layers is None or not total or layers >= total:
            return None
        missing = total - layers
        return missing, run.plan.fit_target_mb + math.ceil(missing * run.cost_mb * ROOM_MARGIN)

    def _regrow_free(self, server) -> bool:
        """The server is still the one looked at, alive, and nobody is using it."""
        return self._server is server and getattr(server, "alive", True) and not self._active and not self.held \
            and not getattr(server, "asleep", False)

    async def regrow(self, model: str) -> str | None:
        """What was done ("31 -> 34 of 34 layers"), None when nothing was needed or possible. Never raises but for a
        cancellation: a help, not a reason to fail the turn (the next request starts the server again)."""
        if self._server is None and not getattr(self, "_starting", False):
            return None                                   # not running: its next start is planned with today's room
        if self._server is not None and (self._regrow_needs(self._server) is None or not self._regrow_free(self._server)):
            return None                                   # the usual case: whole, or in use; nothing is waited for
        async with self._lock:                            # a start in progress ends first (the turn would wait for it)
            server = self._server
            if server is None or server.model != self.served_name(model) or not self._regrow_free(server) \
                    or time.time() < self._regrow_after.get(server.model, 0.0):
                return None
            needs = self._regrow_needs(server)
            gpu = await self._gpu() if needs is not None else None
            if gpu is None or not gpu.available or gpu.free_mb < needs[1]:
                return None
            return await self._regrow_now(server, gpu.free_mb)

    async def _regrow_now(self, server, free_mb: int) -> str | None:
        """The restart itself, under the lock."""
        model, before, total = server.model, server.gpu_layers, server.model_layers
        logger.info("%s has %d of %d layers on the GPU and %d MB are free now: it restarts whole", model, before, total,
                    free_mb)
        self._regrow_after[model] = time.time() + RETRY_S      # until it is seen to help
        self._starting = True                             # holds_gpu(): the embedding model does not come back between
        try:                                              # the stop and the start
            if getattr(server, "served_temporary", False) or not getattr(server, "fit_confirmed", False):
                await self._stop_server()                 # a temporary chat's cache, or none: nothing is saved
                await self._start_server(model, server.context)
            else:
                await self._restart_with_slot(model, server.context, 0)
        except BackendUnavailable as exc:
            logger.warning("%s did not restart whole on the GPU (%s): the next request starts it again", model, exc)
            return None
        finally:
            self._starting = False
        after = getattr(self._server, "gpu_layers", None)
        if after is None or after <= before:
            logger.warning("%s still has %s of %d layers on the GPU after a restart: not tried again for %d minutes",
                           model, "?" if after is None else after, total, RETRY_S // 60)
            return None
        self._regrow_after.pop(model, None)
        return f"{before} -> {after} of {total} layers"

    async def regrow_early(self, server) -> None:
        """The watchdog's look at a server that has just started and served nothing yet."""
        if getattr(self, "regrow_on", None) is None or not self.regrow_on() or getattr(server, "fit_confirmed", False) \
                or time.time() - float(getattr(server, "started_at", 0) or 0) > EARLY_S:
            return
        try:
            await self.regrow(server.model)
        except Exception as exc:                          # the watchdog goes on
            logger.warning("%s not checked for a whole restart: %s", server.model, exc)

    @staticmethod
    def _note_temporary(server) -> None:
        """A request of a temporary chat goes to the server: from now on its cache never crosses a restart on disk."""
        from engine.core.temporary_scope import keeps_nothing

        if server is not None and keeps_nothing():
            server.served_temporary = True
