"""
P33: the memory panel's map through the real engine under the response-contract guard: the nodes of the user's own
memories, the filters, a memory's records (its versions of P32 included); another user's memory answers 404 and never
shows on the map.
"""

from __future__ import annotations

import asyncio

from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


def _offline_embeddings(services):
    """A different direction per text: no two memories of the test are merged as near duplicates."""
    async def embed(model, texts):
        return [[1.0 if index == sum(map(ord, text)) % 16 else 0.0 for index in range(16)] for text in texts]
    services.ollama.embed = embed


def test_map_filters_and_records(isolated_settings):
    with _client() as client:
        services = client.app.state.services
        _offline_embeddings(services)
        created = _ok(client.post("/api/memory", json={
            "content": "The user's sister Giulia lives in Oxford.", "description": "Sister", "type": "user"}))
        _ok(client.post("/api/memory", json={"content": "Dinner with Giulia in Oxford on 2026-12-01.",
                                             "description": "Dinner plan", "type": "project"}))
        asyncio.run(services.long_term_memory.save("Secret trip with Giulia to Oslo.", "Theirs", "user",
                                                   user_id="someone-else"))
        answer = _ok(client.get("/api/memory/map"))
        nodes = {node["id"]: node for node in answer["nodes"]}
        assert nodes["person:giulia"]["count"] == 2 and nodes["person:giulia"]["role"] == "sister"
        assert "place:oxford" in nodes and "place:oslo" not in nodes and "event:day:2026-12-01" in nodes
        assert answer["totals"]["memories"] == 2 and answer["limits"]["nodes"] > 0
        assert any(edge["source"] == "person:giulia" and edge["target"] == "place:oxford" and edge["weight"] == 2
                   for edge in answer["edges"])
        only_user = _ok(client.get("/api/memory/map", params={"types": "user", "kinds": "person"}))
        assert [node["id"] for node in only_user["nodes"]] == ["person:giulia"]
        assert only_user["totals"]["memories"] == 1
        assert _ok(client.get("/api/memory/map", params={"q": "dinner"}))["totals"]["memories"] == 1
        _ok(client.patch(f"/api/memory/{created['id']}", json={"content": "The user's sister Giulia lives in Rome."}))
        records = _ok(client.get(f"/api/memory/{created['id']}/records"))
        assert records["memory"]["id"] == created["id"]
        assert [(v["version"], v["action"], v["actor"]) for v in records["versions"]] == [
            (2, "edited", "user"), (1, "created", "user")]
        assert "person:giulia" in {node["id"] for node in records["nodes"]}
        assert records["conversation"] is None and records["message"] is None
        assert "place:rome" in {node["id"] for node in _ok(client.get("/api/memory/map"))["nodes"]}


def test_another_user_s_memory_has_no_records_here(isolated_settings):
    with _client() as client:
        services = client.app.state.services
        _offline_embeddings(services)
        theirs = asyncio.run(services.long_term_memory.save("Private.", "Private", "user", user_id="someone-else"))
        assert client.get(f"/api/memory/{theirs['id']}/records").status_code == 404
        assert client.get("/api/memory/unknown/records").status_code == 404
        assert _ok(client.get("/api/memory/map"))["nodes"] == []
