"""
CarlEgid's own llama-server gives its VRAM back to a model loading on Ollama (llamacpp.yield_to_ollama;
engine/llm/residency/backend_yield.py, memory_planner._yield_backend_vram, LlamaCppBackend.yield_vram). Found live: an
idle llama-server of qwen3-coder:30b kept 5.7 GB and qwen3.5:4b loaded with 10% of it on the GPU.

  1. the planner: a load that does not fit beside the idle server stops it first and is planned with the freed VRAM
     (whole on the GPU, the embedding model's room kept); a small model that fits leaves it running; a running
     request of the server is never interrupted; off = as before;
  2. the Ollama call path (before_load): the server is stopped before the request is sent, only when the model is not
     loaded and does not fit; a small side call that fits does not stop it; a busy server is not stopped; a message
     with a picture (Ollama's) takes the place of the same model's server, whose memory the planner counts as its own;
  3. the server's VRAM is measured at its start; the wiring installs the hook;
  4. slow mode names CarlEgid's own llama-server and stops it while the model is split.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest

from engine.core.settings import LlamaCppSettings
from engine.llm.backends.llamacpp import LlamaCppBackend
from engine.llm.backends.ollama_client import OllamaClient
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.residency import backend_yield, contention, slow_mode
from engine.llm.residency import memory_planner as mp
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.llm.residency.memory_planner import ContextPolicy, GpuMemory, MemoryPlanner

MB = 1024 * 1024
TOTAL_MB = 8192
SERVER_MB = 5700
CODER = "qwen3-coder:30b"

QWEN35_HYBRID = {"general.architecture": "qwen35", "qwen35.block_count": 32, "qwen35.attention.head_count": 16,
                 "qwen35.attention.head_count_kv": None, "qwen35.attention.key_length": 256,
                 "qwen35.attention.value_length": 256, "qwen35.embedding_length": 2560,
                 "qwen35.full_attention_interval": 4, "qwen35.ssm.state_size": 128, "qwen35.context_length": 262144}
QWEN35_TENSORS = [{"name": f"blk.{i}.attn_{kind}.weight", "shape": [2560, 1024]}
                  for i in range(3, 32, 4) for kind in ("k", "v")]
CHAT = ModelInfo(name="qwen3.5:4b", capabilities=["tools"], context_length=262144, size_bytes=3232 * MB,
                 parameter_size="4.7B", family="qwen35")
SMALL = ModelInfo(name="qwen3.5:0.8b", capabilities=["tools"], context_length=262144, size_bytes=500 * MB,
                  parameter_size="0.8B", family="qwen35")


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture(autouse=True)
def f16_cache(monkeypatch):
    monkeypatch.setattr(mp.policy, "ollama_kv_cache_type", lambda: "f16")
    monkeypatch.setattr(mp.policy, "ollama_num_parallel", lambda: 1)


class FakeServer:
    def __init__(self, model, vram_mb):
        self.model, self.vram_mb, self.stopped = model, vram_mb, False
        self.alive = True

    async def stop(self):
        self.stopped = True


def backend_holding(on=True, active=0):
    """A real LlamaCppBackend whose (fake) server of CODER holds SERVER_MB of VRAM."""
    ollama = SimpleNamespace(gpu=GpuCoordinator(), dispatch=None)
    backend = LlamaCppBackend(replace(LlamaCppSettings(), yield_to_ollama=on), ollama, "/nonexistent")
    backend._server = FakeServer(CODER, SERVER_MB)
    backend._active = active
    return backend


def backend_serving_chat(active=0):
    """The same server, but of the chat's own model, which the owner moved to llama-server."""
    backend = backend_holding(active=active)
    backend._server.model = CHAT.name
    backend._enabled.add(CHAT.name)
    return backend


def gpu_of(backend, total_mb=TOTAL_MB, other_mb=300):
    """nvidia-smi as seen with or without the server: its VRAM comes back when it stops."""
    async def probe():
        held = SERVER_MB if backend._server is not None else 0
        free = total_mb - other_mb - held
        return GpuMemory(total_mb, total_mb - free, free, True)
    return probe


class FakeClient:
    async def list_running(self):
        return []

    async def show_model(self, name):
        return {"model_info": QWEN35_HYBRID, "tensors": QWEN35_TENSORS}

    async def list_models(self):
        return [{"name": "bge-m3:latest", "size": 1100 * MB}]


def planner_for(backend, monkeypatch, total_mb=TOTAL_MB):
    monkeypatch.setattr(mp.planner, "query_gpu_memory", gpu_of(backend, total_mb))
    planner = MemoryPlanner(FakeClient(), 16384, policy=ContextPolicy(companions=("bge-m3",), embedding_device="auto"))
    planner.ram = lambda: {"total_mb": 64000, "available_mb": 50000}
    planner.yarn_backend = backend
    return planner


