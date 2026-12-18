"""
RT-7, engines.small_model_coexistence (engine/llm/residency/coexistence.py, OFF by default): the embedding model and
the reranker on the GPU beside CarlEgid's llama-server only when every number is measured and fits.

  1. the embedding model (embed_guard.embed_options): off = the CPU while the server holds the GPU (as before); on =
     the GPU when its size seen loaded + the server's reserve fit the measured free VRAM, the CPU when the size was
     never seen, the server is starting or has not answered yet, the free VRAM is unknown or too small; a model loaded
     already stays where it is;
  2. the reranker: its need from the GGUF (size + the KV cache of its slots from the header + compute buffers), an
     unknown architecture refuses; placed on the GPU for one run, configured again at its stop;
  3. giving way: before a llama-server start the placed servers stop and CarlEgid's own embedding models leave the
     GPU; before a model loads on Ollama the placed reranker stops; nothing placed: nothing asked.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from engine.llm.backends.embed_guard import embed_options
from engine.llm.residency import backend_yield, coexistence
from engine.llm.speeds import inference_metrics

MB = 1 << 20
EMBED = "bge-m3"


@pytest.fixture(autouse=True)
def fresh():
    coexistence.reset()
    inference_metrics.reset()
    yield
    coexistence.reset()
    inference_metrics.reset()


def run(coroutine):
    return asyncio.run(coroutine)


def answered(engine: str = "llama-server") -> None:
    call = inference_metrics.metrics().begin("moe")
    call.final = {"prompt_eval_count": 100, "eval_count": 10}
    call.end(engine)


class Backend:
    """CarlEgid's llama-server as coexistence reads it."""

    def __init__(self, free_mb=3000, total_mb=8192, reserve_mb=1000, starting=False, own_on_gpu=()):
        self._server = SimpleNamespace(alive=True, started_at=time.time() - 60, model="moe")
        self._starting, self.free_mb, self.total_mb, self.reserve = starting, free_mb, total_mb, reserve_mb
        self.own, self.unloaded = list(own_on_gpu), []

    def holds_gpu(self):
        return True

    async def _gpu(self):
        return SimpleNamespace(available=self.free_mb is not None, free_mb=self.free_mb or 0, total_mb=self.total_mb)

    def _reserve_mb(self, total_mb):
        return self.reserve

    async def _own_ollama_on_gpu(self):
        return [{"name": name, "size_vram": 1} for name in self.own]

    async def _unload_ollama_models(self, names):
        self.unloaded += list(names)


class Ollama:
    def __init__(self, backend, loaded=()):
        self.embedding_device, self.backends, self.dispatch, self.embed_fits = "auto", (), backend, None
        self.loaded = list(loaded)
        self.small_model_beside = None

    async def loaded_models(self):
        return [dict(entry) for entry in self.loaded]


def wired(backend, loaded=()) -> Ollama:
    from functools import partial

    ollama = Ollama(backend, loaded)
    ollama.small_model_beside = partial(coexistence.embedding_beside, backend, ollama)
    return ollama


# --------------------------------------------------------------------------- #
# 1. The embedding model
# --------------------------------------------------------------------------- #

def test_off_the_embedding_model_stays_on_the_cpu_beside_the_server():
    assert run(embed_options(Ollama(Backend()), EMBED)) == {"num_gpu": 0}


def test_on_it_loads_on_the_gpu_only_when_its_measured_size_fits():
    backend = Backend(free_mb=3000, reserve_mb=1000)
    answered()
    ollama = wired(backend, loaded=[{"name": EMBED, "size": 1200 * MB, "size_vram": 0}])
    assert run(embed_options(ollama, EMBED)) == {"num_gpu": 0}          # loaded on the CPU: stays there, size seen
    ollama.loaded = []
    assert run(embed_options(ollama, EMBED)) == {}                       # 3000 - 1200 >= 1000: Ollama places it
    backend.free_mb = 2000
    assert run(embed_options(ollama, EMBED)) == {"num_gpu": 0}           # 2000 - 1200 < 1000: the CPU
    ollama.loaded = [{"name": EMBED, "size": 1200 * MB, "size_vram": 1200 * MB}]
    assert run(embed_options(ollama, EMBED)) == {}                       # on the GPU already: stays


