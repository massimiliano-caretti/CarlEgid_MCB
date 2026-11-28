"""
The chat comes first on the GPU (engine/llm/residency/chat_priority.py, performance.chat_gpu_priority), found live: an idle
llama-server of qwen3-coder:30b left the chat model 14% in VRAM (0.8 tokens/s, sixteen minutes for one answer).

  - an idle llama-server of another model is stopped; one in use, recently used, or of the chat model itself is not;
  - a split chat model is unloaded (to reload whole) only when the GPU has room for its part in RAM; never without
    GPU information; a whole model is left alone;
  - off = nothing is touched.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from engine.llm.residency import chat_priority
from engine.llm.residency.gpu_memory import GpuMemory

GB = 1024 ** 3


class FakeServer:
    def __init__(self, model):
        self.model = model
        self.stopped = False

    async def stop(self):
        self.stopped = True


def _backend(model, idle_s, active=0):
    from engine.llm.backends.llamacpp import LlamaCppBackend

    backend = LlamaCppBackend.__new__(LlamaCppBackend)
    backend._server = FakeServer(model)
    backend._active = active
    backend._last_used = time.time() - idle_s
    backend._lock = asyncio.Lock()
    backend._ollama = SimpleNamespace(gpu=SimpleNamespace(remove_release_hook=lambda hook: None))
    backend._dispatch = set()
    backend._aliases = {}                                # no llamacpp.local_models
    return backend


class FakeOllama:
    def __init__(self, size, in_vram):
        self.models = [{"name": "chat:4b", "size": size, "size_vram": in_vram}]
        self.unloaded = []

    async def loaded_models(self, max_age=0):
        return self.models

    async def unload_model(self, name):
        self.unloaded.append(name)


def _services(llamacpp=None, ollama=None, on=True):
    return SimpleNamespace(settings=SimpleNamespace(performance=SimpleNamespace(chat_gpu_priority=on)),
                           llamacpp=llamacpp, ollama=ollama)


def _gpu(free_gb, available=True):
    async def probe():
        return GpuMemory(total_mb=8192, used_mb=0, free_mb=int(free_gb * 1024), available=available)
    return probe


def test_an_idle_server_of_another_model_is_stopped():
    for backend, expected in ((_backend("coder:30b", idle_s=600), ["stopped coder:30b"]),
                              (_backend("coder:30b", idle_s=5), []),                 # just used: a run's step
                              (_backend("coder:30b", idle_s=600, active=1), []),     # a request running
                              (_backend("chat:4b", idle_s=600), [])):                # the chat's own server
        backend.handles = lambda model: False
        done = asyncio.run(chat_priority.make_room(_services(backend, FakeOllama(4 * GB, 4 * GB)), "chat:4b",
                                                   gpu_probe=_gpu(4)))
        assert done == expected
        assert (backend._server is None) == bool(expected)


def test_a_split_chat_model_reloads_whole_only_when_the_gpu_has_room():
    ollama = FakeOllama(4 * GB, int(0.14 * 4 * GB))                              # 14% in VRAM, as found live
    assert asyncio.run(chat_priority.make_room(_services(None, ollama), "chat:4b", gpu_probe=_gpu(1))) == []
    assert asyncio.run(chat_priority.make_room(_services(None, ollama), "chat:4b",
                                               gpu_probe=_gpu(6, available=False))) == []   # cannot measure
    assert asyncio.run(chat_priority.make_room(_services(None, ollama), "chat:4b", gpu_probe=_gpu(6))) == \
        ["reloaded chat:4b"]
    assert ollama.unloaded == ["chat:4b"]
    whole = FakeOllama(4 * GB, 4 * GB)
    assert asyncio.run(chat_priority.make_room(_services(None, whole), "chat:4b", gpu_probe=_gpu(6))) == []


def test_off_touches_nothing():
    backend = _backend("coder:30b", idle_s=600)
    backend.handles = lambda model: False
    ollama = FakeOllama(4 * GB, GB)
    assert asyncio.run(chat_priority.make_room(_services(backend, ollama, on=False), "chat:4b",
                                               gpu_probe=_gpu(6))) == []
    assert backend._server is not None and ollama.unloaded == []
