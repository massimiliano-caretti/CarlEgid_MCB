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
        owner = client.post("/api/auth/register", json={"username": "boss", "password": "password123"}).json()["user"]
        anna = client.post("/api/auth/register", json={"username": "anna", "password": "password123"}).json()["user"]
        assert user_groups.allowed(services, anna["id"], "model") is None                  # no group: no limit
        group = client.post("/api/groups", json={"name": "Students"}).json()
        assert client.post("/api/groups", json={"name": "students"}).status_code == 400    # names are unique
        changed = client.put(f"/api/groups/{group['id']}", json={"members": [anna["id"], owner["id"]]}).json()
        assert changed["members"] == sorted([anna["id"], owner["id"]])
        assert user_groups.allowed(services, anna["id"], "tool_group") is None             # it lists nothing yet
        client.put(f"/api/groups/{group['id']}", json={"grants": {"model": ["small:1b"], "tool_group": ["web"]}})
        assert user_groups.allowed(services, anna["id"], "model") == frozenset({"small:1b"})
        assert user_groups.allowed(services, owner["id"], "model") is None                 # the owner: never
        assert user_groups.model_gate(services, anna["id"], "big:70b") == "small:1b"
        assert user_groups.model_gate(services, owner["id"], "big:70b") == "big:70b"
        assert user_groups.tool_refusal(_tool("search_documents", "documents"), services, anna["id"])
        assert user_groups.tool_refusal(_tool("web_search", "web"), services, anna["id"]) is None
        assert user_groups.tool_refusal(_tool("find_tools", "agents"), services, anna["id"]) is None
        assert user_groups.tool_refusal(_tool("delegate_task", "agents"), services, anna["id"])

        async def emit(event):
            pass

        context = ToolContext(conversation_id=None, model_name="m", services=services, emit=emit, user_id=anna["id"],
                              restricted=False)
        tool = services.tools.get("search_documents")
        assert "groups" in (unavailable_reason(tool, context) or "")
        started = time.perf_counter()
        for _ in range(2000):
            user_groups.tool_refusal(tool, services, anna["id"])
        assert time.perf_counter() - started < 0.2                   # from memory: no query per call

        client.put(f"/api/groups/{group['id']}", json={"grants": {"model": [], "tool_group": []}})
        assert user_groups.allowed(services, anna["id"], "model") is None                  # the change applies at once
        assert client.put(f"/api/groups/{group['id']}", json={"members": ["nobody"]}).status_code == 400
        assert client.put(f"/api/groups/{group['id']}", json={"grants": {"secret": ["x"]}}).status_code == 400
        assert client.put("/api/groups/none", json={"members": []}).status_code == 404
        listing = client.get("/api/groups").json()
        assert [g["name"] for g in listing["groups"]] == ["Students"] and "web" in listing["tool_groups"]
        assert {u["id"]: u["owner"] for u in listing["users"]}[owner["id"]] is True
        network = TestClient(client.app, client=("192.168.1.60", 50000))
        token = client.post("/api/auth/login", json={"username": "anna", "password": "password123"}).json().get("token")
        assert network.get("/api/groups", headers={"Authorization": f"Bearer {token}"}).status_code in (401, 403)
        user_groups.forget_user(services, anna["id"])
        assert anna["id"] not in client.get("/api/groups").json()["groups"][0]["members"]
        assert client.delete(f"/api/groups/{group['id']}").json() == {"removed": True}


def test_the_model_menu_shows_a_group_only_its_models():
    from engine.api.routes.system.models import _for
    from engine.security.auth.access_policy import Access

    rows = [{"name": "small:1b", "source": "ollama"}, {"name": "big:70b", "source": "ollama"}]
    limits = {"anna": frozenset({"small:1b"}), "marco": None}
    services = SimpleNamespace(remote_models=None)
    original = user_groups.allowed
    user_groups.allowed = lambda _services, user_id, kind: limits[user_id] if kind == "model" else None
    try:
        def seen(user_id, role="user"):
            access = Access(user={"id": user_id, "role": role}, local=False)
            return [row["name"] for row in _for(access, services, rows)]

        assert seen("anna") == ["small:1b"]                               # her group lists one model
        assert seen("marco") == ["small:1b", "big:70b"]                   # no group that lists models: every one
        assert seen("anna", "admin") == ["small:1b", "big:70b"]           # the owner sees them all
    finally:
        user_groups.allowed = original
