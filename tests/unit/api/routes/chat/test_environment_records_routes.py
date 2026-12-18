"""
PC-8.11, the environment record routes (engine/api/routes/chat/environment_records.py): an unknown record is 404;
a stored one comes back with its summary and whether this computer still offers it; running it again needs the
explicit confirmation (400), is refused with the reasons when the environment changed (409) and otherwise answers
with the results; a network user is refused (owner only).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from engine.coding.verification import environment_record as records
from engine.coding.verification import environment_rerun as rerunning

RECORD = {"id": "rec1", "project": "", "sandbox": {"kind": "bubblewrap", "available": True}, "tree": "git:1",
          "python": {"path": "/usr/bin/python3", "version": "3.12.3"}, "managers": ["uv (uv.lock)"],
          "commands": [{"argv": ["pytest", "-q"], "command": "pytest -q", "source": "final"}]}


@pytest.fixture()
def clients(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        yield local, TestClient(app, client=("192.168.1.50", 50000)), app.state.services


def test_read_and_run_again(clients, tmp_path, monkeypatch):
    local, network, services = clients
    chat = services.conversations.create_conversation(title="Env")
    base = f"/api/chat/{chat['id']}/environment-records"
    assert local.get(f"{base}/missing").status_code == 404
    records.save(services.settings.paths.data_dir, {**RECORD, "project": str(tmp_path)})
    reasons: list[str] = []
    monkeypatch.setattr(rerunning, "availability", lambda record, settings: list(reasons))
    shown = local.get(f"{base}/rec1").json()
    assert shown["available"] is True and shown["reasons"] == [] and "Python 3.12.3" in shown["summary"]
    assert local.post(f"{base}/rec1/rerun", json={}).status_code == 400              # no confirmation
    reasons.append("uv.lock changed since the check")
    refused = local.post(f"{base}/rec1/rerun", json={"confirm": True})
    assert refused.status_code == 409 and "uv.lock" in refused.text
    reasons.clear()

    async def fake_rerun(record, context):
        assert context.project_root == tmp_path and context.conversation_id == chat["id"]
        return {"record_id": record["id"], "ok": True, "results": [{"command": "pytest -q", "exit_code": 0}],
                "same_files": True, "seconds": 0.5, "environment": records.summary(record)}

    monkeypatch.setattr(rerunning, "rerun", fake_rerun)
    done = local.post(f"{base}/rec1/rerun", json={"confirm": True})
    assert done.status_code == 200 and done.json()["ok"] is True
    assert network.get(f"{base}/rec1").status_code in (401, 403)
