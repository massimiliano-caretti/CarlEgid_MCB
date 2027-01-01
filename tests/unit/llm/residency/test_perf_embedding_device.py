"""
Embeddings on the CPU while the VRAM is tight (performance.embedding_device, ollama_client._embed_options) and the
memory planner giving the embedding model's reserved VRAM to the chat model when it needs it.

  1. auto: a split chat model, or an embedding model that would not fit beside it -> num_gpu 0; room -> as before;
     an embedding model already on the CPU stays there while a chat model is loaded; gpu = unchanged request; cpu;
  2. the real embed request carries the option (mock transport) and never asks to unload anything;
  3. the planner: auto drops the companion reservation only when it costs layers or the prompt's context;
     gpu keeps it (as before); cpu never reserves;
  4. the services wire the setting and residency's fit check.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from engine.llm.residency import memory_planner as mp
from engine.llm.residency.memory_planner import ContextPolicy, GpuMemory, MemoryPlanner
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.backends.ollama_client import OllamaClient
from engine.llm.residency.residency import WHOLE_MARGIN_MB, ResidencyPolicy

MB = 1024 * 1024
EMBED = "bge-m3"
CHAT_WHOLE = {"name": "qwen3.5:4b", "size": 4000 * MB, "size_vram": 4000 * MB}
CHAT_SPLIT = {"name": "qwen3-coder:30b", "size": 20000 * MB, "size_vram": 6000 * MB}


def run(coroutine):
    return asyncio.run(coroutine)


def client_with(loaded, device="auto", fits=None):
    client = OllamaClient("http://ollama.test")
    client.embedding_device = device

    async def loaded_models(max_age=2.0):
        return [dict(m) for m in loaded]
    client.loaded_models = loaded_models
    if fits is not None:
        async def embed_fits(name):
            return fits
        client.embed_fits = embed_fits
    return client


# --------------------------------------------------------------------------- #
# 1. Decision
# --------------------------------------------------------------------------- #

def test_auto_uses_the_cpu_only_while_the_vram_is_tight():
    cpu = {"num_gpu": 0}
    assert run(client_with([CHAT_SPLIT])._embed_options(EMBED)) == cpu                  # the chat model is split
    assert run(client_with([CHAT_WHOLE], fits=False)._embed_options(EMBED)) == cpu       # would evict / split it
    assert run(client_with([CHAT_WHOLE], fits=True)._embed_options(EMBED)) == {}         # room beside it
    assert run(client_with([])._embed_options(EMBED)) == {}                              # nothing loaded
    on_gpu = {"name": "bge-m3:latest", "size": 1200 * MB, "size_vram": 1200 * MB}
    on_cpu = {"name": "bge-m3:latest", "size": 1200 * MB, "size_vram": 0}
    assert run(client_with([CHAT_WHOLE, on_gpu])._embed_options(EMBED)) == {}            # already beside it
    assert run(client_with([CHAT_WHOLE, on_cpu])._embed_options(EMBED)) == cpu          # stays on the CPU
    assert run(client_with([on_cpu])._embed_options(EMBED)) == {}                        # alone: the GPU again
    assert run(client_with([CHAT_SPLIT, on_gpu])._embed_options(EMBED)) == cpu           # moved off a split GPU


def test_auto_uses_the_cpu_while_carlegids_llama_server_holds_the_gpu():
    """Ollama does not list CarlEgid's llama-server: its holds_gpu() decides (found live: bge-m3 on the GPU beside a
    27B split by llama-server took the VRAM of the 27B's first prompt)."""
    class Server:
        holding = True

        def holds_gpu(self):
            return self.holding

    on_gpu = {"name": "bge-m3:latest", "size": 1200 * MB, "size_vram": 1200 * MB}
    client = client_with([on_gpu])
    client.dispatch = Server()
    assert run(client._embed_options(EMBED)) == {"num_gpu": 0}                         # moved off its GPU
    client.dispatch.holding = False
    assert run(client._embed_options(EMBED)) == {}                                     # as before
    client.dispatch = None
    client.backends = [Server()]
    assert run(client._embed_options(EMBED)) == {"num_gpu": 0}
    assert run(client_with([CHAT_SPLIT], device="gpu")._embed_options(EMBED)) == {}    # gpu: unchanged


