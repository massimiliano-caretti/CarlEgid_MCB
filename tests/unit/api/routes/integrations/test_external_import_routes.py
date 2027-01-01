"""
The routes of the import from Claude Code / Cursor (engine/api/routes/integrations/external_import.py), with a fake
HOME: GET /api/import/external answers the preview and writes nothing; POST .../apply writes one group with the
preview's digest and answers the new preview; a stale digest is refused (409); an imported connector is enabled by
POST .../mcp/{name}/enable (404 for anything else); a signed-in network user gets 403 on every one of them.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.unit.integrations.test_external_import import fake_home


@pytest.fixture()
def api(isolated_settings, tmp_path, monkeypatch):
    from engine.main import create_app

    monkeypatch.delenv("CARLEGID_LOCAL_CONFIG", raising=False)
    monkeypatch.setenv("HOME", str(fake_home(tmp_path / "home")))
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        yield client


def test_preview_then_confirmed_group_then_enable(api, tmp_path):
    preview = api.get("/api/import/external")
    assert preview.status_code == 200, preview.text
    groups = {group["id"]: group for group in preview.json()["groups"]}
    assert not (tmp_path / "settings.local.yaml").exists()
    stale = api.post("/api/import/external/apply", json={"group": "mcp", "digest": "0" * 64})
    assert stale.status_code == 409
    done = api.post("/api/import/external/apply", json={"group": "mcp", "digest": groups["mcp"]["digest"]})
    assert done.status_code == 200, done.text
    assert done.json()["written"] == ["github", "docs"]
    after = {group["id"]: group for group in done.json()["preview"]["groups"]}
    assert after["mcp"]["action"] == "shown" and after["mcp"]["items"][0]["enable"] is True
    services = api.app.state.services
    assert services.mcp_config.load()["github"]["enabled"] is False
    enabled = api.post("/api/import/external/mcp/github/enable")
    assert enabled.status_code == 200 and enabled.json() == {"name": "github", "enabled": True}
    assert services.mcp_config.load()["github"]["enabled"] is True
    assert api.post("/api/import/external/mcp/github/enable").status_code == 404
    rules = api.post("/api/import/external/apply", json={"group": "permissions",
                                                        "digest": groups["permissions"]["digest"]})
    assert rules.status_code == 200 and (tmp_path / "settings.local.yaml").exists()


def test_network_users_are_refused_everywhere(isolated_settings, tmp_path, monkeypatch):
    from engine.main import create_app

    monkeypatch.setenv("HOME", str(fake_home(tmp_path / "home")))
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "boss", "password": "secret1234-test-passphrase"})
        member = local.post("/api/auth/register", json={"username": "member", "password": "secret1234-test-passphrase"}).json()
    headers = {"Authorization": f"Bearer {member['token']}"}
    with TestClient(create_app(), client=("192.168.1.50", 50000)) as lan:
        for method, path, body in (("get", "/api/import/external", None),
                                   ("post", "/api/import/external/apply", {"group": "mcp", "digest": "x"}),
                                   ("post", "/api/import/external/mcp/github/enable", None),
                                   ("get", "/api/import/external/history", None),
                                   ("post", "/api/import/external/history/apply",
                                    {"sessions": [{"id": "claude_code:a1", "digest": "x"}]})):
            answer = getattr(lan, method)(path, headers=headers, **({"json": body} if body is not None else {}))
            assert answer.status_code == 403, (path, answer.text)
    assert not (tmp_path / "settings.local.yaml").exists()


def test_history_listing_then_chosen_import(isolated_settings, tmp_path, monkeypatch):
    from engine.main import create_app
    from tests.unit.integrations.test_external_history import SESSION, history_home

    monkeypatch.setenv("HOME", str(history_home(tmp_path / "home")))
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as api:
        listing = api.get("/api/import/external/history")
        assert listing.status_code == 200, listing.text
        sessions = {item["id"]: item for item in listing.json()["sessions"]}
        chosen = sessions[f"claude_code:{SESSION}"]
        assert chosen["messages"] == 6 and chosen["conversation_id"] == ""
        assert api.post("/api/import/external/history/apply", json={"sessions": []}).status_code == 400
        done = api.post("/api/import/external/history/apply",
                        json={"sessions": [{"id": chosen["id"], "digest": chosen["digest"]}]})
        assert done.status_code == 200, done.text
        imported = done.json()["imported"]
        assert [item["id"] for item in imported] == [chosen["id"]] and done.json()["skipped"] == []
        after = {item["id"]: item for item in done.json()["history"]["sessions"]}
        assert after[chosen["id"]]["conversation_id"] == imported[0]["conversation_id"]
        assert all(item["conversation_id"] == "" for key, item in after.items() if key != chosen["id"])
        chat = api.app.state.services.conversations.get_conversation(imported[0]["conversation_id"])
        assert chat["title"] == "Listing the project files"
        again = api.post("/api/import/external/history/apply",
                         json={"sessions": [{"id": chosen["id"], "digest": chosen["digest"]}]})
        assert again.json()["imported"] == [] and len(again.json()["skipped"]) == 1
