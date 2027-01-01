"""
The engine's releasable components (engine/core/releasable.py; I217 M4 b), registered at start-up for the features
the profile runs. "Release" frees only what is idle now; each component's own idle timer is unchanged.

  Python kernels / terminals / Julia sessions (coding)   closed when not running code (the chat restarts them)
  remote SSH connections (coding)                        closed (a remote chat's next command opens its host again)
  browser sessions (browser)                             closed (a chat reopens its browser on its next request)
  accurate speech model / cloned-voice worker (voice)    freed unless a transcription / a synthesis is running
  ComfyUI memory (media)                                 its models freed from the GPU (only a ComfyUI CarlEgid started)
  reranker server / Granite-Docling worker (knowledge)   stopped unless a search / a page is using it (started again
                                                         at the next one); never imported here when never used
  background sub-agents (core)                           listed while they run; always in use, never freed here
  Ollama models (core)                                   CarlEgid's own (engine/llm/engines/ollama_owners.py) unloaded
                                                         while no chat turn runs; another program's are never touched
"""

from __future__ import annotations

import asyncio
import logging
import sys
from typing import Any

from engine.core.features import active
from engine.core.releasable import Releasable, ReleaseRegistry
from engine.core.service_views import ChatActivity, IdleComponents, MediaBackends, MemoryKnowledge, ModelAccess

logger = logging.getLogger(__name__)


def _counted(count, release):
    """A release that reports how many went (the count before minus after)."""
    async def run():
        before = count()
        await release()
        return before - count()
    return run


def build_registry(services: IdleComponents) -> ReleaseRegistry:
    registry = ReleaseRegistry()
    running = active(services.settings)
    if "coding" in running:
        kernels, shells = services.kernels, services.shells
        registry.register(Releasable("Python kernels", "coding", lambda: len(kernels._kernels),
                                     _counted(lambda: len(kernels._kernels), lambda: kernels.close_idle(0))))
        registry.register(Releasable("Terminals", "coding", lambda: len(shells._sessions),
                                     _counted(lambda: len(shells._sessions), lambda: shells.close_idle(0))))
        from engine.domains.computing.julia.session import manager as julia

        registry.register(Releasable("Julia sessions", "coding", lambda: len(julia()._sessions),
                                     _counted(lambda: len(julia()._sessions), lambda: julia().close_idle(0))))
        from engine.coding.remote.transport import pool as ssh_pool

        registry.register(Releasable("Remote SSH connections", "coding", lambda: ssh_pool().count(),
                                     _counted(lambda: ssh_pool().count(), lambda: ssh_pool().close_idle(0))))
        if getattr(getattr(services.settings, "sandbox", None), "session_container", False):
            from engine.sandbox.session import lifecycle as session_containers

            registry.register(Releasable("Session containers", "coding", session_containers.count,
                                         _counted(session_containers.count, session_containers.release_idle)))
    if "browser" in running:
        browsers = services.browsers
        registry.register(Releasable("Browser sessions", "browser", lambda: len(browsers.active()),
                                     _counted(lambda: len(browsers.active()), lambda: browsers.close_idle(0))))
    if "voice" in running:
        registry.register(_accurate_speech(services.stt))
        stt, tts = services.stt, getattr(services, "tts", None)
        registry.register(Releasable("Fast speech model", "voice", lambda: int(stt._model is not None), stt.release_fast))
        if hasattr(stt, "release_parakeet"):          # in a thread: stopping it waits for its program to end
            registry.register(Releasable("Parakeet speech worker", "voice", stt.parakeet_running,
                                         lambda: asyncio.to_thread(stt.release_parakeet)))
        if tts is not None:
            registry.register(Releasable("Speech voices", "voice", lambda: sorted(tts._voices), tts.release_voices))
        registry.register(_cloned_voice())
    if "media" in running and services.comfy is not None:
        registry.register(_comfyui(services))
    if "knowledge" in running:
        registry.register(_reranker_server(services))
        registry.register(_granite_docling())
        registry.register(_claim_nli())
        registry.register(_pgvector_helper())
    registry.register(_background_agents(services))
    registry.register(_ollama_models(services))
    return registry


# --------------------------------------------------------------------------- #
# Components without a session table
# --------------------------------------------------------------------------- #

def _accurate_speech(stt: Any) -> Releasable:
    def loaded() -> int:
        return int(getattr(stt, "_accurate", None) is not None)

    def release() -> int:
        before = loaded()
        stt.release_accurate()                        # kept while a transcription uses it
        return before - loaded()
    return Releasable("Accurate speech model", "voice", loaded, release)


