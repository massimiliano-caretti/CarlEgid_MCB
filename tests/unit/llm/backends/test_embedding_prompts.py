"""
EmbeddingGemma's task prompts and memory.embedding_server (engine/llm/backends/embedding_prompts.py).

  - any other model (bge-m3): every query site and the client send exactly the texts they sent before (the same
    strings; the client gets the same list object back), Ollama /api/embed is called with the same payload, the
    knowledge index keeps its empty query prefix, the residency answer does not change;
  - an EmbeddingGemma model: documents get "title: none | text: ", the search sites "task: search result | query: "
    (code search "task: code retrieval | query: "), a prompted query is not prefixed again by the client, and the
    turn's pre-embedded request matches what the tool selector and the memory search embed (one cache entry each);
  - memory.embedding_server set: that model's embeddings go to <url>/v1/embeddings (in the order of the texts) and
    never to Ollama; residency treats it as never evicting anything; "" (the default) wires nothing.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx

from engine.llm.backends import embedding_prompts as prompts
from engine.llm.backends import ollama_client as module
from engine.llm.backends.ollama_client import OllamaClient

GEMMA = "embeddinggemma-2-bf16"


def run(coro):
    return asyncio.run(coro)


def test_other_models_get_their_texts_unchanged():
    texts = ["dove abito?", "task: x"]
    assert prompts.as_documents("bge-m3", texts) is texts
    assert prompts.query_text("bge-m3", "dove abito?") == "dove abito?"
    assert prompts.query_text("nomic-embed-text", "", prompts.CODE) == ""
    assert not prompts.prompted("bge-m3") and prompts.prompted("EmbeddingGemma-2") and prompts.prompted("embeddinggemma:300m")


def test_gemma_prompts():
    assert prompts.as_documents(GEMMA, ["a fact"]) == ["title: none | text: a fact"]
    query = prompts.query_text(GEMMA, "where do I live?")
    assert query == "task: search result | query: where do I live?"
    assert prompts.as_documents(GEMMA, [query]) == [query]                     # not prefixed twice
    assert prompts.query_text(GEMMA, "x", prompts.CODE) == "task: code retrieval | query: x"


def mock(monkeypatch, seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append((request.url.path, body))
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        if request.url.path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[1.0, 0.0] for _ in body["input"]]})
        rows = [{"index": i, "embedding": [float(i), 1.0]} for i in range(len(body["input"]))]
        return httpx.Response(200, json={"data": list(reversed(rows))})       # any order: sorted by index

    real = httpx.AsyncClient
    monkeypatch.setattr(module.httpx, "AsyncClient", lambda *a, **k: real(*a, transport=httpx.MockTransport(handler), **k))


def test_bge_m3_payload_is_unchanged(monkeypatch):
    seen = []
    mock(monkeypatch, seen)
    client = OllamaClient("http://ollama.test")
    assert run(client.embed("bge-m3", ["one", "two"])) == [[1.0, 0.0], [1.0, 0.0]]
    embeds = [body for path, body in seen if path == "/api/embed"]
    assert embeds == [{"model": "bge-m3", "input": ["one", "two"], "keep_alive": "10m"}]


def test_the_embedding_server_serves_its_model_only(monkeypatch):
    seen = []
    mock(monkeypatch, seen)
    client = OllamaClient("http://ollama.test")
    client.embedding_servers = {GEMMA: "http://127.0.0.1:18431/"}
    vectors = run(client.embed(GEMMA, ["a", prompts.query_text(GEMMA, "b")]))
    assert vectors == [[0.0, 1.0], [1.0, 1.0]]
    server = [body for path, body in seen if path == "/v1/embeddings"]
    assert server == [{"input": ["title: none | text: a", "task: search result | query: b"]}]
    assert not [path for path, _ in seen if path == "/api/embed"]
    run(client.embed("bge-m3", ["c"]))                                         # another model: still Ollama
    assert [body["input"] for path, body in seen if path == "/api/embed"] == [["c"]]


def test_residency_never_blocks_the_server_model():
    from engine.llm.residency.residency import ResidencyPolicy

    class Busy:
        embedding_servers = {GEMMA: "http://x"}

    policy = ResidencyPolicy(Busy())

    async def full():
        raise AssertionError("not asked: the server model is answered first")

    policy.loaded = full
    assert run(policy.fits_alongside(GEMMA)) is True


def test_query_sites_send_the_same_text_for_bge_m3_and_the_prompt_for_gemma(tmp_path):
    from engine.agents.tool_choice.tool_selector import QUERY_CHARS, ToolSelector
    from engine.knowledge.knowledge_index import KnowledgeIndex
    from engine.storage.database import Database

    long_text = "x" * (QUERY_CHARS + 50)
    for model, expected in (("bge-m3", long_text[:QUERY_CHARS]),
                            (GEMMA, "task: search result | query: " + long_text[:QUERY_CHARS])):
        selector = ToolSelector(SimpleNamespace(all=lambda: []), None, model)
        assert selector.query_text(long_text) == expected
    database = Database(tmp_path / "k.sqlite")
    try:
        assert KnowledgeIndex(database, None, "bge-m3", [])._query_prefix == ""
        assert KnowledgeIndex(database, None, "nomic-embed-text", [])._query_prefix == "search_query: "
        assert KnowledgeIndex(database, None, GEMMA, [])._query_prefix == "task: search result | query: "
    finally:
        database.close()


class Recorder:
    def __init__(self):
        self.calls: list[list[str]] = []

    async def embed(self, model, texts):
        self.calls.append(list(texts))
        return [[1.0, 0.0] for _ in texts]


def test_memory_and_skill_search_prompt_only_gemma(tmp_path):
    from engine.memory.long_term_memory import LongTermMemory
    from engine.memory.skill_library import SkillLibrary
    from engine.storage.database import Database

    for model, expected in (("bge-m3", "dove abito?"), (GEMMA, "task: search result | query: dove abito?")):
        database = Database(tmp_path / f"{model}.sqlite")
        try:
            client = Recorder()
            memory = LongTermMemory(database, client, model, mirror_dir=tmp_path / f"mirror-{model}")
            run(memory.search("dove abito?"))
            skills = SkillLibrary(database, client, model, tmp_path / f"skills-{model}")
            run(skills.search("dove abito?", None))
            assert client.calls == [[expected], [expected]]
        finally:
            database.close()


def test_the_container_wires_the_server_only_when_set():
    from engine.app import container

    source = open(container.__file__, encoding="utf-8").read()
    assert 'if server := str(getattr(services.settings.memory, "embedding_server", "") or "").strip():' in source
    from engine.core.settings.data import MemorySettings
    assert MemorySettings().embedding_server == ""
