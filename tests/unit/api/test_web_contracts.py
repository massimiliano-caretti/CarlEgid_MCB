"""
The typed routes only the web interface calls (AR-13, wave 2) that the other tests do not reach: called through the
real engine under the response-contract guard (tests/support/response_contract_guard.py), so a model that would
change an answer, or an answer its model rejects, fails the test at teardown.
"""

from __future__ import annotations

import time

from fastapi.testclient import TestClient


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


def test_documents_routes_answer_unchanged(isolated_settings, tmp_path):
    """On an index with a fake embedding model (tests/unit/knowledge/test_document_rag.py): real hits and chunks."""
    from engine.main import create_app
    from tests.unit.knowledge.test_document_rag import build_corpus, make_index

    folder = tmp_path / "docs"
    build_corpus(folder)
    index, _, _ = make_index(tmp_path)
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        client.app.state.services.knowledge = index
        source = _ok(client.post("/api/knowledge/sources", json={"path": str(folder)}))
        assert _ok(client.post(f"/api/knowledge/sources/{source['id']}/reindex")) == {"ok": True}
        deadline = time.monotonic() + 30                  # indexed by the engine's own background job
        while _ok(client.get("/api/knowledge/sources"))[0]["status"] != "ready" and time.monotonic() < deadline:
            time.sleep(0.05)
        assert _ok(client.get("/api/knowledge/search", params={"q": "INV-2024-0042"}))[0]["path"].endswith("ledger.txt")
        assert _ok(client.get(f"/api/knowledge/sources/{source['id']}/report"))["files"]
        ledger = str((folder / "admin" / "ledger.txt").resolve())
        assert _ok(client.get("/api/knowledge/inspect", params={"source_id": source["id"], "path": ledger}))["chunks"]
        assert _ok(client.post("/api/knowledge/query-test", json={"query": "invoice INV-2024-0042"}))["hits"]
        collection = _ok(client.post("/api/knowledge/collections", json={"name": "Work"}))
        assert _ok(client.put(f"/api/knowledge/collections/{collection['id']}/sources",
                              json={"source_ids": [source["id"]]}))["source_ids"] == [source["id"]]
        assert "scanned_files" in _ok(client.get(f"/api/knowledge/collections/{collection['id']}/share-check"))
        assert _ok(client.get("/api/knowledge/status"))["formats"]
        assert _ok(client.delete(f"/api/knowledge/sources/{source['id']}")) == {"deleted": True}


def test_memory_and_profile_routes_answer_unchanged(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        assert _ok(client.put("/api/instructions", json={"text": "Be brief"}))["text"] == "Be brief"
        assert _ok(client.get("/api/instructions"))["text"] == "Be brief"
        chat = _ok(client.post("/api/conversations", json={}))["id"]
        assert _ok(client.put(f"/api/conversations/{chat}/working-memory", json={"content": "step 1"}))["content"]
        assert _ok(client.get("/api/skills")) == []
        assert _ok(client.delete("/api/skills/missing")) == {"deleted": False}
        profiles = _ok(client.get("/api/profiles"))
        assert any(profile["builtin"] for profile in profiles)
        saved = _ok(client.post("/api/profiles", json={"label": "Tester", "options": {"temperature": 0.3}}))
        assert _ok(client.delete(f"/api/profiles/{saved['id']}")) == {"deleted": True}
        item = _ok(client.post("/api/user-actions", json={"title": "Install the tool", "command": "sudo apt install jq"}))
        assert _ok(client.get(f"/api/user-actions/{item['id']}"))["id"] == item["id"]


def test_activity_and_permission_routes_answer_unchanged(isolated_settings, tmp_path):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        assert isinstance(_ok(client.get("/api/jobs")), list)
        assert _ok(client.post("/api/notifications/read", json={})) == {"ok": True}
        assert _ok(client.delete("/api/tasks/missing")) == {"deleted": False}
        assert isinstance(_ok(client.get("/api/audit")), list)
        assert "enabled" in _ok(client.get("/api/backups/encryption"))
        # Not POST /api/backups: the start's own backup may still be writing (two in the same second collide)
        (client.app.state.services.backups.backup_dir / "carlegid_20260101_000000.zip").write_bytes(b"PK")
        assert "carlegid_20260101_000000.zip" in {entry["name"] for entry in _ok(client.get("/api/backups"))}
        rules = _ok(client.get("/api/permission-rules"))
        assert rules["actions"] and rules["scopes"]
        rule = _ok(client.post("/api/permission-rules", json={"action": "deny", "path": str(tmp_path)}))
        assert _ok(client.delete(f"/api/permission-rules/{rule['id']}")) == {"ok": True}
        assert "sandbox" in _ok(client.get("/api/permission-rules/grants"))
        project = _ok(client.post("/api/projects", json={"name": "P"}))["id"]
        assert _ok(client.post("/api/permission-rules/project-network",
                               json={"project_id": project, "enabled": False})) == {"project_network": False}
        assert "project_network" in _ok(client.get("/api/permission-rules/grants", params={"project_id": project}))
