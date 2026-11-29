"""
FEAT-7 through the real engine: the version history is off by default (nothing written, an empty history, a restore
refused); the owner turns it on (every automation written once, the switch kept in settings.local.yaml); then every
create, edit, pause and delete is a commit, an older version is restored through the normal edit, a bad commit id is
a 400, another account never sees the history, and the switch and the push are the owner's.
"""

from __future__ import annotations

import shutil

import pytest
from fastapi.testclient import TestClient

from tests.unit.assistant.scheduler.test_automations import LOCAL, app, automation_body, register  # noqa: F401

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def test_history_off_then_on(app, tmp_path, monkeypatch):  # noqa: F811
    local = tmp_path / "settings.local.yaml"
    monkeypatch.setattr("engine.api.routes.system.invites._settings_file", lambda: local)
    client = TestClient(app, client=LOCAL)
    first = client.post("/api/automations", json=automation_body()).json()
    assert client.get(f"/api/automations/{first['id']}/history").json() == {"enabled": False, "owner": True,
                                                                           "versions": []}
    assert client.post(f"/api/automations/{first['id']}/restore", json={"sha": "0" * 40}).status_code == 409
    services = app.state.services
    assert not (services.settings.paths.data_dir / "automations_git").exists()

    state = client.put("/api/automations/git", json={"enabled": True}).json()
    assert state["enabled"] and state["recorded"] == 1 and state["remote"] is False
    assert "automation_git" in local.read_text() and "enabled: true" in local.read_text()
    edited = client.put(f"/api/automations/{first['id']}", json=automation_body(
        name="Weather digest", skill_text="# Weather\n\nGoal: forecast for two cities")).json()
    assert edited["title"] == "Weather digest"
    assert client.patch(f"/api/tasks/{first['id']}", json={"enabled": False}).status_code == 200
    versions = client.get(f"/api/automations/{first['id']}/history").json()["versions"]
    assert [v["message"].split(":")[0] for v in versions] == ["pause", "edit", "snapshot"]
    assert versions[-1]["author"] == "owner"

    restored = client.post(f"/api/automations/{first['id']}/restore", json={"sha": versions[-1]["sha"]})
    assert restored.status_code == 200, restored.text
    skill = client.get(f"/api/automations/{first['id']}").json()["skill"]
    assert "two cities" not in skill["code"]
    assert client.get(f"/api/automations/{first['id']}/history").json()["versions"][0]["message"].startswith("restore")
    assert client.post(f"/api/automations/{first['id']}/restore", json={"sha": "HEAD"}).status_code == 400
    assert client.post("/api/automations/git/push").status_code == 400                  # no remote set

    second = client.post("/api/automations", json=automation_body(name="Second")).json()
    assert client.delete(f"/api/automations/{second['id']}").json()["deleted"]


def test_another_account_never_sees_it(app):  # noqa: F811
    client = TestClient(app, client=("192.168.1.20", 50000))
    owner = TestClient(app, client=LOCAL)
    task = owner.post("/api/automations", json=automation_body()).json()
    _, headers = register(client, "anna")
    assert client.get(f"/api/automations/{task['id']}/history", headers=headers).status_code == 404
    assert client.put("/api/automations/git", json={"enabled": True}, headers=headers).status_code in (401, 403)
    assert client.post("/api/automations/git/push", headers=headers).status_code in (401, 403)
