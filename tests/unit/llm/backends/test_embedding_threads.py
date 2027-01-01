"""
The processor threads of the embedding model (performance.embedding_threads): every request names the same number, also
the ones Ollama is left to place, because it puts the model on the processor by itself when the VRAM is short.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from engine.core.settings import PerformanceSettings
from engine.llm.backends import embed_guard, ollama_client as module
from engine.llm.backends.ollama_client import OllamaClient

MODEL = "bge-m3"


@pytest.mark.parametrize("logical, threads", [(1, 1), (2, 1), (8, 4), (12, 6), (20, 8), (64, 8)])
def test_auto_is_half_the_logical_ones_and_eight_at_most(logical, threads):
    assert embed_guard.threads_for(0, logical) == threads


def test_a_number_is_kept_and_minus_one_leaves_it_to_ollama():
    assert embed_guard.threads_for(3, 20) == 3 and embed_guard.threads_for(-1, 20) == 0


def client(threads: int, loaded: list[dict]) -> OllamaClient:
    made = OllamaClient("http://ollama.test")
    made.embedding_device, made.embedding_threads = "auto", threads

    async def loaded_models(max_age=2.0):
        return loaded
    made.loaded_models = loaded_models
    return made


@pytest.fixture
def sent(monkeypatch):
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"embeddings": [[1.0, 0.0]]})

    real = httpx.AsyncClient
    monkeypatch.setattr(module.httpx, "AsyncClient", lambda *a, **k: real(*a, transport=httpx.MockTransport(handler), **k))
    return bodies


SPLIT = [{"name": "chat:30b", "size": 20_000, "size_vram": 6_000}]


def test_every_request_names_the_same_threads(sent):
    asyncio.run(client(6, SPLIT).embed(MODEL, ["one"]))                       # on the processor by CarlEgid's choice
    asyncio.run(client(6, []).embed(MODEL, ["two"]))                          # placed by Ollama
    asyncio.run(embed_guard.load_ahead(client(6, []), MODEL))                 # loaded before the first request
    assert [body.get("options") for body in sent] == [{"num_gpu": 0, "num_thread": 6}, {"num_thread": 6},
                                                      {"num_thread": 6}]


def test_left_to_ollama_the_request_is_the_one_of_before(sent):
    asyncio.run(client(0, []).embed(MODEL, ["one"]))
    asyncio.run(client(0, SPLIT).embed(MODEL, ["two"]))
    assert "options" not in sent[0] and sent[1]["options"] == {"num_gpu": 0}


def test_the_services_resolve_the_setting(services):
    assert PerformanceSettings().embedding_threads == 0
    assert services.ollama.embedding_threads == embed_guard.threads_for(services.settings.performance.embedding_threads)