@pytest.mark.parametrize("why", ["never_seen", "starting", "not_answered", "no_gpu_numbers", "server_gone"])
def test_any_missing_number_keeps_it_on_the_cpu(why):
    backend = Backend(starting=why == "starting", free_mb=None if why == "no_gpu_numbers" else 6000)
    if why != "not_answered":
        answered()
    if why == "server_gone":
        backend._server.alive = False
    ollama = wired(backend)
    if why != "never_seen":
        coexistence._SEEN_MB[EMBED] = 1200.0
    assert run(embed_options(ollama, EMBED)) == {"num_gpu": 0}


def test_an_answer_before_the_servers_start_does_not_count():
    backend = Backend()
    answered()
    backend._server.started_at = time.time() + 5                         # the server started after that answer
    assert not coexistence.served_once(backend._server)


# --------------------------------------------------------------------------- #
# 2. The reranker
# --------------------------------------------------------------------------- #

def reranker_gguf(tmp_path, monkeypatch, known=True):
    path = tmp_path / "reranker.gguf"
    path.write_bytes(b"\0" * (300 * MB // 1024))                         # 300 KB on disk, the header stubbed
    info = {"general.architecture": "qwen3", "qwen3.block_count": 28, "qwen3.attention.head_count": 16,
            "qwen3.attention.head_count_kv": 8, "qwen3.embedding_length": 1024} if known else {}
    monkeypatch.setattr("engine.llm.backends.llamacpp.gguf_header.read_header", lambda p: {"model_info": info})
    return str(path)


def test_the_reranker_need_is_its_file_its_cache_and_its_buffers(tmp_path, monkeypatch):
    gguf = reranker_gguf(tmp_path, monkeypatch)
    need = coexistence.reranker_need_mb(gguf, 8192)
    # KV: 28 layers x 8 heads x (64 + 64) x 2 bytes x 8192 tokens = 448 MB; buffers 256 + 64 MB; file 0.3 MB
    assert need == pytest.approx(0.29 + 448 + 320, abs=1)
    assert coexistence.reranker_need_mb(reranker_gguf(tmp_path, monkeypatch, known=False), 8192) is None


def test_the_reranker_is_placed_once_and_gives_way(tmp_path, monkeypatch):
    gguf = reranker_gguf(tmp_path, monkeypatch)
    backend, stops = Backend(free_mb=3000, reserve_mb=1000), []
    answered()

    async def stop():
        stops.append("stopped")
    assert run(coexistence.reranker_beside(backend, gguf, 8192, stop)) is True
    assert coexistence.placed()
    backend.free_mb = 1500
    assert run(coexistence.reranker_beside(backend, gguf, 8192, stop)) is False      # 1500 - 768 < 1000
    ollama = Ollama(backend, loaded=[{"name": "qwen3.5:9b"}])
    run(coexistence.before_ollama_load(ollama, "qwen3.5:9b"))           # loaded already: nothing to free
    assert stops == [] and coexistence.placed()
    services = SimpleNamespace(ollama=ollama, llamacpp=None)
    assert run(backend_yield.before_ollama_load(services, "qwen3.5:4b", {})) is None   # a load: the reranker stops
    assert stops == ["stopped"] and not coexistence.placed()


def test_a_server_start_moves_the_small_models_off_the_gpu():
    backend, stops = Backend(own_on_gpu=["bge-m3:latest", "qwen3.5:4b"]), []

    async def stop():
        stops.append("stopped")
    coexistence._GIVE_WAY.append(stop)
    run(coexistence.give_way(backend))
    assert stops == ["stopped"] and backend.unloaded == ["bge-m3:latest"]   # the chat model is not touched
    coexistence.forget(stop)
    assert not coexistence.placed()


def test_the_reranker_server_starts_on_the_gpu_for_one_run_then_as_configured(tmp_path):
    from dataclasses import replace

    from engine.knowledge.reranker_server import LlamaRerankConfig, RerankerServer

    asked = []

    async def placer(gguf, tokens, stop):
        asked.append(tokens)
        coexistence._GIVE_WAY.append(stop)
        return True
    server = RerankerServer("r.gguf", replace(LlamaRerankConfig(binary=lambda: None), placer=placer))
    assert server.device == "cpu"
    run(server._place())
    assert asked == [4096] and server.device == "gpu" and server.env() is None
    run(server.stop())
    assert server.device == "cpu" and server.config.gpu_layers == 0 and not coexistence.placed()
    plain = RerankerServer("r.gguf", LlamaRerankConfig(binary=lambda: None))
    run(plain._place())                                                     # off: no placer, as configured
    assert plain.device == "cpu"
