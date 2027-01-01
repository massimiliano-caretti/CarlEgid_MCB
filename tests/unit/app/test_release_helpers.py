"""
Settings > release (engine/app/release.py) and the shared Ollama: only CarlEgid's own models are unloaded (another
program's are never touched, engine/llm/engines/ollama_owners.py); the reranker's llama-server, the Granite-Docling
and the claim NLI workers and the PostgreSQL vector store helper are released unless in use, and a worker's module is
never imported just to list it.
"""

from __future__ import annotations

import asyncio
import inspect
import sys
import threading
import types


def _run(value):
    async def scenario():
        return await value if inspect.isawaitable(value) else value
    return asyncio.run(scenario())


def test_release_unloads_only_carlegids_own_ollama_models(services, monkeypatch):
    from engine.app.release import build_registry
    from engine.llm.engines import ollama_owners

    async def held(ollama, mine=(), now=None):
        return ollama_owners.Held(own=["qwen3.5:4b"], foreign=["other-app:7b"])

    unloaded = []

    async def unload_model(name):
        unloaded.append(name)

    async def unload_all():
        raise AssertionError("never every model of the shared Ollama")

    monkeypatch.setattr(ollama_owners, "held", held)
    monkeypatch.setattr(services.ollama, "unload_model", unload_model)
    monkeypatch.setattr(services.ollama, "unload_all", unload_all)
    item = build_registry(services)._items["Ollama models"]
    assert _run(item.loaded()) == ["qwen3.5:4b"]
    assert _run(item.release()) == ["qwen3.5:4b"] and unloaded == ["qwen3.5:4b"]


def test_the_reranker_server_is_listed_and_released(services):
    from engine.app.release import build_registry

    class Reranker:
        server_running = True

        async def release(self):
            self.server_running = False
            return 1

    services.knowledge._reranker = Reranker()
    item = build_registry(services)._items["Reranker server"]
    assert item.loaded() == 1 and _run(item.release()) == 1 and item.loaded() == 0
    services.knowledge._reranker = None
    assert item.loaded() == 0 and _run(item.release()) == 0


def test_granite_docling_workers_released_off_the_loop_and_never_imported_to_be_listed(services, monkeypatch):
    from engine.app.release import build_registry

    item = build_registry(services)._items["Granite-Docling worker"]
    monkeypatch.delitem(sys.modules, "engine.knowledge.granite_docling", raising=False)
    assert item.loaded() == 0 and _run(item.release()) == 0
    assert "engine.knowledge.granite_docling" not in sys.modules

    seen = {}

    class Worker:
        def __init__(self, busy):
            self.running, self.busy = True, busy

        def yield_gpu(self):
            seen["thread"] = threading.current_thread()
            if self.busy:
                return 0
            self.running = False
            return 1

    fake = types.SimpleNamespace(_WORKERS_LOCK=threading.Lock(), _WORKERS={"a": Worker(False), "b": Worker(True)})
    monkeypatch.setitem(sys.modules, "engine.knowledge.granite_docling", fake)
    assert item.loaded() == 2

    async def scenario():
        return threading.current_thread(), await item.release()

    loop_thread, freed = asyncio.run(scenario())
    assert freed == 1 and item.loaded() == 1 and seen["thread"] is not loop_thread


def test_the_claim_nli_worker_is_released_off_the_loop_and_never_imported_to_be_listed(services, monkeypatch):
    from engine.app.release import build_registry

    item = build_registry(services)._items["Claim NLI worker"]
    monkeypatch.delitem(sys.modules, "engine.knowledge.claim_nli", raising=False)
    assert item.loaded() == 0 and _run(item.release()) == 0
    assert "engine.knowledge.claim_nli" not in sys.modules

    class Worker:
        def __init__(self, busy):
            self.running, self.busy = True, busy

        def release(self):
            if self.busy:                              # an answer being read keeps it
                return 0
            self.running = False
            return 1

    workers = [Worker(False), Worker(True)]
    monkeypatch.setitem(sys.modules, "engine.knowledge.claim_nli", types.SimpleNamespace(workers=lambda: workers))
    assert item.loaded() == 2 and _run(item.release()) == 1 and item.loaded() == 1


def test_the_pgvector_helper_is_released_unless_busy_and_never_imported_to_be_listed(services, monkeypatch):
    from engine.app.release import build_registry

    module = "engine.knowledge.vector_stores.pgvector_store"
    item = build_registry(services)._items["PostgreSQL vector store helper"]
    monkeypatch.delitem(sys.modules, module, raising=False)
    assert item.loaded() == 0 and _run(item.release()) == 0
    assert module not in sys.modules

    class Helper:
        def __init__(self, busy):
            self.running, self.busy = True, busy

        def release(self):
            if self.busy:                              # a request being answered keeps it
                return 0
            self.running = False
            return 1

    stores = [types.SimpleNamespace(helper=Helper(False)), types.SimpleNamespace(helper=Helper(True))]
    monkeypatch.setitem(sys.modules, module, types.SimpleNamespace(stores=lambda: stores))
    assert item.loaded() == 2 and _run(item.release()) == 1 and item.loaded() == 1


def test_the_reranker_llama_server_release_keeps_a_server_in_use():
    from engine.knowledge.reranker_server import RerankerServer

    stopped = []

    class Process:
        alive = True

        async def stop(self):
            stopped.append(True)

    server = RerankerServer.__new__(RerankerServer)
    server._process, server._active, server._lock, server._gpu = Process(), 1, asyncio.Lock(), None
    server._cpu_config = None                                          # RT-7: not placed on the GPU
    assert asyncio.run(server.release()) == 0 and not stopped        # a search is using it
    server._active = 0
    assert asyncio.run(server.release()) == 1 and stopped and server._process is None
    assert asyncio.run(server.release()) == 0
