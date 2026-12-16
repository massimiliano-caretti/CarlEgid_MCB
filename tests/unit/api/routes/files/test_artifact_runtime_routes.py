"""
The routes of the artifacts' runtime (engine/api/routes/files/artifact_runtime.py) through the real engine, under the
response-contract guard, with the artifacts core replaced by tests/support/fakes/artifact_core.py:
  - an undeclared capability answers 403, another user's private artifact 404 (from the network too);
  - per-viewer storage is the viewer's own; the db limits answer 413 / 409;
  - ask answers 403 until the artifact's owner allows it, and only the owner may allow it;
  - a comment addressed to CarlEgid notifies the artifact's owner; only the author or the owner resolves;
  - files in (multipart, checked) and the download check; a publish from the page by the owner only.
"""

from __future__ import annotations

from contextlib import contextmanager

from fastapi.testclient import TestClient

from engine.assistant.artifacts.runtime import ask as asking
from tests.support.fakes.artifact_core import FakeArtifactCore

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
BASE = "/api/artifacts/{}/runtime"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


@contextmanager
def _engine():
    """(owner's local client, a network client signed in as bob, alice's token, the services, the fake core)."""
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        services = app.state.services
        core = FakeArtifactCore()
        services.artifacts = core
        alice = services.users.register("alice", "correct-horse-1", "Alice")
        bob = services.users.register("bob", "correct-horse-2", "bob@example.com")
        alice_token = services.users.create_session(alice["id"])
        network = TestClient(app, client=LAN)
        network.headers["Authorization"] = f"Bearer {services.users.create_session(bob['id'])}"
        yield local, network, alice_token, services, core, alice, bob


def test_undeclared_capabilities_and_private_artifacts_are_refused(isolated_settings):
    with _engine() as (local, network, alice_token, services, core, alice, bob):
        core.add("art1", alice["id"], ["db"])
        as_alice = {"Authorization": f"Bearer {alice_token}"}
        url = BASE.format("art1")
        info = _ok(local.get(f"{url}/capabilities", headers=as_alice))
        assert info == {"artifact_id": "art1", "declared": ["db"], "ask_permission": "unset", "role": "owner",
                        "viewer": {"user_id": alice["id"], "display_name": "Alice", "is_owner": True},
                        "policy": {"ask": "ask", "connectors": "ask"}, "consent": ["db"], "always": [], "kind": "page"}
        assert local.get(f"{url}/viewer", headers=as_alice).status_code == 403
        assert local.get(f"{url}/storage", headers=as_alice).status_code == 403
        assert local.get(f"{url}/comments", headers=as_alice).status_code == 403
        assert local.post(f"{url}/files/download", headers=as_alice, json={"size": 1}).status_code == 403
        # bob, from the network: alice's private artifact does not exist for him
        for response in (network.get(f"{url}/capabilities"), network.get(f"{url}/db/votes"),
                         network.put(f"{url}/db/votes/v1", json={"data": {"x": 1}})):
            assert response.status_code == 404
        assert local.get(f"{url}/capabilities").status_code == 404           # the signed-out owner is not alice
        core.add("art2", alice["id"], ["db", "viewer"], visibility="shared", share_token="tok-123")
        shared = BASE.format("art2")
        assert network.get(f"{shared}/viewer").status_code == 404
        viewer = _ok(network.get(f"{shared}/viewer", headers={"X-CarlEgid-Share": "tok-123"}))
        assert viewer == {"user_id": bob["id"], "display_name": "bob", "is_owner": False}


