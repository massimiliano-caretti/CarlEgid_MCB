"""
What holds memory, and freeing it on request (engine/core/releasable.py, engine/app/release.py; I217 M4 b): the
registry reads and releases sync / async components, a failing one never stops the others; "release" frees only
what is idle — a kernel running code and Ollama's models during a chat turn stay; GET /api/system/loaded and
POST /api/system/release are the owner's only.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient

from engine.core.releasable import Releasable, ReleaseRegistry

LOCAL = ("127.0.0.1", 50000)


def test_the_registry_reads_and_releases_and_survives_a_broken_component():
    state = {"a": 2}

    async def release_a():
        state["a"] = 0
        return 2

    def broken():
        raise RuntimeError("probe failed")

    registry = ReleaseRegistry()
    registry.register(Releasable("A", "core", lambda: state["a"], release_a))
    registry.register(Releasable("B", "core", broken, broken))
    assert asyncio.run(registry.loaded()) == [{"name": "A", "feature": "core", "loaded": 2},
                                              {"name": "B", "feature": "core", "loaded": "unknown"}]
    released = asyncio.run(registry.release_idle())
    assert released[0] == {"name": "A", "freed": 2} and released[1]["freed"].startswith("error: ")
    assert state["a"] == 0


class Kernel:
    def __init__(self, busy: bool):
        self.last_used = time.time()
        self.lock = asyncio.Lock()
        self.busy = busy


def test_release_frees_only_what_is_idle(services, monkeypatch):
    from engine.app.release import build_registry

    kernels = services.kernels
    idle, busy = Kernel(False), Kernel(True)
    kernels._kernels.update({"c1": idle, "c2": busy})

    async def reset(conversation_id):
        kernels._kernels.pop(conversation_id, None)

    monkeypatch.setattr(kernels, "reset", reset)
    unloaded = []

    from engine.llm.engines import ollama_owners

    async def held(ollama, mine=(), now=None):          # Ollama is shared: only CarlEgid's own model is released
        return ollama_owners.Held(own=["qwen3.5:4b"], foreign=["other-app:7b"])

    async def unload_model(name):
        unloaded.append(name)

    monkeypatch.setattr(ollama_owners, "held", held)
    monkeypatch.setattr(services.ollama, "unload_model", unload_model)
    services.residency = SimpleNamespace(turn_active=True)

    async def scenario():
        await busy.lock.acquire()                       # this kernel is running code
        try:
            return await build_registry(services).release_idle()
        finally:
            busy.lock.release()

    freed = {row["name"]: row["freed"] for row in asyncio.run(scenario())}
    assert freed["Python kernels"] == 1 and list(kernels._kernels) == ["c2"]
    assert freed["Ollama models"] == [] and unloaded == []           # a chat turn runs: its model stays
    services.residency = SimpleNamespace(turn_active=False)
    freed = {row["name"]: row["freed"] for row in asyncio.run(build_registry(services).release_idle())}
    assert freed["Ollama models"] == ["qwen3.5:4b"] and unloaded == ["qwen3.5:4b"]


def test_the_routes_are_the_owners(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=LOCAL) as owner:
        app = owner.app
        services = app.state.services

        async def nothing():
            return []

        services.ollama.list_running = nothing
        services.ollama.unload_all = nothing
        names = [row["name"] for row in owner.get("/api/system/loaded").json()["components"]]
        released = owner.post("/api/system/release").json()["released"]
    assert names[0] == "Python kernels" and names[-1] == "Ollama models" and "Accurate speech model" in names
    assert [row["name"] for row in released] == names
    with TestClient(create_app(), client=("192.168.1.50", 50000)) as network_user:
        assert network_user.get("/api/system/loaded").status_code in (401, 403)
        assert network_user.post("/api/system/release").status_code in (401, 403)


def test_the_cloned_voice_workers_of_every_engine_are_released(monkeypatch):
    from engine.app import release
    from engine.assistant.speech import cloned_voice

    class Worker:
        def __init__(self):
            self._process = SimpleNamespace(returncode=None)

        async def shutdown(self):
            self._process = None

    monkeypatch.setattr(cloned_voice, "_shared", {"one": Worker(), "two": Worker()})   # one worker per voice engine
    releasable = release._cloned_voice()
    assert releasable.loaded() == 2
    assert asyncio.run(releasable.release()) == 2 and releasable.loaded() == 0
