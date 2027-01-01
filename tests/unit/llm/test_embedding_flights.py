"""I219-13 counted first: identical embedding requests in flight (engine/llm/residency/embedding_cache.py)."""

from __future__ import annotations

from engine.llm.backends.embed_guard import EmbedGuard

import asyncio

from engine.llm.residency.embedding_cache import MAX_CACHED_BATCH, EmbeddingCache


def test_a_text_already_on_its_way_is_counted_as_a_duplicate_and_indexing_is_not_counted():
    cache = EmbeddingCache()
    first = cache.begin("m", ["hello", "world"])
    second = cache.begin("m", ["hello"])
    assert (cache.flights, cache.duplicates) == (3, 1)
    cache.end(second)
    cache.end(first)
    assert cache.in_flight == {}
    cache.begin("m", ["hello"])
    assert cache.duplicates == 1                                    # after its end the text is no longer in flight
    assert cache.begin("m", [str(n) for n in range(MAX_CACHED_BATCH + 1)]) == []    # indexing work: not a query
    assert cache.stats()["duplicates_in_flight"] == 1


def test_the_client_counts_concurrent_identical_requests_and_always_releases_them():
    from engine.llm.backends import ollama_client

    client = ollama_client.OllamaClient.__new__(ollama_client.OllamaClient)
    client.embed_guard = EmbedGuard()
    client.embedding_cache = EmbeddingCache()
    client.warm = ollama_client.WarmTracker()                       # its requests make the model CarlEgid's own

    class Gpu:
        def shared(self):
            return self

        async def __aenter__(self):
            await asyncio.sleep(0.01)

        async def __aexit__(self, *exc):
            return False

    class Response:
        status_code = 200

        def json(self):
            return {"embeddings": [[1.0]]}

    class Http:
        async def post(self, *args, **kwargs):
            await asyncio.sleep(0.01)
            return Response()

    async def no_options(model):
        return {}

    client.gpu, client._keep_alive, client._base_url = Gpu(), "5m", "http://x"
    client._client, client._embed_options, client._note_model_used = (lambda: Http()), no_options, (lambda model: None)

    async def both():
        return await asyncio.gather(client.embed("plain-model", ["same"]), client.embed("plain-model", ["same"]))

    asyncio.run(both())
    assert client.embedding_cache.duplicates == 1 and client.embedding_cache.in_flight == {}
    assert client.warm.owner("plain-model") is not None
