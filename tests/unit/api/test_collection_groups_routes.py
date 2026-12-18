"""
PC-4.3 routes (engine/api/routes/knowledge/collection_groups.py and the collection routes they change): the
collection's owner and the administrator set its owning group and grants, nobody else (404, as a missing one); a
writer lists the owner's folders, updates them, renames the collection but never deletes it; a reader selects it
in a chat and opens its cited files; an account outside the granted groups selects nothing and opens nothing.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from tests.unit.knowledge.test_document_rag import FakeClient, write
from tests.unit.knowledge.test_mcp_share_check import CLEAN, PERSONAL


@pytest.fixture()
def app(isolated_settings, tmp_path):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        services.knowledge._client = FakeClient()
        services.knowledge.options.reranker = "off"
        heads = {}
        for name in ("admin", "anna", "sara", "luca", "marco"):          # the first account is the administrator
            answer = client.post("/api/auth/register", json={"username": name, "password": "password123-test-passphrase"}).json()
            heads[name] = ({"Authorization": f"Bearer {answer['token']}"}, answer["user"]["id"])
        folder = tmp_path / "anna_docs"
        personal = write(folder, "personal.md", PERSONAL)
        clean = write(folder, "clean.md", CLEAN)
        knowledge = services.knowledge
        source = knowledge.add_source(str(folder), heads["anna"][1])
        asyncio.run(knowledge.index_source(source["id"]))
        collection = knowledge.create_collection("Handbook", heads["anna"][1])
        knowledge.set_collection_sources(collection["id"], [source["id"]], heads["anna"][1])
        knowledge.set_collection_exclusions(collection["id"], [str(personal)], heads["anna"][1])
        groups = {}
        for name, member in (("Sales", "sara"), ("Editors", "luca")):
            group = client.post("/api/groups", json={"name": name}).json()
            client.put(f"/api/groups/{group['id']}", json={"members": [heads[member][1]]})
            groups[name] = group["id"]
        yield client, heads, groups, collection, source, clean, personal


def test_only_the_owner_and_the_administrator_manage_the_groups(app):
    client, heads, groups, collection, *_ = app
    url = f"/api/knowledge/collections/{collection['id']}/groups"
    body = {"owner_group": None, "grants": [{"group_id": groups["Sales"], "access": "read"},
                                            {"group_id": groups["Editors"], "access": "write"}]}
    for outsider in ("sara", "luca", "marco"):
        assert client.get(url, headers=heads[outsider][0]).status_code == 404
        assert client.put(url, json=body, headers=heads[outsider][0]).status_code == 404
    saved = client.put(url, json=body, headers=heads["anna"][0]).json()
    assert {g["name"]: (g["access"], g["reach"]) for g in saved["groups"]} == {"Editors": ("write", 1),
                                                                               "Sales": ("read", 1)}
    assert saved["people"] == 2
    admin = client.put(url, json={"owner_group": groups["Sales"], "grants": []}, headers=heads["admin"][0]).json()
    assert admin["owner_group"] == groups["Sales"] and admin["people"] == 1
    bad = {"grants": [{"group_id": groups["Sales"], "access": "everything"}]}
    assert client.put(url, json=bad, headers=heads["anna"][0]).status_code == 400
    assert client.get("/api/knowledge/collections/nope/groups", headers=heads["admin"][0]).status_code == 404


def test_writers_readers_and_outsiders(app):
    client, heads, groups, collection, source, clean, personal = app
    cid = collection["id"]
    client.put(f"/api/knowledge/collections/{cid}/groups", headers=heads["anna"][0], json={
        "grants": [{"group_id": groups["Sales"], "access": "read"},
                   {"group_id": groups["Editors"], "access": "write"}]})
    listed = client.get("/api/knowledge/collections", headers=heads["sara"][0]).json()
    assert [(c["name"], c["access"], c["via_groups"]) for c in listed] == [("Handbook", "read", ["Sales"])]
    assert client.get("/api/knowledge/collections", headers=heads["marco"][0]).json() == []
    # The writer: the owner's folders, an update, a new name; never the deletion
    folders = client.get(f"/api/knowledge/collections/{cid}/folders", headers=heads["luca"][0]).json()
    assert [(f["id"], f["in_collection"]) for f in folders] == [(source["id"], True)]
    assert client.get(f"/api/knowledge/collections/{cid}/folders", headers=heads["sara"][0]).status_code == 404
    assert client.post(f"/api/knowledge/collections/{cid}/reindex", headers=heads["sara"][0]).status_code == 404
    renamed = client.patch(f"/api/knowledge/collections/{cid}", json={"name": "Team"}, headers=heads["luca"][0])
    assert renamed.json()["name"] == "Team"
    assert client.patch(f"/api/knowledge/collections/{cid}", json={"name": "X"},
                        headers=heads["sara"][0]).status_code == 404
    assert client.put(f"/api/knowledge/collections/{cid}/sources", json={"source_ids": [source["id"]]},
                      headers=heads["luca"][0]).json()["source_ids"] == [source["id"]]
    assert client.delete(f"/api/knowledge/collections/{cid}", headers=heads["luca"][0]).json() == {"deleted": False}
    # A chat selects the collection: the reader yes, the outsider no
    for name, status in (("sara", 200), ("marco", 404)):
        chat = client.post("/api/conversations", json={}, headers=heads[name][0]).json()
        answer = client.patch(f"/api/conversations/{chat['id']}", json={"knowledge_collection": cid},
                              headers=heads[name][0])
        assert answer.status_code == status, name
    # The citation link: the reader opens the shared file, never the left-out one; the outsider nothing
    def opened(name, path):
        return client.get("/api/knowledge/open", params={"path": str(path)}, headers=heads[name][0]).status_code

    assert opened("sara", clean) == 200 and opened("sara", personal) == 404
    assert opened("marco", clean) == 404 and opened("anna", personal) == 200
    # The Documents panel's trial search on the collection: the reader gets its files, never the left-out one
    def searched(name):
        hits = client.get("/api/knowledge/search", params={"q": "Mario Rossi contacts recipes flour",
                                                            "collection_id": cid}, headers=heads[name][0]).json()
        return sorted({hit["path"].rsplit("/", 1)[-1] for hit in hits})

    assert searched("sara") == ["clean.md"] and searched("marco") == []
    assert searched("anna") == ["clean.md", "personal.md"]                          # its owner sees everything
    # The administrator deletes any collection
    assert client.delete(f"/api/knowledge/collections/{cid}", headers=heads["admin"][0]).json() == {"deleted": True}
    assert opened("sara", clean) == 404


def test_reindex_starts_the_collections_folders(app, monkeypatch):
    from engine.api.routes.knowledge import knowledge as knowledge_routes

    client, heads, groups, collection, source, *_ = app
    cid = collection["id"]
    client.put(f"/api/knowledge/collections/{cid}/groups", headers=heads["anna"][0],
               json={"owner_group": groups["Editors"]})
    started = []
    monkeypatch.setattr(knowledge_routes, "_start_indexing", lambda services, row, user_id: started.append(
        (row["id"], user_id)))
    assert client.post(f"/api/knowledge/collections/{cid}/reindex", headers=heads["luca"][0]).json() == {"started": 1}
    assert started == [(source["id"], heads["luca"][1])]