class Turn:
    """residency as the client asks it: the chat model of the turn running now, and whether two models fit together."""

    def __init__(self, coming, together, running=True):
        self.coming, self.together, self.running = coming, together, running

    def latest_chat_model(self):
        return self.coming

    def chat_turn_running(self, name):
        return self.running and name == self.coming

    async def can_coexist(self, names, margin_mb=0):
        assert set(names) == {self.coming, EMBED} and margin_mb == WHOLE_MARGIN_MB
        return self.together


def test_a_chat_model_on_its_way_keeps_the_embedding_model_off_the_gpu():
    """Measured 2026-12-28: bge-m3 took the GPU for 13 s, the turn's 9B threw it out 8 s later, at every cold turn."""
    def options(turn, loaded=(), **kwargs):
        client = client_with(list(loaded), **kwargs)
        client.residency = turn
        return run(client._embed_options(EMBED))

    cpu = {"num_gpu": 0}
    on_cpu = {"name": "bge-m3:latest", "size": 1200 * MB, "size_vram": 0}
    on_gpu = {**on_cpu, "size_vram": 1200 * MB}
    assert options(Turn("big:9b", False)) == cpu                               # nothing loaded, no room for both
    assert options(Turn("big:9b", False), [CHAT_WHOLE], fits=True) == cpu      # beside the model about to leave
    assert options(Turn("big:9b", False), [on_cpu]) == cpu                     # stays where it is
    assert options(Turn("big:9b", False), [on_gpu]) == {}                      # already there: used as it is
    assert options(Turn("big:9b", True)) == {} and options(Turn("big:9b", None)) == {}     # room, or not known
    assert options(Turn("big:9b", False, running=False)) == {}                 # no turn: as before
    assert options(Turn(CHAT_WHOLE["name"], False), [CHAT_WHOLE], fits=True) == {}         # its model is loaded


@pytest.mark.parametrize("free_mb, whole", [(1740, False), (1840, False), (2150, False), (2900, True), (3300, True)])
def test_a_nearly_full_gpu_is_not_asked_for_the_embedding_model(free_mb, whole):
    """The free VRAM of real loads of bge-m3 (2026-12-28..31): with 1.7-2.1 GiB llama.cpp's --fit took 10-25 s to leave
    no layer of it on the GPU, with 2.9 GiB or more all of them were there."""
    policy = ResidencyPolicy(client_with([CHAT_WHOLE]), None, gpu_probe=lambda: gpu(free_mb))
    policy._observed_size[EMBED] = 1229 * MB                               # 1.2 GiB, as /api/ps lists it
    assert run(policy.fits_whole_alongside(EMBED)) is whole
    assert run(policy.fits_alongside(EMBED)) is True                       # Ollama would evict nothing in any case


async def gpu(free_mb):
    return GpuMemory(8192, 8192 - free_mb, free_mb, True)


def test_room_for_two_counts_the_margin():
    policy = ResidencyPolicy(client_with([]), None, gpu_probe=lambda: gpu(7600))
    policy._observed_size.update({EMBED: 1229 * MB, "big:9b": 5530 * MB, "small:4b": 3900 * MB})
    assert run(policy.can_coexist(["big:9b", EMBED])) is True
    assert run(policy.can_coexist(["big:9b", EMBED], WHOLE_MARGIN_MB)) is False
    assert run(policy.can_coexist(["small:4b", EMBED], WHOLE_MARGIN_MB)) is True


def test_requests_during_the_load_keep_its_place(monkeypatch):
    """Until the model is there /api/ps does not list it and its VRAM is taken: decided again, it was loaded twice."""
    from engine.llm.backends import embed_guard, ollama_client as module

    sent, loaded = [], [dict(CHAT_WHOLE)]

    async def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content).get("options"))
        fits["now"] = False                                                # the load has taken the room
        await asyncio.sleep(0.02)
        loaded.append({"name": "bge-m3:latest", "size": 1200 * MB, "size_vram": 1200 * MB})
        return httpx.Response(200, json={"embeddings": [[1.0]]})

    real, fits = httpx.AsyncClient, {"now": True}
    monkeypatch.setattr(module.httpx, "AsyncClient", lambda *a, **k: real(*a, transport=httpx.MockTransport(handler), **k))
    client = client_with(loaded)

    async def now(max_age=2.0):
        return [dict(m) for m in loaded]

    async def embed_fits(name):
        return fits["now"]
    client.loaded_models, client.embed_fits, client.embedding_threads = now, embed_fits, 8

    async def together():
        ahead = asyncio.create_task(embed_guard.load_ahead(client, EMBED))
        await asyncio.sleep(0.01)
        await asyncio.gather(client.embed(EMBED, ["a"]), client.embed(EMBED, ["b"]))
        await ahead
        await client.embed(EMBED, ["c"])                                   # answered: decided again, it is on the GPU
    run(together())
    assert sent == [{"num_thread": 8}] * 4 and not client.embed_guard._placing