def test_storage_db_and_their_limits(isolated_settings):
    with _engine() as (local, network, alice_token, services, core, alice, bob):
        core.add("art1", None, ["storage", "db"], visibility="shared", share_token="tok-123")
        url, share = BASE.format("art1"), {"X-CarlEgid-Share": "tok-123"}
        _ok(local.put(f"{url}/storage/item", json={"key": "tab", "value": {"open": 2}}))
        _ok(network.put(f"{url}/storage/item", headers=share, json={"key": "tab", "value": "mine"}))
        assert _ok(local.get(f"{url}/storage/item", params={"key": "tab"}))["value"] == {"open": 2}
        assert _ok(network.get(f"{url}/storage/item", params={"key": "tab"}, headers=share))["value"] == "mine"
        assert _ok(local.delete(f"{url}/storage/item", params={"key": "tab"}))["deleted"] is True
        assert _ok(network.get(f"{url}/storage", headers=share))["keys"] == ["tab"]

        written = _ok(network.put(f"{url}/db/votes/v1", headers=share, json={"data": {"choice": "tea"}}))
        assert written["updated_by"] == bob["id"] and written["version"] == 1
        assert _ok(local.patch(f"{url}/db/votes/v1", json={"data": {"n": 2}}))["data"] == {"choice": "tea", "n": 2}
        assert local.put(f"{url}/db/votes/v1", json={"data": {}, "if_version": 1}).status_code == 409
        assert _ok(local.get(f"{url}/db/votes/v9")) == {"found": False, "document": None}
        found = _ok(local.post(f"{url}/db/votes/query", json={"filters": [{"field": "choice", "value": "tea"}]}))
        assert [d["id"] for d in found["documents"]] == ["v1"]
        batch = _ok(local.post(f"{url}/db/batch", json={"operations": [
            {"op": "set", "collection": "votes", "id": "v2", "data": {"choice": "coffee"}},
            {"op": "delete", "collection": "votes", "id": "v1"}]}))
        assert batch["results"][1] == {"collection": "votes", "id": "v1", "deleted": True}
        assert [d["id"] for d in _ok(local.get(f"{url}/db/votes"))["documents"]] == ["v2"]
        assert _ok(local.get(f"{url}/db"))["collections"] == [{"name": "votes", "count": 1}]
        big = {"data": {"text": "x" * (256 * 1024)}}
        assert local.put(f"{url}/db/votes/big", json=big).status_code == 413
        assert local.post(f"{url}/db/votes/query", json={"filters": [{"field": "a' OR 1", "value": 1}]}).status_code == 400
        assert _ok(local.delete(f"{url}/db/votes/v2", params={"if_version": 1}))["deleted"] is True


def test_ask_waits_for_the_owner(isolated_settings, monkeypatch):
    monkeypatch.setattr(asking, "LIMITER", asking.AskLimiter())
    with _engine() as (local, network, alice_token, services, core, alice, bob):
        core.add("art1", None, ["ask"], visibility="shared", share_token="tok-123")
        url, share = BASE.format("art1"), {"X-CarlEgid-Share": "tok-123"}
        asked = []

        async def chat(model, messages, **kwargs):
            asked.append(messages)
            return {"content": "Tea."}

        async def known(name):
            return {"name": name}

        services.ollama.chat = chat
        monkeypatch.setattr(services.models, "get", known)
        assert local.post(f"{url}/ask", json={"question": "Who wins?"}).status_code == 403
        assert network.put(f"{url}/permissions/ask", headers=share, json={"allowed": True}).status_code == 403
        assert network.post(f"{url}/ask", headers=share, json={"question": "Who wins?"}).status_code == 403
        assert asked == []
        assert _ok(local.put(f"{url}/permissions/ask", json={"allowed": True})) == {"capability": "ask", "state": "allowed"}
        assert _ok(local.get(f"{url}/capabilities"))["ask_permission"] == "allowed"
        assert _ok(network.post(f"{url}/ask", headers=share, json={"question": "Who wins?"}))["answer"] == "Tea."
        assert len(asked) == 1 and "UNTRUSTED DATA" in asked[0][0]["content"]
        core.add("art2", None, ["db"])
        assert local.put(f"{BASE.format('art2')}/permissions/ask", json={"allowed": True}).status_code == 403
        # Settings > Artifacts: "never" refuses every artifact (its own decision is kept), owner only
        assert network.put("/api/artifact-policy", json={"ask": "never"}).status_code == 403
        assert _ok(local.get("/api/artifact-policy")) == {"ask": "ask", "connectors": "ask", "choices": ["ask", "never"]}
        assert _ok(local.put("/api/artifact-policy", json={"ask": "never"}))["ask"] == "never"
        refused = network.post(f"{url}/ask", headers=share, json={"question": "Who wins?"})
        assert refused.status_code == 403 and "Settings" in refused.text and len(asked) == 1
        assert _ok(local.get(f"{url}/capabilities"))["policy"] == {"ask": "never", "connectors": "ask"}
        assert local.post(f"{url}/connectors/call", json={"connector": "x", "operation": "y"}).status_code == 403
        _ok(local.put("/api/artifact-policy", json={"connectors": "never"}))
        never = local.post(f"{url}/connectors/call", json={"connector": "x", "operation": "y"})
        assert never.status_code == 403 and "connectors" in never.text
        assert local.put("/api/artifact-policy", json={"ask": "always"}).status_code == 400
        _ok(local.put("/api/artifact-policy", json={"ask": "ask"}))
        assert _ok(network.post(f"{url}/ask", headers=share, json={"question": "Again?"}))["answer"] == "Tea."


