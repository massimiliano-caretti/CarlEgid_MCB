"""
Settings > Plugins routes (engine/api/routes/integrations/plugins.py): preview -> install with the digest (a wrong one
or an expired preview refused), the plugin's command in the chat's "/" menu, the hooks group approved and turned off,
disable, update preview, uninstall; a git URL or an https marketplace is never downloaded without confirmed = true;
a signed-in network user gets 403 on every route.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.unit.integrations.test_plugin_format import make_plugin
from tests.unit.integrations.test_plugin_install import HOOKS


@pytest.fixture()
def api(isolated_settings, tmp_path, monkeypatch):
    from engine.main import create_app

    monkeypatch.setattr(Path, "home", lambda: tmp_path / "nohome")
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        yield client


def test_preview_install_approve_disable_and_uninstall(api, tmp_path):
    source = make_plugin(tmp_path / "src", hooks=HOOKS)
    assert api.get("/api/plugins").json() == {"plugins": []}
    answer = api.post("/api/plugins/preview", json={"kind": "folder", "location": str(source)})
    assert answer.status_code == 200, answer.text
    preview = answer.json()
    assert preview["preview"]["name"] == "tools" and [h["command"] for h in preview["preview"]["hooks"]] == [
        "${CLAUDE_PLUGIN_ROOT}/context.sh", "echo checked"]
    assert api.get("/api/plugins").json() == {"plugins": []}            # nothing installed by a preview
    wrong = api.post("/api/plugins/install", json={"preview_id": preview["preview_id"], "digest": "x"})
    assert wrong.status_code == 409
    expired = api.post("/api/plugins/install", json={"preview_id": preview["preview_id"],
                                                     "digest": preview["preview"]["digest"]})
    assert expired.status_code == 404                                    # single use, even after a refusal
    preview = api.post("/api/plugins/preview", json={"kind": "folder", "location": str(source)}).json()
    done = api.post("/api/plugins/install", json={"preview_id": preview["preview_id"],
                                                  "digest": preview["preview"]["digest"]})
    assert done.status_code == 200, done.text
    (row,) = done.json()["plugins"]
    assert (row["status"], row["enabled"], row["hooks_approved"], row["mcp_approved"]) == ("active", True, False, False)
    chat = api.post("/api/conversations", json={}).json()
    menu = api.get(f"/api/conversations/{chat['id']}/commands").json()
    assert ("tools:review", "command") in [(c["name"], c["kind"]) for c in menu["commands"]]
    assert ("tools:notes", "skill") in [(c["name"], c["kind"]) for c in menu["commands"]]
    approved = api.post("/api/plugins/tools/consent", json={"group": "hooks", "digest": row["digest"], "approved": True})
    assert approved.status_code == 200 and approved.json()["plugins"][0]["hooks_approved"] is True
    assert api.post("/api/plugins/tools/consent", json={"group": "other", "digest": row["digest"],
                                                         "approved": True}).status_code == 409
    off = api.post("/api/plugins/tools/consent", json={"group": "hooks", "digest": "", "approved": False})
    assert off.json()["plugins"][0]["hooks_approved"] is False
    disabled = api.post("/api/plugins/tools/enabled", json={"enabled": False})
    assert disabled.json()["plugins"][0]["status"] == "disabled"
    menu = api.get(f"/api/conversations/{chat['id']}/commands").json()
    assert "tools:review" not in [c["name"] for c in menu["commands"]]
    update = api.post("/api/plugins/tools/update", json={})
    assert update.status_code == 200 and update.json()["preview"]["installed"]["same"] is True
    removed = api.delete("/api/plugins/tools")
    assert removed.status_code == 200 and removed.json() == {"plugins": []}
    assert api.delete("/api/plugins/tools").status_code == 404


def test_downloads_need_the_owners_confirmation(api, tmp_path):
    for path, body in (("/api/plugins/preview", {"kind": "git", "location": "https://git.example.org/p.git"}),
                       ("/api/plugins/preview", {"kind": "marketplace", "location": "https://git.example.org/m.git",
                                                 "entry": "p"}),
                       ("/api/plugins/marketplace", {"location": "https://git.example.org/m.git"})):
        answer = api.post(path, json=body)
        assert answer.status_code == 409 and "Confirm downloading" in answer.json()["detail"], path
    refused = api.post("/api/plugins/preview", json={"kind": "git", "location": "http://x.example.org/p.git",
                                                     "confirmed": True})
    assert refused.status_code == 400
    assert api.post("/api/plugins/preview", json={"kind": "folder", "location": str(tmp_path / "none")}).status_code == 400


def test_network_users_are_refused(isolated_settings, tmp_path):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "boss", "password": "secret1234-test-passphrase"})
        member = local.post("/api/auth/register", json={"username": "member", "password": "secret1234-test-passphrase"}).json()
    headers = {"Authorization": f"Bearer {member['token']}"}
    with TestClient(create_app(), client=("192.168.1.50", 50000)) as lan:
        for method, path, body in (
                ("get", "/api/plugins", None),
                ("post", "/api/plugins/preview", {"kind": "folder", "location": str(tmp_path)}),
                ("post", "/api/plugins/marketplace", {"location": str(tmp_path)}),
                ("post", "/api/plugins/install", {"preview_id": "x", "digest": "y"}),
                ("post", "/api/plugins/tools/enabled", {"enabled": True}),
                ("post", "/api/plugins/tools/consent", {"group": "hooks", "digest": "y", "approved": True}),
                ("post", "/api/plugins/tools/update", {"confirmed": True}),
                ("delete", "/api/plugins/tools", None)):
            answer = getattr(lan, method)(path, headers=headers, **({"json": body} if body is not None else {}))
            assert answer.status_code == 403, (path, answer.text)