# --------------------------------------------------------------------------- #
# 1. The memory planner
# --------------------------------------------------------------------------- #

def test_the_planner_stops_the_idle_server_and_plans_with_the_freed_vram(monkeypatch):
    backend = backend_holding()
    server = backend._server
    options = run(planner_for(backend, monkeypatch).options_for(CHAT, 16384, min_ctx=8192))
    assert backend._server is None and server.stopped                   # stopped BEFORE the load
    # Planned from the freed VRAM: as on a GPU without the server (whole on the GPU, the embedding model's room kept)
    reference = planner_for(SimpleNamespace(_server=None), monkeypatch)
    expected = run(reference.options_for(CHAT, 16384, min_ctx=8192))
    assert options["num_ctx"] == expected["num_ctx"]


def test_without_yield_the_plan_squeezes_beside_the_server(monkeypatch):
    for backend in (backend_holding(on=False), backend_holding(active=1)):    # off, or a request of its own running
        planner = planner_for(backend, monkeypatch)
        run(planner.options_for(CHAT, 16384, min_ctx=8192))
        decision = planner.context_decisions()[CHAT.name]
        assert backend._server is not None and not backend._server.stopped
        assert decision["gpu_layers"] < decision["total_layers"] or decision["limit"] == "prompt"


def test_a_small_model_that_fits_beside_the_server_leaves_it_running(monkeypatch):
    backend = backend_holding()
    planner = planner_for(backend, monkeypatch, total_mb=12288)          # 6 GB free beside the server
    run(planner.options_for(SMALL, 4096))
    decision = planner.context_decisions()[SMALL.name]
    assert decision["gpu_layers"] == decision["total_layers"]
    assert backend._server is not None and not backend._server.stopped


def test_a_model_the_server_itself_serves_is_never_a_reason_to_stop_it():
    backend = backend_holding()
    assert backend.reclaimable_vram_mb(CODER) == 0
    assert backend.reclaimable_vram_mb(CHAT.name) == SERVER_MB
    backend._enabled.add(CHAT.name)                                      # opted in: it goes to llama-server anyway
    assert backend.reclaimable_vram_mb(CHAT.name) == 0


# --------------------------------------------------------------------------- #
# 2. The Ollama call path
# --------------------------------------------------------------------------- #

def services_with(backend, monkeypatch, loaded=(), total_mb=TOTAL_MB):
    client = OllamaClient("http://ollama.test")

    async def loaded_models(max_age=2.0):
        return [dict(m) for m in loaded]
    client.loaded_models = loaded_models
    models = {CHAT.name: CHAT, SMALL.name: SMALL}

    async def get(name):
        return models.get(name)
    services = SimpleNamespace(llamacpp=backend, ollama=client, models=SimpleNamespace(get=get),
                               memory_planner=planner_for(backend, monkeypatch, total_mb))
    client.before_load = lambda model, options: backend_yield.before_ollama_load(services, model, options)
    return services


def mock_ollama(monkeypatch, backend, seen):
    from engine.llm.backends import ollama_client as module

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, json.loads(request.content)["model"], backend._server is None))
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "ok"}, "done": True})

    real = httpx.AsyncClient
    monkeypatch.setattr(module.httpx, "AsyncClient", lambda *a, **k: real(*a, transport=httpx.MockTransport(handler), **k))


def test_an_ollama_call_that_needs_the_vram_stops_the_server_first(monkeypatch):
    backend = backend_holding()
    services = services_with(backend, monkeypatch)
    seen = []
    mock_ollama(monkeypatch, backend, seen)
    reply = run(services.ollama.chat(CHAT.name, [{"role": "user", "content": "hi"}], options={"num_ctx": 32768}))
    assert reply["content"] == "ok"
    assert seen == [("/api/chat", CHAT.name, True)]                      # the server was gone when the load started


def test_a_cpu_only_call_never_stops_the_server(monkeypatch):
    """num_gpu 0 (the CPU lane, the second opinion: engine/coding/strategies/second_opinion.py) loads nothing on the
    GPU: the server holding the chat's model keeps running even for a model that would not fit beside it."""
    backend = backend_holding()
    services = services_with(backend, monkeypatch)
    seen = []
    mock_ollama(monkeypatch, backend, seen)
    run(services.ollama.chat(CHAT.name, [{"role": "user", "content": "hi"}], options={"num_ctx": 8192, "num_gpu": 0}))
    assert seen == [("/api/chat", CHAT.name, False)] and not backend._server.stopped


def test_a_small_side_call_that_fits_does_not_stop_it(monkeypatch):
    backend = backend_holding()
    services = services_with(backend, monkeypatch, total_mb=12288)       # 6 GB free beside the server
    seen = []
    mock_ollama(monkeypatch, backend, seen)
    run(services.ollama.chat(SMALL.name, [{"role": "user", "content": "title?"}], options={"num_ctx": 2048}))
    assert seen == [("/api/chat", SMALL.name, False)] and not backend._server.stopped


