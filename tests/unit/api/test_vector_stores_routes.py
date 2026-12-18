"""
FEAT-22b /v1/vector_stores (engine/api/compat/vector_stores.py): off = 404 everywhere; on, an API client of an account
creates a store (a collection), adds a file, follows its indexing and searches it; a reader through a group searches
until removed from the group (404 at once), another account always gets 404.
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from tests.unit.knowledge.test_document_rag import FakeClient

TEXT = b"The hive inspection checklist: open the lid slowly, look for the queen, count the frames of brood.\n"


def _switch(client, on: bool) -> None:
    client.app.state.services.settings.integrations.setdefault("openai_api", {})["vector_stores"] = on


@pytest.fixture()
def app(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        services.knowledge._client = FakeClient()
        services.knowledge.options.reranker = "off"
        users = {}
        for name in ("admin", "anna", "sara", "marco"):
            answer = client.post("/api/auth/register", json={"username": name, "password": "password123-test-passphrase"}).json()
            users[name] = (answer["user"]["id"], {"Authorization": f"Bearer {answer['token']}"})
        keys = {}
        for name in ("anna", "sara", "marco"):
            _, plain = services.api_keys.create(users[name][0], f"{name} key", "full")
            keys[name] = {"Authorization": f"Bearer {plain}"}
        yield client, users, keys


def test_off_answers_404_everywhere(app):
    client, _, keys = app
    _switch(client, False)
    for method, url in (("post", "/v1/vector_stores"), ("get", "/v1/vector_stores"), ("get", "/v1/vector_stores/vs_x"),
                        ("get", "/v1/vector_stores/vs_x/files/vsfile_x"), ("post", "/v1/vector_stores/vs_x/search")):
        extra = {"json": {"name": "n", "query": "q"}} if method == "post" else {}
        assert getattr(client, method)(url, headers=keys["anna"], **extra).status_code == 404


def test_add_track_search_and_revoke(app):
    client, users, keys = app
    _switch(client, True)
    store = client.post("/v1/vector_stores", json={"name": "Hives"}, headers=keys["anna"]).json()
    assert store["object"] == "vector_store" and store["id"].startswith("vs_") and store["file_counts"]["total"] == 0
    sid = store["id"]
    added = client.post(f"/v1/vector_stores/{sid}/files", headers=keys["anna"],
                        files={"file": ("checklist.md", TEXT, "text/markdown")})
    assert added.status_code == 200, added.text
    file_id = added.json()["id"]
    collection_id = sid[len("vs_"):]
    deadline = time.monotonic() + 30                                  # the folder's usual background indexing job
    while True:
        status = client.get(f"/v1/vector_stores/{sid}/files/{file_id}", headers=keys["anna"]).json()
        if status["status"] != "in_progress" or time.monotonic() > deadline:
            break
        time.sleep(0.1)
    assert status["status"] == "completed", status
    assert client.get(f"/v1/vector_stores/{sid}", headers=keys["anna"]).json()["file_counts"]["completed"] == 1
    found = client.post(f"/v1/vector_stores/{sid}/search", json={"query": "queen brood frames"}, headers=keys["anna"])
    hit = found.json()["data"][0]
    assert hit["file_id"] == file_id and hit["filename"] == "checklist.md" and "queen" in hit["content"][0]["text"]
    assert "location" in hit["attributes"] and isinstance(hit["score"], float)
    # Another account: 404 on every route, its own list does not show the store
    for url in (f"/v1/vector_stores/{sid}", f"/v1/vector_stores/{sid}/files/{file_id}"):
        assert client.get(url, headers=keys["marco"]).status_code == 404
    assert client.post(f"/v1/vector_stores/{sid}/search", json={"query": "queen"}, headers=keys["marco"]).status_code == 404
    assert client.get("/v1/vector_stores", headers=keys["marco"]).json()["data"] == []
    # A reader through a group searches but never adds; removed from the group: 404 at once
    group = client.post("/api/groups", json={"name": "Beekeepers"}).json()
    client.put(f"/api/groups/{group['id']}", json={"members": [users["sara"][0]]})
    client.put(f"/api/knowledge/collections/{collection_id}/groups", headers=users["anna"][1],
               json={"grants": [{"group_id": group["id"], "access": "read"}]})
    assert client.post(f"/v1/vector_stores/{sid}/search", json={"query": "queen"}, headers=keys["sara"]).json()["data"]
    assert client.post(f"/v1/vector_stores/{sid}/files", headers=keys["sara"],
                       files={"file": ("x.md", TEXT, "text/markdown")}).status_code == 404
    client.put(f"/api/groups/{group['id']}", json={"members": []})
    assert client.post(f"/v1/vector_stores/{sid}/search", json={"query": "queen"}, headers=keys["sara"]).status_code == 404
    assert client.get(f"/v1/vector_stores/{sid}", headers=keys["sara"]).status_code == 404
    assert client.get("/v1/vector_stores/vs_unknown", headers=keys["anna"]).status_code == 404
