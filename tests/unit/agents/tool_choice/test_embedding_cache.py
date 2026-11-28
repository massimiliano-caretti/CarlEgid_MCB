"""The tool selector's embedding cache on disk (engine/agents/tool_choice/embedding_cache.py)."""

import numpy as np

from engine.agents.tool_choice import embedding_cache


def test_saved_embeddings_load_back(tmp_path):
    path = tmp_path / "cache" / "tool_embeddings.npz"
    embedding_cache.save(path, {"a": np.array([1.0, 2.0], dtype=np.float32)})
    loaded = embedding_cache.load(path)
    assert list(loaded) == ["a"] and loaded["a"].tolist() == [1.0, 2.0]
    assert not (path.parent / "tool_embeddings.tmp.npz").exists()


def test_no_path_or_unreadable_file_gives_nothing(tmp_path):
    broken = tmp_path / "tool_embeddings.npz"
    broken.write_text("not an npz")
    assert embedding_cache.load(None) == {} and embedding_cache.load(tmp_path / "missing.npz") == {}
    assert embedding_cache.load(broken) == {}
    embedding_cache.save(None, {"a": np.zeros(2)})                 # nothing to write, no error


def test_a_partial_hit_embeds_only_the_new_texts():
    """P2-3: [cached, new] sends only "new" to the embedding model; the vectors come back in the request's order."""
    import asyncio

    from engine.llm.backends.ollama_client import OllamaClient

    client = OllamaClient("http://127.0.0.1:9")
    sent = []

    class Response:
        status_code = 200

        def __init__(self, texts):
            self._texts = texts

        def json(self):
            return {"embeddings": [[float(len(text))] for text in self._texts]}

    class Http:
        async def post(self, url, timeout=None, json=None):
            sent.append(list(json["input"]))
            return Response(json["input"])

    client._client = lambda: Http()

    async def no_options(model):
        return {}
    client._embed_options = no_options
    assert asyncio.run(client.embed("m", ["aa"])) == [[2.0]]
    assert asyncio.run(client.embed("m", ["bbb", "aa", "c"])) == [[3.0], [2.0], [1.0]]
    assert sent == [["aa"], ["bbb", "c"]]
    assert asyncio.run(client.embed("m", ["c", "bbb"])) == [[1.0], [3.0]] and len(sent) == 2


def test_a_changed_description_is_embedded_again():
    """Review 2026-10-29: the in-memory matrix was keyed by the tool names only."""
    import asyncio
    from types import SimpleNamespace

    from engine.agents.tool_choice.tool_selector.selector import ToolSelector

    class Tool:
        def __init__(self, name, description):
            self.name, self.description = name, description

        def definition(self):
            return SimpleNamespace(name=self.name, description=self.description)

    tools = [Tool("read_file", "reads a file")]
    embedded = []

    class Client:
        async def embed(self, model, texts):
            embedded.extend(texts)
            return [[1.0, float(len(text))] for text in texts]

    selector = ToolSelector(SimpleNamespace(all=lambda: tools), Client(), "m")
    asyncio.run(selector._tool_embeddings())
    asyncio.run(selector._tool_embeddings())
    assert len(embedded) == 1
    tools[0].description = "reads a file, or a page of it"
    asyncio.run(selector._tool_embeddings())
    assert embedded[-1] == "read file: reads a file, or a page of it"


def test_racing_saves_never_leave_the_older_snapshot(tmp_path, monkeypatch):
    """Review 2026-10-29: the snapshot was taken under the lock, the write outside it."""
    import json
    import threading

    from engine.agents.tool_choice import tool_telemetry
    from engine.core import atomic_write as module

    import time

    store = tool_telemetry.TelemetryStore(tmp_path / "stats.json")
    store._saved_at = time.monotonic()            # record()'s own save is not due: only the two threads write
    store.record("m", "pc", [("native", "")])
    first_writing, release = threading.Event(), threading.Event()
    real = module.atomic_write

    def slow(path, text):
        if not first_writing.is_set():
            first_writing.set()
            release.wait(0.5)                     # the older snapshot is still being written
        real(path, text)
    monkeypatch.setattr(module, "atomic_write", slow)
    older = threading.Thread(target=store.save)
    older.start()
    first_writing.wait(1)
    store.record("m", "pc", [("native", "")])
    newer = threading.Thread(target=store.save)
    newer.start()
    release.set()
    older.join()
    newer.join()
    saved = json.loads((tmp_path / "stats.json").read_text())
    assert saved["m|pc"]["outcomes"]["native"] == 2
