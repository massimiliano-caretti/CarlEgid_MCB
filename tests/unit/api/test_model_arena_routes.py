"""
UNS-6: the Model Arena's routes through the real engine (under the response-contract guard) with a fake Ollama and a
small GPU: the catalogue offers the local chat models only; a run streams both answers and the resident model comes back
with its context; the vote reveals a blind run and feeds the win table; the run is refused while a chat turn runs (the
chat-active check), for the same model twice or an unknown one, with Ollama off; the chat's chosen model never changes;
the ratings wait for enough votes, then rate (blind only on request); a network client is refused everywhere.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tests.unit.api.test_web_contracts_owner_devices import _client, _ok
from tests.unit.llm.model_arena.fakes import GB, FakeInfo, FakeOllama, FakeResidency, gpu_probe

RESIDENT = {"name": "chat:9b", "size": 6 * GB, "size_vram": 6 * GB, "context_length": 16384}


def _events(response) -> list[dict]:
    assert response.status_code == 200, response.text[:300]
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


@pytest.fixture
def arena(isolated_settings, monkeypatch):
    """The owner's client; the engine's Ollama, residency and model list replaced by the fakes."""
    fake = FakeOllama(loaded=[RESIDENT])
    infos = [FakeInfo("alpha:4b"), FakeInfo("beta:8b"), FakeInfo("nomic-embed-text", capabilities=["embedding"]),
             FakeInfo("chat:9b")]
    monkeypatch.setattr("engine.llm.residency.gpu_memory.query_gpu_memory", gpu_probe([900, 5200]))
    with _client() as client:
        services = client.app.state.services
        for name in ("loaded_models", "unload_model", "chat", "chat_stream", "is_available"):
            monkeypatch.setattr(services.ollama, name, getattr(fake, name))
        monkeypatch.setattr(services.ollama, "_loaded_context", fake._loaded_context)
        small = FakeResidency(fake, capacity=1)
        for name in ("can_coexist", "fits_alongside"):
            monkeypatch.setattr(services.residency, name, getattr(small, name))

        async def list_models(check: bool = False):
            return list(infos)

        monkeypatch.setattr(services.models, "list_models", list_models)
        chats: list[str] = []
        monkeypatch.setattr(client.app.state.chat_runner, "active_conversations", lambda *a, **k: list(chats))
        yield SimpleNamespace(client=client, fake=fake, chats=chats, settings=services.settings)


def test_the_catalogue_offers_the_local_chat_models(arena):
    catalog = _ok(arena.client.get("/api/model-arena/catalog"))
    assert [model["name"] for model in catalog["models"]] == ["alpha:4b", "beta:8b", "chat:9b"]
    assert catalog["defaults"]["max_tokens"] == 512 and catalog["running"] is False
    assert catalog["wins"] == {"pairs": [], "models": []}


def test_a_run_streams_both_answers_and_the_vote_counts(arena):
    chosen = (arena.settings.ollama.default_model, arena.settings.router.conversation_model)
    events = _events(arena.client.post("/api/model-arena/run", json={"prompt": "Why is the sky blue?",
                                                                      "model_a": "alpha:4b", "model_b": "beta:8b"}))
    kinds = [event["type"] for event in events]
    assert kinds[0] == "start" and kinds[-1] == "done" and kinds.count("result") == 2 and "delta" in kinds
    assert arena.fake.together_seen == [{"alpha:4b"}, {"beta:8b"}] and arena.fake.names() == ["chat:9b"]
    assert ("chat", "chat:9b", {"num_ctx": 16384}, 0) in arena.fake.calls
    done = events[-1]
    assert done["votable"] is True
    voted = _ok(arena.client.post(f"/api/model-arena/runs/{done['run_id']}/vote", json={"choice": "a"}))
    assert voted["models"] == {"a": "alpha:4b", "b": "beta:8b"} and voted["metrics"]["a"]["output_tokens"] == 6
    assert voted["wins"]["models"][0] == {"name": "alpha:4b", "wins": 1, "losses": 0, "ties": 0, "votes": 1,
                                          "win_rate": 1.0}
    assert _ok(arena.client.get("/api/model-arena/wins"))["pairs"][0]["votes"] == 1
    assert (arena.settings.ollama.default_model, arena.settings.router.conversation_model) == chosen


def test_a_blind_run_tells_the_names_only_with_the_vote(arena):
    events = _events(arena.client.post("/api/model-arena/run", json={"prompt": "hi", "model_a": "alpha:4b",
                                                                      "model_b": "beta:8b", "blind": True}))
    assert "models" not in events[0] and all("metrics" not in e for e in events if e["type"] == "result")
    voted = _ok(arena.client.post(f"/api/model-arena/runs/{events[-1]['run_id']}/vote", json={"choice": "tie"}))
    assert set(voted["models"].values()) == {"alpha:4b", "beta:8b"} and voted["blind"] is True


def test_the_refusals_before_anything_loads(arena):
    body = {"prompt": "hi", "model_a": "alpha:4b", "model_b": "beta:8b"}
    arena.chats.append("c1")                       # a person's chat turn is running
    busy = arena.client.post("/api/model-arena/run", json=body)
    assert busy.status_code == 409 and "chat turn" in busy.json()["detail"]
    arena.chats.clear()
    assert arena.client.post("/api/model-arena/run", json={**body, "model_b": "alpha:4b"}).status_code == 400
    assert arena.client.post("/api/model-arena/run", json={**body, "model_b": "nomic-embed-text"}).status_code == 400
    assert arena.client.post("/api/model-arena/run", json={**body, "prompt": " "}).status_code == 400
    assert arena.client.post("/api/model-arena/run", json={**body, "temperature": 9}).status_code == 400
    arena.fake.available = False
    assert arena.client.post("/api/model-arena/run", json=body).status_code == 503
    assert not [call for call in arena.fake.calls if call[0] in ("stream", "unload", "chat")]
    assert arena.client.post("/api/model-arena/runs/nothing/vote", json={"choice": "a"}).status_code == 404
    assert arena.client.post("/api/model-arena/runs/nothing/vote", json={"choice": "c"}).status_code == 400


def test_the_ratings_wait_for_enough_votes_then_rate(arena):
    from engine.llm.model_arena.votes import ArenaVotes, votes_path

    empty = _ok(arena.client.get("/api/model-arena/ratings"))
    assert not empty["ready"] and empty["votes_needed"] == 10 and empty["models"] == []
    store = ArenaVotes(votes_path(arena.settings))
    for i in range(12):                                # alpha wins 9 of 12, the first 4 runs blind
        store.save_run(f"r{i}", "alpha:4b", "beta:8b", blind=i < 4, metrics={})
        store.vote(f"r{i}", "a" if i % 4 else "b")
    board = _ok(arena.client.get("/api/model-arena/ratings"))
    assert board["ready"] and board["blind_only"] is False and board["auto"] and board["blind_votes"] == 4
    top = board["models"][0]
    assert top["name"] == "alpha:4b" and top["rating"] > 1000 > board["models"][1]["rating"]
    assert top["ci_low"] <= top["rating"] <= top["ci_high"] and top["votes"] == 12
    blind = _ok(arena.client.get("/api/model-arena/ratings", params={"blind_only": "true"}))
    assert blind["blind_only"] and not blind["auto"] and not blind["ready"] and blind["votes_needed"] == 6


def test_a_network_client_is_refused(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("192.168.1.50", 50000)) as client:
        for method, path in (("get", "/api/model-arena/catalog"), ("post", "/api/model-arena/run"),
                             ("get", "/api/model-arena/wins"), ("post", "/api/model-arena/runs/x/vote"),
                             ("get", "/api/model-arena/ratings")):
            assert getattr(client, method)(path).status_code in (401, 403)