def test_a_loaded_model_or_a_busy_server_is_left_alone(monkeypatch):
    backend = backend_holding()
    services = services_with(backend, monkeypatch, loaded=[{"name": CHAT.name, "size": 1, "size_vram": 1}])
    assert run(backend_yield.before_ollama_load(services, CHAT.name, {"num_ctx": 32768})) is None
    busy = backend_holding(active=1)                                     # one of its own requests is running
    services = services_with(busy, monkeypatch)
    assert run(backend_yield.before_ollama_load(services, CHAT.name, {"num_ctx": 32768})) is None
    assert not busy._server.stopped


def test_a_starting_server_is_not_stopped():
    backend = backend_holding()

    async def scenario():
        async with backend._lock:                                        # _ensure_server is starting it
            return backend.reclaimable_vram_mb(CHAT.name), await backend.yield_vram(CHAT.name)
    assert run(scenario()) == (0, None) and not backend._server.stopped


@pytest.mark.parametrize("held", [False, True])
def test_a_message_with_a_picture_takes_the_place_of_the_same_models_server(monkeypatch, held):
    """The server serves the chat's model; a picture goes to Ollama, which would load the same weights a second time in
    a full GPU (mostly on the CPU): the idle server stops first, also when the turn holds it."""
    picture = [{"role": "user", "content": "what is it?", "images": ["aGk="]}]
    backend = backend_serving_chat()
    if held:
        backend.turn_opened("turn")
        backend._turns_used.add("turn")
    assert backend.held is held
    services, seen = services_with(backend, monkeypatch), []
    services.ollama.dispatch = backend
    mock_ollama(monkeypatch, backend, seen)
    assert run(services.ollama.chat(CHAT.name, picture, options={"num_ctx": 32768}))["content"] == "ok"
    assert seen == [("/api/chat", CHAT.name, True)]


def test_the_same_models_server_is_never_stopped_while_it_answers(monkeypatch):
    backend = backend_serving_chat(active=1)
    services = services_with(backend, monkeypatch)
    assert run(backend_yield.before_ollama_load(services, CHAT.name, {"num_ctx": 32768})) is None
    assert not backend._server.stopped


def test_another_models_turn_still_holds_its_server(monkeypatch):
    backend = backend_holding()
    backend.turn_opened("turn")
    backend._turns_used.add("turn")
    services = services_with(backend, monkeypatch)
    assert run(backend_yield.before_ollama_load(services, CHAT.name, {"num_ctx": 32768})) is None
    assert not backend._server.stopped


def test_the_window_of_a_model_already_on_the_server_counts_the_memory_it_holds(monkeypatch):
    """The second message of a chat gets the window of the first, not the one of a GPU somebody else filled."""
    empty = planner_for(SimpleNamespace(_server=None), monkeypatch)
    first = run(empty.options_for(CHAT, 32768, min_ctx=6000))["num_ctx"]
    backend = backend_serving_chat()
    again = run(planner_for(backend, monkeypatch).options_for(CHAT, 32768, min_ctx=6000))["num_ctx"]
    assert again == first > 16384 and not backend._server.stopped


def test_a_figure_read_before_the_server_started_is_not_counted_with_it(monkeypatch):
    """The first message planned on the empty GPU a second ago, then the server took its memory: that free memory plus
    the server's would be more than the card has (live: a window of 65536 instead of 8192)."""
    backend = backend_serving_chat()
    server, backend._server = backend._server, None
    planner = planner_for(backend, monkeypatch)
    first = run(planner.options_for(CHAT, 32768, min_ctx=6000))["num_ctx"]
    backend._server = server
    assert run(planner.options_for(CHAT, 32768, min_ctx=6000))["num_ctx"] == first
    assert run(planner.gpu()).free_mb < SERVER_MB                       # asked again, not the figure of the empty card
    backend._server = None                                              # and once more when the server stopped
    assert run(planner.options_for(CHAT, 32768, min_ctx=6000))["num_ctx"] == first
    assert run(planner.gpu()).free_mb > SERVER_MB


def test_a_start_that_frees_ollamas_copy_does_not_wait_for_itself(monkeypatch):
    """After a picture the model is on Ollama; the next text starts the server, which asks Ollama to free that copy:
    OllamaClient.unload_model asks this backend first, whose lock the start itself holds (live: it never ended)."""
    backend = backend_serving_chat()
    backend._server = None
    services, seen = services_with(backend, monkeypatch), []
    services.ollama.dispatch, backend._ollama = backend, services.ollama
    mock_ollama(monkeypatch, backend, seen)

    async def start(model, context, need=0):
        await services.ollama.unload_model(model)
        return "http://started"
    monkeypatch.setattr(backend, "_start_server_now", start)

    async def scenario():
        return await asyncio.wait_for(backend._ensure_server(CHAT.name, 16384), timeout=10)
    assert run(scenario()) == "http://started"
    assert [path for path, *_ in seen] == ["/api/generate"] and backend._start_task is None


