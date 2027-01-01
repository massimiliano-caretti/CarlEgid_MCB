"""
The llama-server gives its VRAM back (part of LlamaCppBackend): to a chat turn of another model
(engine/llm/residency/chat_priority.py) and to a load on Ollama that needs it (llamacpp.yield_to_ollama:
engine/llm/residency/backend_yield.py, the memory planner, slow mode). Measured: an idle llama-server of
qwen3-coder:30b kept 5.7 GB for its idle time and qwen3.5:4b loaded with 10% of it on the GPU; Ollama evicts its own
idle models to load another one, never CarlEgid's server. The server's VRAM is measured at its start (free before -
free once ready). A request of its own, or a start in progress, is never interrupted (BackendBusy semantics).
"""

from __future__ import annotations

import time

from engine.llm.backends.llamacpp.common import MB, logger


class VramYieldMixin:
    """
    Needs _server, _active, _lock, _last_used, _settings, _gpu(), handles(), _stop_server() and `held` (a running turn
    uses the server: turn_context.py) of the backend.
    """

    async def yield_to_chat(self, model: str, idle_s: float) -> str | None:
        """
        A chat turn on `model` starts (engine/llm/residency/chat_priority.py): a server of ANOTHER model, idle for `idle_s`
        seconds, with no request running and no turn holding it, is stopped so its VRAM goes to the chat. The stopped
        model or None.
        """
        server = self._server
        if server is None or server.model == self.served_name(model) or self._active or self.held \
                or time.time() - self._last_used < idle_s:
            return None
        async with self._lock:
            if self._server is not server or self._active:
                return None
            await self._stop_server(keep=True)        # RT-7: its slot may be kept (slot_keep.py)
        return server.model

    async def _measured_vram_mb(self, free_before_mb: int) -> int:
        """GPU memory the server took: the free VRAM before its start minus the free VRAM once ready (0 = unknown)."""
        try:
            gpu = await self._gpu()
        except Exception as exc:
            logger.debug("VRAM of llama-server not measured: %s", exc)
            return 0
        return max(0, int(free_before_mb) - int(gpu.free_mb)) if gpu.available else 0

    # ------------------------------------------------------------------ #
    # VRAM given back to Ollama (llamacpp.yield_to_ollama)
    # ------------------------------------------------------------------ #

    def gpu_holder(self) -> tuple[str, int] | None:
        """(model, MB of VRAM) of the running server, None when no server holds the GPU."""
        server = self._server
        if server is None or not getattr(server, "vram_mb", 0) or getattr(server, "asleep", False):   # RT-8
            return None
        return server.model, int(server.vram_mb)

    def served_model(self) -> dict | None:
        """
        The running server as Ollama reports a loaded model (an /api/ps entry: name, size and size_vram = the VRAM it
        took, context_length): the residency policy counts it as resident (engine/llm/residency/backend_resident.py).
        """
        server = self._server
        if server is None or not getattr(server, "alive", True):
            return None
        held = 0 if getattr(server, "asleep", False) else int(getattr(server, "vram_mb", 0) or 0) * MB   # RT-8
        return {"name": server.model, "model": server.model, "size": held, "size_vram": held,
                "context_length": int(getattr(server, "context", 0) or 0) or None, "expires_at": ""}

    def reclaimable_vram_mb(self, model: str, *, to_ollama: bool = False) -> int:
        """
        VRAM a load of `model` on Ollama could take from this server: what the server holds when it serves ANOTHER
        model, no request of its own is running or starting (BackendBusy semantics) and no turn holds it; 0 otherwise
        or when off. to_ollama: the call is on its way to Ollama whatever this backend serves (a message with a
        picture, a start refused a moment ago), so the server's own model counts too, held or not: two copies of the
        same weights never fit, and the one the call needs is Ollama's.
        """
        settings = getattr(self, "_settings", None)
        server = self._server
        if not bool(getattr(settings, "yield_to_ollama", True)) or server is None or self._active \
                or self._lock.locked() or getattr(server, "asleep", False):     # RT-8: asleep, it holds no VRAM
            return 0
        own = server.model == model
        if (own or self.handles(model)) and not to_ollama:
            return 0                                  # (a model it serves itself restarts it anyway)
        if self.held and not own:
            return 0
        return int(getattr(server, "vram_mb", 0) or 0)

    async def yield_vram(self, model: str, reason: str = "", *, to_ollama: bool = False) -> str | None:
        """
        A call to `model` on Ollama needs the VRAM this server holds (memory planner, OllamaClient.before_load, slow
        mode): the server is stopped first, the way Ollama evicts an idle model to load another one; its idle timeout
        never keeps it alive at the expense of the active model. A request of its own is never interrupted. The
        stopped model, or None when nothing was stopped.
        """
        if not self.reclaimable_vram_mb(model, to_ollama=to_ollama):
            return None
        async with self._lock:
            server = self._server
            if server is None or (server.model == model and not to_ollama) or self._active:
                return None
            held = int(getattr(server, "vram_mb", 0) or 0)
            await self._stop_server(keep=True)        # RT-7: its slot may be kept (slot_keep.py)
        logger.info("llama-server of %s stopped to give its %d MB of VRAM to %s on Ollama%s", server.model, held,
                    model, f" ({reason})" if reason else "")
        return server.model
