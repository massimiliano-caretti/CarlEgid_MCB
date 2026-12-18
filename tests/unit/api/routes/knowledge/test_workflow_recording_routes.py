"""
/api/workflow-recording (engine/api/routes/knowledge/workflow_recording.py): the owner starts and stops the recording
of his chat (state in between), a stop with nothing recorded proposes nothing, a recorded request becomes a pending
proposal of a SKILL.md (nothing written); network users get 403, an unknown chat 404.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def clients(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        token = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
        yield local, TestClient(app, client=("192.168.1.50", 50000)), {"Authorization": f"Bearer {token}"}, \
            app.state.services


def test_start_stop_and_propose(clients):
    local, network, mario, services = clients
    chat = services.conversations.create_conversation(title="Recorded")
    base = f"/api/workflow-recording/{chat['id']}"
    assert local.get(base).json() == {"recording": False, "started_at": None}
    started = local.post(f"{base}/start").json()
    assert started["recording"] is True and started["started_at"]
    assert local.get(base).json()["recording"] is True
    assert local.post(f"{base}/stop", json={}).json() == {"recording": False, "proposal": None}
    assert local.post(f"{base}/stop", json={}).json() == {"recording": False, "proposal": None}      # not running
    local.post(f"{base}/start")
    services.conversations.add_message(chat["id"], "user", "Rename the helper in utils.py")
    services.conversations.add_message(chat["id"], "assistant", "Done.")
    result = local.post(f"{base}/stop", json={"terminal_commands": ["pytest -q"]})
    assert result.status_code == 200, result.text
    proposal = result.json()["proposal"]
    assert proposal["kind"] == "recorded_skill" and proposal["status"] == "pending"
    assert proposal["steps"] == ["Ask: Rename the helper in utils.py", "In the terminal: `pytest -q`"]
    assert "skill_md" in proposal and "new_content" not in proposal
    assert network.post(f"{base}/start", headers=mario).status_code == 403
    assert local.get("/api/workflow-recording/00000000000000000000000000000000").status_code == 404
