"""
P32: the memory panel's history of a memory, through the real engine under the response-contract guard: the versions
with who changed them, two versions compared, an older one restored (recorded), a deleted memory listed and brought
back; another user's memory answers 404.
"""

from __future__ import annotations

import asyncio

from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


def _offline_embeddings(services):
    async def embed(model, texts):
        return [[float(len(text) % 7 + 1), 1.0, float(text.count(" ") + 1)] for text in texts]
    services.ollama.embed = embed


def test_history_compare_and_restore(isolated_settings):
    with _client() as client:
        _offline_embeddings(client.app.state.services)
        created = _ok(client.post("/api/memory", json={"content": "Uses Linux.", "description": "OS", "type": "user"}))
        memory_id = created["id"]
        _ok(client.patch(f"/api/memory/{memory_id}", json={"content": "Uses Linux and macOS."}))
        history = _ok(client.get(f"/api/memory/{memory_id}/history"))
        assert history["exists"] is True
        assert [(v["version"], v["action"], v["actor"]) for v in history["versions"]] == [
            (2, "edited", "user"), (1, "created", "user")]
        comparison = _ok(client.get(f"/api/memory/{memory_id}/compare", params={"older": 1, "newer": 2}))
        assert comparison["changed"] == ["content"]
        assert {"op": "insert", "text": " and macOS"} in comparison["content"]
        assert client.get(f"/api/memory/{memory_id}/compare", params={"older": 1, "newer": 9}).status_code == 404
        restored = _ok(client.post(f"/api/memory/{memory_id}/restore", json={"version": 1}))
        assert restored["content"] == "Uses Linux." and restored["review_overdue"] is False
        assert _ok(client.get(f"/api/memory/{memory_id}/history"))["versions"][0]["detail"] == "from version 1"
        assert _ok(client.delete(f"/api/memory/{memory_id}"))["deleted"] is True
        deleted = _ok(client.get("/api/memory/deleted"))
        assert [(v["memory_id"], v["action"]) for v in deleted] == [(memory_id, "deleted")]
        assert _ok(client.get(f"/api/memory/{memory_id}/history"))["exists"] is False
        back = _ok(client.post(f"/api/memory/{memory_id}/restore", json={"version": 2}))
        assert back["id"] == memory_id and back["content"] == "Uses Linux and macOS."
        assert _ok(client.get("/api/memory/deleted")) == []
        assert client.get("/api/memory/unknown/history").status_code == 404


def test_another_user_s_memory_has_no_history_here(isolated_settings):
    with _client() as client:
        services = client.app.state.services
        _offline_embeddings(services)
        theirs = asyncio.run(services.long_term_memory.save("Private.", "Private", "user", user_id="someone-else"))
        assert client.get(f"/api/memory/{theirs['id']}/history").status_code == 404
        assert client.post(f"/api/memory/{theirs['id']}/restore", json={"version": 1}).status_code == 404
        services.long_term_memory.delete(theirs["id"], "someone-else")
        assert client.get(f"/api/memory/{theirs['id']}/history").status_code == 404     # deleted: still theirs
        assert _ok(client.get("/api/memory/deleted")) == []