def _cloned_voice() -> Releasable:
    from engine.assistant.speech import cloned_voice

    def workers() -> list:
        shared = cloned_voice._shared                          # one worker per voice engine (engine -> synthesizer)
        return list(shared.values()) if isinstance(shared, dict) else [shared] if shared is not None else []

    def loaded() -> int:
        return sum(int(getattr(worker, "_process", None) is not None and worker._process.returncode is None)
                   for worker in workers())

    async def release() -> int:
        before = loaded()
        for worker in workers():
            await worker.shutdown()                            # kept while a synthesis runs
        return before - loaded()
    return Releasable("Cloned-voice worker", "voice", loaded, release)


def _comfyui(services: MediaBackends) -> Releasable:
    def loaded() -> int:
        return int(bool(services.comfy_server.started_here()))

    async def release() -> int:
        if not loaded():
            return 0                                  # a ComfyUI CarlEgid did not start is the owner's own
        await services.comfy.free_memory()
        return 1
    return Releasable("ComfyUI memory", "media", loaded, release)


def _reranker_server(services: MemoryKnowledge) -> Releasable:
    def reranker():
        return getattr(getattr(services, "knowledge", None), "_reranker", None)    # never made here

    def loaded() -> int:
        return int(bool(getattr(reranker(), "server_running", False)))

    async def release() -> int:
        stop = getattr(reranker(), "release", None)
        return await stop() if stop is not None else 0
    return Releasable("Reranker server", "knowledge", loaded, release)


def _granite_docling() -> Releasable:
    def workers() -> list:
        module = sys.modules.get("engine.knowledge.granite_docling")    # not imported: no worker was ever made
        if module is None:
            return []
        with module._WORKERS_LOCK:
            return list(module._WORKERS.values())

    def loaded() -> int:
        return sum(int(worker.running) for worker in workers())

    def release() -> int:                             # a page being read keeps its worker (yield_gpu)
        return sum(worker.yield_gpu() for worker in workers())
    return Releasable("Granite-Docling worker", "knowledge", loaded, lambda: asyncio.to_thread(release))


def _claim_nli() -> Releasable:
    def workers() -> list:
        module = sys.modules.get("engine.knowledge.claim_nli")    # not imported: no worker was ever made
        return module.workers() if module is not None else []

    def loaded() -> int:
        return sum(int(worker.running) for worker in workers())

    def release() -> int:                             # an answer being read keeps its worker
        return sum(worker.release() for worker in workers())
    return Releasable("Claim NLI worker", "knowledge", loaded, lambda: asyncio.to_thread(release))


def _pgvector_helper() -> Releasable:
    def helpers() -> list:
        module = sys.modules.get("engine.knowledge.vector_stores.pgvector_store")   # not imported: never used
        return [store.helper for store in module.stores()] if module is not None else []

    def loaded() -> int:
        return sum(int(helper.running) for helper in helpers())

    def release() -> int:                             # a request being answered keeps its helper
        return sum(helper.release() for helper in helpers())
    return Releasable("PostgreSQL vector store helper", "knowledge", loaded, lambda: asyncio.to_thread(release))


def _background_agents(services: ChatActivity) -> Releasable:
    """delegate_task(background=true) runs hold their loop and transcript while they work or queue: always in use,
    nothing idle to free (they end by themselves, or are stopped through the chat's background tasks)."""
    def loaded() -> int:
        agents = getattr(services, "background_agents", None)
        return agents.running() if agents is not None else 0

    def release() -> int:
        return 0
    return Releasable("Background sub-agents", "core", loaded, release)


def _ollama_models(services: ModelAccess) -> Releasable:
    async def own() -> list[str]:
        from engine.llm.engines.ollama_owners import held

        try:
            return (await held(services.ollama)).own  # Ollama is shared: another program's models are not ours
        except Exception as exc:                      # Ollama stopped or not answering: nothing of ours is loaded
            logger.debug("Release: Ollama's loaded models not read: %s", exc)
            return []

    async def release() -> list[str]:
        residency = getattr(services, "residency", None)
        if residency is not None and residency.turn_active:
            return []                                 # a chat turn is running: its model stays
        names = await own()
        for name in names:
            await services.ollama.unload_model(name)
        if names:
            logger.info("CarlEgid's Ollama models unloaded (Settings > release): %s", ", ".join(names))
        return names
    return Releasable("Ollama models", "core", own, release)