def test_a_decision_that_fails_does_not_hold_the_next(monkeypatch):
    client, asked = client_with([]), []

    async def options(model):
        asked.append(model)
        await asyncio.sleep(0.01)
        if len(asked) == 1:
            raise RuntimeError("busy")
        return {"num_gpu": 0}
    client._embed_options = options

    async def place():
        async with client.embed_guard.placed(client, EMBED) as chosen:
            return chosen

    async def both():
        return await asyncio.gather(place(), place(), return_exceptions=True)
    first, second = run(both())
    assert isinstance(first, RuntimeError) and second == {"num_gpu": 0} and not client.embed_guard._placing


def test_loaded_ahead_with_an_empty_input_once(monkeypatch):
    from engine.llm.backends import embed_guard, ollama_client as module

    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"embeddings": []})

    real = httpx.AsyncClient
    monkeypatch.setattr(module.httpx, "AsyncClient", lambda *a, **k: real(*a, transport=httpx.MockTransport(handler), **k))
    assert run(embed_guard.load_ahead(client_with([CHAT_SPLIT]), EMBED)) is True
    assert sent == [{"model": EMBED, "input": "", "keep_alive": sent[0]["keep_alive"], "options": {"num_gpu": 0}}]
    there = client_with([CHAT_SPLIT, {"name": "bge-m3:latest", "size": 1, "size_vram": 0}])
    assert run(embed_guard.load_ahead(there, EMBED)) is False and len(sent) == 1
    assert run(embed_guard.load_ahead(client_with([]), "")) is False and len(sent) == 1


def test_gpu_keeps_the_request_unchanged_and_cpu_always_uses_the_cpu():
    assert run(client_with([CHAT_SPLIT], device="gpu")._embed_options(EMBED)) == {}
    assert run(client_with([], device="cpu")._embed_options(EMBED)) == {"num_gpu": 0}

    async def failing(max_age=2.0):
        raise RuntimeError("busy")
    client = client_with([], device="auto")
    client.loaded_models = failing
    assert run(client._embed_options(EMBED)) == {}                                       # unknown: as before


# --------------------------------------------------------------------------- #
# 2. The request
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("device, expected", [("auto", {"num_gpu": 0}), ("gpu", None)])
def test_embed_request_carries_the_option(monkeypatch, device, expected):
    from engine.llm.backends import ollama_client as module

    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append((request.url.path, json.loads(request.content or b"{}")))
        return httpx.Response(200, json={"embeddings": [[0.1, 0.2]]})

    real = httpx.AsyncClient
    monkeypatch.setattr(module.httpx, "AsyncClient", lambda *a, **k: real(*a, transport=httpx.MockTransport(handler), **k))
    client = client_with([CHAT_SPLIT], device=device)
    assert run(client.embed(EMBED, ["hello"])) == [[0.1, 0.2]]
    assert [path for path, _ in sent] == ["/api/embed"]                    # nothing unloaded, no chat request
    assert sent[0][1].get("options") == expected
    assert "options" not in sent[0][1] if expected is None else True


# --------------------------------------------------------------------------- #
# 3. Planner reservation
# --------------------------------------------------------------------------- #

QWEN35_HYBRID = {"general.architecture": "qwen35", "qwen35.block_count": 32, "qwen35.attention.head_count": 16,
                 "qwen35.attention.head_count_kv": None, "qwen35.attention.key_length": 256,
                 "qwen35.attention.value_length": 256, "qwen35.embedding_length": 2560,
                 "qwen35.full_attention_interval": 4, "qwen35.ssm.state_size": 128, "qwen35.context_length": 262144}
