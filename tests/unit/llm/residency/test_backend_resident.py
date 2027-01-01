"""
The model CarlEgid's llama-server serves counts as resident (engine/llm/residency/backend_resident.py,
LlamaCppBackend.served_model). Found live: during a coder turn on llama-server the residency policy saw no loaded model,
so 4B side calls ran at once and could take the idle server's VRAM between two steps.

  - the served model is in `loaded()` with its VRAM and context: is_resident, resident_options (the server's context),
    resident_model;
  - an auxiliary model that does not fit in the free VRAM beside it is deferred (run_aux waits for the turn to end,
    then runs on the resident model as for an Ollama model); one that fits runs at once;
  - no server, no backend, a failing backend: as before; the real services wire the backend into the policy.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace

from engine.core.settings import LlamaCppSettings
from engine.llm.backends.llamacpp import LlamaCppBackend
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.llm.residency.gpu_memory import GpuMemory
from engine.llm.residency.residency import DEFER, ResidencyPolicy

MB = 1024 * 1024
CODER = "qwen3-coder:30b"
CHAT = "qwen3.5:4b"
SERVER_MB = 5700


def run(coroutine):
    return asyncio.run(coroutine)


class FakeServer:
    def __init__(self, model, vram_mb=SERVER_MB, context=24576):
        self.model, self.vram_mb, self.context, self.alive = model, vram_mb, context, True


class FakeClient:
    """Ollama with nothing loaded."""

    async def list_running(self):
        return []

    async def chat(self, *args, **kwargs):
        return {"message": {"content": "ok"}}


class FakeRegistry:
    async def get(self, name):
        return SimpleNamespace(size_bytes=3232 * MB) if name == CHAT else None


def gpu(free_mb):
    async def probe():
        return GpuMemory(8192, 8192 - free_mb, free_mb, True)
    return probe


def backend_serving(tmp_path, model=CODER) -> LlamaCppBackend:
    backend = LlamaCppBackend(LlamaCppSettings(), SimpleNamespace(gpu=GpuCoordinator(), dispatch=None), tmp_path)
    backend._server = FakeServer(model) if model else None
    return backend


def policy_with(backend, free_mb, **kwargs) -> ResidencyPolicy:
    policy = ResidencyPolicy(FakeClient(), FakeRegistry(), gpu_probe=gpu(free_mb), idle_seconds=0.05, **kwargs)
    policy.backend = backend
    return policy


def test_the_served_model_is_loaded_for_the_policy(tmp_path):
    policy = policy_with(backend_serving(tmp_path), free_mb=2000)
    loaded = run(policy.loaded())
    assert [(m.name, m.size_vram // MB, m.context_length, m.is_split) for m in loaded] == [(CODER, SERVER_MB, 24576, False)]
    assert run(policy.is_resident(CODER)) and not run(policy.is_resident(CHAT))
    assert run(policy.resident_options(CODER)) == {"num_ctx": 24576}
    assert run(policy.resident_model()).name == CODER


def test_an_auxiliary_model_that_does_not_fit_beside_the_server_is_deferred(tmp_path):
    tight = policy_with(backend_serving(tmp_path), free_mb=2000)        # the 4B needs ~4.1 GB with its overhead
    assert not run(tight.fits_alongside(CHAT))
    assert not run(tight.choose(CHAT, DEFER)).runnable
    roomy = policy_with(backend_serving(tmp_path), free_mb=6000)
    assert run(roomy.fits_alongside(CHAT))
    assert run(roomy.choose(CHAT, DEFER)).model == CHAT                 # fits: at once, as with Ollama


def test_run_aux_waits_for_the_turn_then_uses_the_resident_model(tmp_path):
    backend = backend_serving(tmp_path)
    policy = policy_with(backend, free_mb=2000)
    ran = []

    async def job(choice):
        ran.append((choice.model, choice.options, choice.reason))
        return "done"

    async def scenario():
        policy.turn_started()
        task = asyncio.create_task(policy.run_aux(CHAT, job, max_wait_s=5))
        await asyncio.sleep(0.2)
        assert ran == [] and backend._server is not None               # deferred: the coder's server untouched
        policy.turn_finished()
        return await task

    assert run(scenario()) == "done"
    assert ran == [(CODER, {"num_ctx": 24576}, "resident")]            # after the turn, on the resident model


def test_without_a_server_or_a_backend_nothing_changes(tmp_path):
    for backend in (backend_serving(tmp_path, model=None), None, SimpleNamespace()):
        policy = policy_with(backend, free_mb=2000)
        assert run(policy.loaded()) == []
        assert run(policy.fits_alongside(CHAT))

    def broken():
        raise RuntimeError("no")
    policy = policy_with(SimpleNamespace(served_model=broken), free_mb=2000)
    assert run(policy.loaded()) == []


def test_a_dead_server_is_not_resident(tmp_path):
    backend = backend_serving(tmp_path)
    backend._server.alive = False
    assert backend.served_model() is None
    backend._server.alive = True
    backend._server.vram_mb = 0                                        # unknown VRAM: still the model and its context
    assert backend.served_model()["size_vram"] == 0 and backend.served_model()["context_length"] == 24576


def test_services_wire_the_backend_into_the_policy(services):
    assert services.residency.backend is services.llamacpp and services.llamacpp is not None
    assert run(services.residency.loaded()) == []                      # no server started: as before


def test_the_llama_server_does_not_count_toward_ollamas_model_limit(tmp_path, monkeypatch):
    """Review 2026-10-29: OLLAMA_MAX_LOADED_MODELS limits Ollama's models; CarlEgid's own llama-server is not one."""
    monkeypatch.setenv("OLLAMA_MAX_LOADED_MODELS", "1")
    policy = policy_with(backend_serving(tmp_path), free_mb=6000)
    assert run(policy.fits_alongside(CHAT))                       # it fits in the free VRAM: the server is not a slot
