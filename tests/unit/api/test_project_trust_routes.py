"""
D4 (2026-11-14): the owner lists, changes and forgets the per-project trust answers from the interface ("/trust"),
no longer only by editing project_trust.json. Through the real engine under the response-contract guard; a network
client is refused.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from engine.coding.workspace import project_trust
from engine.core.settings import get_settings
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


def test_the_owner_changes_and_forgets_an_answer(isolated_settings, tmp_path):
    project = tmp_path / "downloaded-project"
    project.mkdir()
    with _client() as client:
        assert _ok(client.get("/api/project-trust"))["projects"] == []
        project_trust.store_for(get_settings()).set(project, False, "dialog")
        listed = _ok(client.get("/api/project-trust"))
        root = listed["projects"][0]["root"]
        assert listed["projects"][0]["allowed"] is False and listed["mode"]
        changed = _ok(client.post("/api/project-trust", json={"root": root, "allowed": True}))
        assert changed["projects"][0]["allowed"] is True
        assert project_trust.store_for(get_settings()).get(project) is True
        assert client.post("/api/project-trust", json={"root": "/never/answered", "allowed": True}).status_code == 404
        assert _ok(client.post("/api/project-trust/forget", json={"root": root}))["projects"] == []
        assert project_trust.store_for(get_settings()).get(project) is None      # the next use asks again


def test_a_network_client_is_refused(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("192.168.1.50", 50000)) as client:
        assert client.get("/api/project-trust").status_code in (401, 403)