# --------------------------------------------------------------------------- #
# 3. Measurement and wiring
# --------------------------------------------------------------------------- #

def test_the_servers_vram_is_measured_from_the_free_memory(tmp_path):
    backend = LlamaCppBackend(LlamaCppSettings(), SimpleNamespace(gpu=GpuCoordinator(), dispatch=None), tmp_path)

    async def probe():
        return GpuMemory(TOTAL_MB, 6000, 2192, True)
    backend._gpu_probe = probe
    assert run(backend._measured_vram_mb(7892)) == SERVER_MB

    async def no_gpu():
        return GpuMemory()
    backend._gpu_probe = no_gpu
    assert run(backend._measured_vram_mb(7892)) == 0


def test_services_install_the_hook(services):
    assert services.ollama.before_load is not None
    assert run(services.ollama.before_load("any:model", {})) is None     # no server: nothing to do


# --------------------------------------------------------------------------- #
# 4. Slow mode
# --------------------------------------------------------------------------- #

def test_slow_mode_names_carlegids_llama_server_and_stops_it_while_split(monkeypatch):
    async def diagnose(ollama, model, seconds, **kwargs):
        return contention.Diagnosis(model=model, seconds=seconds, loaded=True, vram_percent=10)

    monkeypatch.setattr(contention, "diagnose", diagnose)
    backend = backend_holding()
    services = SimpleNamespace(settings=SimpleNamespace(performance=SimpleNamespace(embedding_device="gpu")),
                               ollama=None, memory_planner=None, llamacpp=backend)
    note, data = run(slow_mode.handle(services, slow_mode.SlowCall(CHAT.name, 10.0, 57.7, 0.4)))
    assert f"llama-server ({CODER}) held {SERVER_MB} MB" in note and "stopped" in note
    assert data["llama_server"] == {"model": CODER, "vram_mb": SERVER_MB, "stopped": True}
    assert backend._server is None
    # A busy server is named, not stopped
    busy = backend_holding(active=1)
    services.llamacpp = busy
    note, data = run(slow_mode.handle(services, slow_mode.SlowCall(CHAT.name, 10.0, 57.7, 0.4)))
    assert f"llama-server ({CODER}) holds {SERVER_MB} MB" in note and data["llama_server"]["stopped"] is False


def test_the_model_switch_stops_the_idle_server_never_a_busy_one_and_starts_only_a_model_it_serves(monkeypatch):
    """The chat bar's Model switch (engine/llm/residency/ollama_power.py)."""
    busy = backend_holding(active=1)
    assert run(busy.stop_for_switch()) is None and not busy._server.stopped        # a request runs: left alone
    idle = backend_holding()
    server = idle._server
    assert run(idle.stop_for_switch()) == CODER and server.stopped and idle._server is None
    assert run(idle.stop_for_switch()) is None                                    # nothing running: nothing to stop

    calls = []

    async def fake_acquire(model, options, need=0):
        calls.append(model)
        idle._active += 1
        return "http://127.0.0.1:1"

    monkeypatch.setattr(idle, "_acquire", fake_acquire)
    monkeypatch.setattr(idle, "handles", lambda model, messages=None: model == CODER)
    assert run(idle.load_for_switch("qwen3.5:4b")) is False and calls == []      # not served here: Ollama loads it
    assert run(idle.load_for_switch(CODER)) is True and calls == [CODER] and idle._active == 0   # released at once


def test_a_stalled_llama_server_model_is_unloaded_by_its_backend_not_asked_of_ollama(monkeypatch):
    """Inkling gave no first token, the retry "unloaded" it by asking Ollama (which does not have it), so
    llama-server kept its VRAM and the lighter Ollama model failed with cudaMalloc out of memory."""
    busy = backend_holding(active=1)
    assert run(busy.unload(CODER)) is False and not busy._server.stopped           # a request runs: left alone
    idle = backend_holding()
    assert run(idle.unload("qwen3.5:4b")) is False and idle._server is not None     # another model: not this server
    server = idle._server
    client = OllamaClient("http://ollama.test")
    client.dispatch = idle
    monkeypatch.setattr(idle, "handles", lambda model, messages=None: model == CODER)

    def no_ollama():
        raise AssertionError("Ollama asked to unload a model of llama-server")

    monkeypatch.setattr(client, "_client", no_ollama)
    run(client.unload_model(CODER))
    assert server.stopped and idle._server is None