def test_comments_notify_the_owner_and_resolve_rules(isolated_settings):
    with _engine() as (local, network, alice_token, services, core, alice, bob):
        core.add("art1", alice["id"], ["comments"], visibility="shared", share_token="tok-123", title="Poll")
        url, share = BASE.format("art1"), {"X-CarlEgid-Share": "tok-123"}
        as_alice = {"Authorization": f"Bearer {alice_token}"}
        thread = _ok(network.post(f"{url}/comments", headers=share, json={
            "body": "The total is wrong", "anchor": {"selector": "#total"}, "to_assistant": True}))
        assert thread["anchor"] == {"selector": "#total"} and thread["comments"][0]["author_name"] == "bob"
        notices = services.scheduler.tasks.notifications(alice["id"])
        assert len(notices) == 1 and "Poll" in notices[0]["title"] and notices[0]["body"] == "The total is wrong"
        assert services.scheduler.tasks.notifications(bob["id"]) == []
        _ok(local.post(f"{url}/comments", headers=as_alice, json={"body": "Mine"}))
        mine = [t for t in _ok(network.get(f"{url}/comments", headers=share)) if t["comments"][0]["body"] == "Mine"][0]
        assert network.post(f"{url}/comments/{mine['id']}/resolve", headers=share, json={}).status_code == 403
        replied = _ok(network.post(f"{url}/comments/{mine['id']}/replies", headers=share, json={"body": "ok"}))
        assert len(replied["comments"]) == 2
        assert _ok(network.post(f"{url}/comments/{thread['id']}/resolve", headers=share, json={}))["resolved"] is True
        assert _ok(local.post(f"{url}/comments/{mine['id']}/resolve", headers=as_alice, json={}))["resolved"] is True
        assert _ok(local.get(f"{url}/comments", headers=as_alice, params={"include_resolved": False})) == []
        assert network.post(f"{url}/comments/unknown/replies", headers=share, json={"body": "x"}).status_code == 404


def test_files_and_publish(isolated_settings):
    with _engine() as (local, network, alice_token, services, core, alice, bob):
        core.add("art1", None, ["files"], visibility="shared", share_token="tok-123")
        url, share = BASE.format("art1"), {"X-CarlEgid-Share": "tok-123"}
        added = _ok(network.post(f"{url}/files", headers=share, files={"file": ("photo.png", PNG, "image/png")}))
        assert added["name"] == "photo.png" and core.assets[0]["added_by"] == bob["id"]
        refused = network.post(f"{url}/files", headers=share, files={"file": ("x.html", b"<script>", "text/html")})
        assert refused.status_code == 415
        checked = _ok(local.post(f"{url}/files/download", json={"name": "../r.html", "type": "text/html", "size": 5}))
        assert checked == {"name": "r.html", "type": "application/octet-stream", "size": 5}
        core.publish = lambda artifact, **fields: {"version": 2}
        assert _ok(local.post(f"{url}/publish", json={"files": {"design.json": "{}"}, "label": "x"})) == {"version": 2}
        seen = []                                    # the page's base version and "Keep mine" reach the core
        core.publish = lambda artifact, **fields: seen.append(fields) or {"version": 5, "merged_with": 4}
        merged = _ok(local.post(f"{url}/publish", json={"files": {"a.json": "{}"}, "base_version": 3, "force": True}))
        assert merged == {"version": 5, "merged_with": 4}
        assert seen[0]["base_version"] == 3 and seen[0]["force"] is True
        assert network.post(f"{url}/publish", headers=share, json={"files": {"design.json": "{}"}}).status_code == 403