QWEN35_TENSORS = [{"name": f"blk.{i}.attn_{kind}.weight", "shape": [2560, 1024]}
                  for i in range(3, 32, 4) for kind in ("k", "v")]
QWEN35 = ModelInfo(name="qwen3.5:4b", capabilities=["tools"], context_length=262144, size_bytes=3232 * MB,
                   parameter_size="4.7B", family="qwen35")


@pytest.fixture(autouse=True)
def f16_cache(monkeypatch):
    monkeypatch.setattr(mp.policy, "ollama_kv_cache_type", lambda: "f16")
    monkeypatch.setattr(mp.policy, "ollama_num_parallel", lambda: 1)


class FakeClient:
    async def list_running(self):
        return []

    async def show_model(self, name):
        return {"model_info": QWEN35_HYBRID, "tensors": QWEN35_TENSORS}

    async def list_models(self):
        return [{"name": "bge-m3:latest", "size": 1100 * MB}]


def planned(device, free_mb, min_ctx=0, whole_on_gpu=True):
    planner = MemoryPlanner(FakeClient(), 16384, policy=ContextPolicy(companions=("bge-m3",), embedding_device=device,
                                                                      whole_on_gpu=whole_on_gpu))
    planner._gpu_cache = (1e18, GpuMemory(8192, 8192 - free_mb, free_mb, True))
    planner.ram = lambda: {"total_mb": 64000, "available_mb": 50000}
    options = run(planner.options_for(QWEN35, 16384, min_ctx=min_ctx))
    return options["num_ctx"], planner.context_decisions()[QWEN35.name]


def test_auto_keeps_the_reservation_when_it_costs_nothing_and_drops_it_when_it_does():
    # Plenty of VRAM: the reservation costs no layer and no needed context -> identical to "gpu" (as before)
    assert planned("auto", 7144)[0] == planned("gpu", 7144)[0]
    # A prompt that needs 20k tokens: with the reservation the VRAM allows less than that (the KV cache spills to the
    # CPU); auto gives the room to the chat model: a larger context, wholly on the GPU
    gpu_ctx, gpu_plan = planned("gpu", 7000, min_ctx=20480, whole_on_gpu=False)
    auto_ctx, auto_plan = planned("auto", 7000, min_ctx=20480, whole_on_gpu=False)
    # (the need's headroom stops at what the memory allows: performance.prompt_within_memory, MemoryAllowanceMixin)
    assert gpu_plan["limit"] == "prompt" and gpu_plan["memory_ctx"] <= gpu_ctx
    assert auto_plan["limit"] == "vram" and auto_ctx > gpu_ctx and auto_plan["memory_ctx"] >= 20480
    # ollama.context_whole_on_gpu (the default): the reservation keeps the need itself whole on the GPU (no headroom
    # that would spill); auto still gives the chat model the larger context, wholly on the GPU
    gpu_ctx, gpu_plan = planned("gpu", 7000, min_ctx=20480)
    auto_ctx, auto_plan = planned("auto", 7000, min_ctx=20480)
    assert gpu_ctx == gpu_plan["memory_ctx"] == 20480
    assert auto_plan["limit"] == "vram" and auto_ctx > gpu_ctx
    # Less free VRAM: the reservation would push layers to the CPU (22 of 33 on the GPU); auto keeps them all
    _, gpu_plan = planned("gpu", 5000)
    _, auto_plan = planned("auto", 5000)
    assert gpu_plan["gpu_layers"] < gpu_plan["total_layers"] == auto_plan["gpu_layers"]
    # cpu: never reserved
    assert planned("cpu", 7144)[0] >= planned("gpu", 7144)[0]


def test_policy_from_settings():
    from types import SimpleNamespace

    policy = ContextPolicy.from_settings(SimpleNamespace(performance=SimpleNamespace(embedding_device="CPU")))
    assert policy.embedding_device == "cpu"
    assert ContextPolicy.from_settings(SimpleNamespace()).embedding_device == "auto"
    assert ContextPolicy().embedding_device == "gpu"                      # a bare policy: as before


# --------------------------------------------------------------------------- #
# 4. Services
# --------------------------------------------------------------------------- #

def test_services_wire_the_setting(services):
    assert services.ollama.embedding_device == "auto"
    assert services.ollama.embed_fits == services.residency.fits_whole_alongside
