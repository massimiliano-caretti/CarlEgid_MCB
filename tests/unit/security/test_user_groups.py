"""
FEAT-19: groups of accounts and what they may use (engine/security/auth/user_groups.py, the owner's routes, the
checks of engine/tools/framework/access_guard.py). A group that lists nothing changes nothing; once a group of an
account lists models or tool groups, that account gets only their union; the owner is never limited; the turn's own
controls are never taken away; a change applies at once (the cache follows it); a model outside the list becomes the
first allowed one; a deleted account leaves its groups; the routes are the owner's.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

from fastapi.testclient import TestClient

from engine.security.auth import user_groups


def _tool(name, group):
    return SimpleNamespace(name=name, group=group)


def test_groups_limit_only_what_they_list(isolated_settings):
    from engine.main import create_app
    from engine.tools.framework.access_guard import unavailable_reason
    from engine.tools.framework.base import ToolContext

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        owner = client.post("/api/auth/register", json={"username": "boss", "password": "password123-test-passphrase"}).json()["user"]
        member1 = client.post("/api/auth/register", json={"username": "member1", "password": "password123-test-passphrase"}).json()["user"]
        assert user_groups.allowed(services, member1["id"], "model") is None                  # no group: no limit
        group = client.post("/api/groups", json={"name": "Students"}).json()
        assert client.post("/api/groups", json={"name": "students"}).status_code == 400    # names are unique
        changed = client.put(f"/api/groups/{group['id']}", json={"members": [member1["id"], owner["id"]]}).json()
        assert changed["members"] == sorted([member1["id"], owner["id"]])
        assert user_groups.allowed(services, member1["id"], "tool_group") is None             # it lists nothing yet
        client.put(f"/api/groups/{group['id']}", json={"grants": {"model": ["small:1b"], "tool_group": ["web"]}})
        assert user_groups.allowed(services, member1["id"], "model") == frozenset({"small:1b"})
        assert user_groups.allowed(services, owner["id"], "model") is None                 # the owner: never
        assert user_groups.model_gate(services, member1["id"], "big:70b") == "small:1b"
        assert user_groups.model_gate(services, owner["id"], "big:70b") == "big:70b"
        assert user_groups.tool_refusal(_tool("search_documents", "documents"), services, member1["id"])
        assert user_groups.tool_refusal(_tool("web_search", "web"), services, member1["id"]) is None
        assert user_groups.tool_refusal(_tool("find_tools", "agents"), services, member1["id"]) is None
        assert user_groups.tool_refusal(_tool("delegate_task", "agents"), services, member1["id"])

        async def emit(event):
            pass

        context = ToolContext(conversation_id=None, model_name="m", services=services, emit=emit, user_id=member1["id"],
                              restricted=False)
        tool = services.tools.get("search_documents")
        assert "groups" in (unavailable_reason(tool, context) or "")
        started = time.perf_counter()
        for _ in range(2000):
            user_groups.tool_refusal(tool, services, member1["id"])
        assert time.perf_counter() - started < 0.2                   # from memory: no query per call

        client.put(f"/api/groups/{group['id']}", json={"grants": {"model": [], "tool_group": []}})
        assert user_groups.allowed(services, member1["id"], "model") is None                  # the change applies at once
        assert client.put(f"/api/groups/{group['id']}", json={"members": ["nobody"]}).status_code == 400
        assert client.put(f"/api/groups/{group['id']}", json={"grants": {"secret": ["x"]}}).status_code == 400
        assert client.put("/api/groups/none", json={"members": []}).status_code == 404
        listing = client.get("/api/groups").json()
        assert [g["name"] for g in listing["groups"]] == ["Students"] and "web" in listing["tool_groups"]
        assert {u["id"]: u["owner"] for u in listing["users"]}[owner["id"]] is True
        network = TestClient(client.app, client=("192.168.1.60", 50000))
        token = client.post("/api/auth/login", json={"username": "member1", "password": "password123-test-passphrase"}).json().get("token")
        assert network.get("/api/groups", headers={"Authorization": f"Bearer {token}"}).status_code in (401, 403)
        user_groups.forget_user(services, member1["id"])
        assert member1["id"] not in client.get("/api/groups").json()["groups"][0]["members"]
        assert client.delete(f"/api/groups/{group['id']}").json() == {"removed": True}


def test_groups_limit_the_shared_collections_at_listing_and_at_search(isolated_settings):
    """Two groups and collections the owner shares: a limited account lists and searches only the shared collections
    its groups allow (the union), never another account's collection it was not shared; its own collections are never
    limited; an account whose groups list no collection keeps every share; the owner is never limited."""
    from engine.main import create_app
    from engine.knowledge.knowledge_index import chat_search_scope

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        knowledge = services.knowledge
        assert knowledge is not None and knowledge.collection_gate is not None              # wired by services
        boss = client.post("/api/auth/register", json={"username": "boss", "password": "password123-test-passphrase"}).json()["user"]
        member1 = client.post("/api/auth/register", json={"username": "member1", "password": "password123-test-passphrase"}).json()["user"]
        member2 = client.post("/api/auth/register", json={"username": "member2", "password": "password123-test-passphrase"}).json()["user"]
        first = knowledge.create_collection("Handbook", boss["id"])
        second = knowledge.create_collection("Budget", boss["id"])
        private = knowledge.create_collection("Private", boss["id"])
        own = knowledge.create_collection("Alpha notes", member1["id"])
        for collection in (first, second):
            for member in (member1, member2):
                knowledge.add_collection_member(collection["id"], member["id"], boss["id"])

        def names(user):
            return sorted(c["name"] for c in knowledge.list_collections(user["id"]))

        assert names(member1) == ["Alpha notes", "Budget", "Handbook"]                           # no group: every share
        readers = client.post("/api/groups", json={"name": "Readers"}).json()
        everyone = client.post("/api/groups", json={"name": "Everyone"}).json()
        client.put(f"/api/groups/{readers['id']}", json={"members": [member1["id"]],
                                                         "grants": {"collection": [first["id"]]}})
        client.put(f"/api/groups/{everyone['id']}", json={"members": [member1["id"], member2["id"]],
                                                          "grants": {"model": ["small:1b"]}})
        assert names(member1) == ["Alpha notes", "Handbook"]                                     # her own is never limited
        assert names(member2) == ["Budget", "Handbook"]                                        # lists no collection
        assert knowledge.collection_for_user(second["id"], member1["id"]) is None
        assert knowledge.collection_source_ids(second["id"], member1["id"]) is None            # searches her own, not it
        assert knowledge.collection_for_user(first["id"], member1["id"])["name"] == "Handbook"
        assert knowledge.collection_for_user(own["id"], member1["id"])["name"] == "Alpha notes"
        assert chat_search_scope(services, {"knowledge_collection": second["id"]}, member1["id"]) == \
            (member1["id"], None, second["id"])                                                 # not the owner's documents
        assert chat_search_scope(services, {"knowledge_collection": first["id"]}, member1["id"]) == \
            (boss["id"], None, first["id"])
        assert knowledge.collection_for_user(private["id"], member1["id"]) is None              # never shared with her
        client.put(f"/api/groups/{everyone['id']}", json={"grants": {"collection": [second["id"]]}})
        assert names(member1) == ["Alpha notes", "Budget", "Handbook"]                           # the union of her groups
        assert names(member2) == ["Budget"]
        assert names(boss) == ["Budget", "Handbook", "Private"]                              # the owner: never limited
        listing = client.get("/api/groups").json()
        assert [(c["name"], c["owner"]) for c in listing["collections"]] == [("Budget", "boss"), ("Handbook", "boss")]
        assert sorted(next(g for g in listing["groups"] if g["name"] == "Readers")["grants"]["collection"]) == \
            [first["id"]]


def test_a_shared_owners_other_collections_are_not_reachable_by_name(monkeypatch):
    """search_documents in a chat that searches a collection someone shared: a name of another collection of theirs,
    never shared, is refused like a missing one (and the error lists only what this account may use)."""
    import asyncio

    from engine.tools.framework.base import ToolContext
    from engine.tools.personal import knowledge as knowledge_tool

    class Knowledge:
        def has_sources(self, user_id):
            return True

        def find_collection(self, name, user_id):
            return {"id": "c-private", "user_id": user_id, "name": name} if user_id == "boss" else None

        def collection_for_user(self, collection_id, user_id):
            return {"id": collection_id, "user_id": "boss"} if collection_id == "c-shared" else None

        def list_collections(self, user_id):
            return [{"name": "Shared one"}] if user_id == "member1" else [{"name": "Private"}, {"name": "Shared one"}]

    monkeypatch.setattr(knowledge_tool, "chat_search_scope", lambda services, conversation, user_id:
                        ("boss", None, "c-shared"))
    services = SimpleNamespace(knowledge=Knowledge(), conversations=SimpleNamespace(get_conversation=lambda _id: {}))

    async def emit(event):
        pass

    context = ToolContext(conversation_id="c1", model_name="m", services=services, emit=emit, user_id="member1",
                          restricted=False)
    tool = knowledge_tool.SearchDocumentsTool()
    result = asyncio.run(tool.run({"query": "salaries", "collection": "Private"}, context))
    assert not result.ok and "no collection named 'Private'" in result.output
    assert "(collections: Shared one)" in result.output


def test_the_model_menu_shows_a_group_only_its_models():
    from engine.api.routes.system.models import _for
    from engine.security.auth.access_policy import Access

    rows = [{"name": "small:1b", "source": "ollama"}, {"name": "big:70b", "source": "ollama"}]
    limits = {"member1": frozenset({"small:1b"}), "member2": None}
    services = SimpleNamespace(remote_models=None)
    original = user_groups.allowed
    user_groups.allowed = lambda _services, user_id, kind: limits[user_id] if kind == "model" else None
    try:
        def seen(user_id, role="user"):
            access = Access(user={"id": user_id, "role": role}, local=False)
            return [row["name"] for row in _for(access, services, rows)]

        assert seen("member1") == ["small:1b"]                               # her group lists one model
        assert seen("member2") == ["small:1b", "big:70b"]                   # no group that lists models: every one
        assert seen("member1", "admin") == ["small:1b", "big:70b"]           # the owner sees them all
    finally:
        user_groups.allowed = original
