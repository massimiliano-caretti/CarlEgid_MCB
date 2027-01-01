"""
Whose are the models Ollama holds (engine/llm/engines/ollama_owners.py), with a fake /api/ps and request tracker: a
model is CarlEgid's own only when CarlEgid's last request is the one its expires_at counts from (or the caller names
it); a model another program loaded or used afterwards, kept forever or not tracked is another program's; a model
leaving or wholly in RAM is neither waited for nor counted on the GPU. CarlEgid's own embedding requests (a real
OllamaClient on a mocked Ollama) make its embedding model its own, without touching a chat's warm state.
"""

from __future__ import annotations

import asyncio

from engine.llm.engines.ollama_owners import Held, held, variants
from tests.support.ollama_owner_fakes import LoadedModels, iso


def look(ollama, mine=()):
    return asyncio.run(held(ollama, mine))


def test_carlegids_models_and_another_programs():
    ollama = LoadedModels()
    ollama.load("quill:q4")                                   # CarlEgid's request loaded it
    ollama.load("judge:7b", owner="other")                    # nobody in this CarlEgid asked for it
    ollama.load("shared:4b", owner="after")                   # another program used it after CarlEgid
    found = look(ollama)
    assert found.own == ["quill:q4"] and found.foreign == ["judge:7b", "shared:4b"]
    assert found.owns("quill:q4") and not found.owns("judge:7b")
    assert found.reason() == "another program's model judge:7b and 1 more is loaded on Ollama (CarlEgid never " \
                             "unloads it)"


def test_the_caller_names_its_own_and_a_leaving_model_is_nobodys():
    ollama = LoadedModels()
    ollama.load("quill:q4", owner="other")
    ollama.load("old:1b", owner="other")
    ollama.leaving("old:1b")
    found = look(ollama, mine={"quill:q4"})
    assert found.own == ["quill:q4"] and found.foreign == [] and found.reason() == ""


def test_another_programs_model_in_ram_is_not_on_the_gpu():
    ollama = LoadedModels()
    ollama.load("embed:small", owner="other", vram=False)
    assert look(ollama) == Held([], [])


def test_what_cannot_be_told_is_another_programs():
    ollama = LoadedModels()
    ollama.load("quill:q4")
    ollama._keep_alive = "-1"                                 # forever: the last use cannot be read back
    assert look(ollama).foreign == ["quill:q4"]
    ollama._keep_alive = "30m"
    ollama.ps["quill:q4"]["expires_at"] = iso(10 * 365 * 86400)   # kept forever by another program's request
    assert look(ollama).foreign == ["quill:q4"]
    del ollama.ps["quill:q4"]["expires_at"], ollama.ps["quill:q4"]["size_vram"]
    assert look(ollama).foreign == ["quill:q4"]
    ollama.warm = None
    ollama.ps["quill:q4"]["expires_at"] = iso(1800)
    assert look(ollama).foreign == ["quill:q4"]


def test_latest_is_the_same_model():
    ollama = LoadedModels()
    ollama.load("gemma3")
    ollama.ps["gemma3:latest"] = {**ollama.ps.pop("gemma3"), "name": "gemma3:latest", "model": "gemma3:latest"}
    found = look(ollama)
    assert found.own == ["gemma3:latest"] and found.owns("gemma3")
    assert variants("m") == {"m", "m:latest"} and variants("m:latest") == {"m", "m:latest"}
    assert variants("m:q4") == {"m:q4"} and variants("") == set()


def test_no_ollama_holds_nothing():
    assert look(None) == Held()


# ------------------------------------------------------------------ CarlEgid's own embedding model
def embedding_client(monkeypatch, sent):
    """A real OllamaClient on a mocked Ollama: /api/embed answers, /api/ps lists bge-m3 on the GPU with its expires_at
    counted from the last embed request (as Ollama does: the end of the use + keep_alive)."""
    import httpx

    from engine.llm.backends import ollama_client as module

    embedded: list[bool] = []

    def handler(request):
        sent.append(request.url.path)
        if request.url.path == "/api/embed":
            embedded.append(True)
            return httpx.Response(200, json={"embeddings": [[0.1, 0.2]]})
        if request.url.path == "/api/ps":
            ends = iso(1800) if embedded else iso(1800 - 120)       # else: used two minutes ago by someone
            return httpx.Response(200, json={"models": [{"name": "bge-m3:latest", "model": "bge-m3:latest",
                                                         "size": 1 << 30, "size_vram": 1 << 30, "expires_at": ends}]})
        return httpx.Response(404)

    real = httpx.AsyncClient
    monkeypatch.setattr(module.httpx, "AsyncClient",
                        lambda *a, **k: real(*a, transport=httpx.MockTransport(handler), **k))
    return module.OllamaClient("http://ollama.test", keep_alive="30m")


def test_carlegids_embedding_requests_make_the_embedding_model_its_own(monkeypatch):
    sent: list[str] = []
    client = embedding_client(monkeypatch, sent)
    before = look(client)                                     # nobody this CarlEgid knows loaded it: another program's
    assert before.foreign == ["bge-m3:latest"] and before.own == []
    assert asyncio.run(client.embed("bge-m3", ["what is a cache?"])) == [[0.1, 0.2]]
    after = look(client)                                      # its own request: CarlEgid's, never waited for
    assert after.own == ["bge-m3:latest"] and after.foreign == [] and after.reason() == ""
    record = client.warm.owner("bge-m3")
    assert record is not None and not record.main and record.conversation is None
    assert sent == ["/api/ps", "/api/embed", "/api/ps"]


def test_an_embedding_inside_a_chat_step_keeps_the_chat_warm(monkeypatch):
    from engine.llm.residency import warm_state

    client = embedding_client(monkeypatch, [])

    async def turn():
        warm_state.bind_conversation("chat-1")
        with warm_state.main_call():
            client.warm.started("quill:q4")                   # the chat's own step
            await client.embed("bge-m3", ["what is a cache?"])  # a memory lookup inside the step

    asyncio.run(turn())
    assert client.warm.last_main("chat-1").model == "quill:q4" and client.warm.is_warm("chat-1", "quill:q4")
    assert not client.warm.is_warm("chat-1", "bge-m3")
