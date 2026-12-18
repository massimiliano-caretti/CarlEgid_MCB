"""
Tests of the HTTP APIs (full engine in memory with temporary data).
They check accounts and isolation, protection from malicious paths, export,
scheduled tasks, documents, active files in a sandbox.
"""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:     # requests from this computer
        yield test_client


def register(client, username="mario", password="segreta123-test-passphrase"):
    response = client.post("/api/auth/register", json={"username": username, "password": password, "display_name": "Mario"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_health_and_config(client):
    assert client.get("/api/health").json()["engine"] == "ok"
    config = client.get("/api/config").json()
    assert config["assistant_name"] == "CarlEgid" and config["person"] is None   # signed out: the framework (2026-11-06)


def test_accounts_and_isolation(client):
    headers = register(client)
    assert client.get("/api/auth/me", headers=headers).json()["user"]["username"] == "mario"
    assert client.post("/api/auth/register", json={"username": "MARIO", "password": "altra1234-test-passphrase"}).status_code == 400
    assert client.post("/api/auth/login", json={"username": "mario", "password": "sbagliata"}).status_code == 401
    assert client.post("/api/auth/register", json={"username": "x", "password": "123"}).status_code == 400

    chat = client.post("/api/conversations", json={}, headers=headers).json()
    assert client.get(f"/api/conversations/{chat['id']}", headers=headers).status_code == 200
    assert client.get(f"/api/conversations/{chat['id']}").status_code == 404                    # guest
    assert client.delete(f"/api/conversations/{chat['id']}").status_code == 404
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer falso"}).json()["user"] is None


def test_malicious_identifiers_are_rejected(client, isolated_settings):
    assert client.delete("/api/conversations/%2E%2E").status_code == 404
    assert client.post("/api/chat", json={"conversation_id": "..", "message": "ciao"}).status_code == 404
    assert client.get("/api/files/by-path", params={"path": "/etc/passwd"}).status_code == 404
    assert isolated_settings.paths.data_dir.exists()


def test_export_and_html_sandbox_header(client):
    chat = client.post("/api/conversations", json={}).json()
    upload = client.post("/api/files/upload", data={"conversation_id": chat["id"]},
                         files={"file": ("pagina.html", b"<script>alert(1)</script>", "text/html")}).json()
    response = client.get(f"/api/files/{upload['id']}")
    # HTML previews are sandboxed and, by default, without network access (interface.html_preview_network off)
    from engine.api.routes.files.files import OFFLINE_SANDBOX_CSP
    csp = response.headers["content-security-policy"]
    assert csp == OFFLINE_SANDBOX_CSP and csp.startswith("sandbox") and "default-src 'none'" in csp
    exported = client.get(f"/api/conversations/{chat['id']}/export?format=md")
    assert exported.status_code == 200 and exported.text.startswith("# ")


def test_tasks_api(client):
    at = (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    task = client.post("/api/tasks", json={"title": "Chiama Marco", "kind": "reminder", "prompt": "telefono",
                                           "schedule_type": "once", "schedule": {"at": at}})
    assert task.status_code == 200
    assert client.post("/api/tasks", json={"title": "x", "schedule_type": "once", "schedule": {"at": "2020-01-01T10:00"}}).status_code == 400
    assert [t["title"] for t in client.get("/api/tasks").json()] == ["Chiama Marco"]
    assert client.get("/api/tasks", headers=register(client, "luca")).json() == []


def test_knowledge_rejects_missing_folder(client):
    assert client.post("/api/knowledge/sources", json={"path": "/cartella/che/non/esiste"}).status_code == 400


def test_projects_api(client):
    project = client.post("/api/projects", json={"name": "Tesi", "instructions": "Stile accademico"}).json()
    chat = client.post("/api/conversations", json={"project_id": project["id"]}).json()
    assert chat["project_id"] == project["id"]
    assert client.post("/api/conversations", json={"project_id": "inesistente"}).status_code == 404
    assert client.delete(f"/api/projects/{project['id']}").json()["deleted"] is True


def test_a_user_chooses_his_gender_and_can_change_it(client):
    """The owner, 2026-11-06: masculine, feminine or neutral at sign-up, the colour of his circle."""
    made = client.post("/api/auth/register", json={"username": "gino", "password": "segreta123-test-passphrase", "gender": "masculine"})
    assert made.status_code == 200 and made.json()["user"]["gender"] == "masculine"
    headers = {"Authorization": f"Bearer {made.json()['token']}"}
    assert client.patch("/api/auth/me", headers=headers, json={"gender": "neutral"}).json()["user"]["gender"] == "neutral"
    refused = client.post("/api/auth/register", json={"username": "lia", "password": "segreta123-test-passphrase", "gender": "robot"})
    assert refused.status_code == 400
    before = client.post("/api/auth/register", json={"username": "old", "password": "segreta123-test-passphrase"})
    assert before.status_code == 200 and before.json()["user"]["gender"] == ""      # an account of before: none yet


