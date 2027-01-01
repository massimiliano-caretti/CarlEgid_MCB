"""
The workflow routes (engine/api/routes/chat/workflows.py, T26): the catalogue with the unusable files, the run page
(progress per step, outputs, failures, cost, the Markdown page), stop of a running run, resume of a failed run from
its last completed step (the context rebuilt from the run's saved facts), 409 for one that cannot resume; the owner's
only (403 from the network) and the chat's own (404).
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from engine.agents.workflows import state as run_state
from engine.agents.workflows.runner import AgentResult

WORKFLOW = """
description: two steps
steps:
  - {id: scan, agent: explorer, task: scan}
  - {id: fix, agent: coder, task: "fix ${steps.scan.output}"}
"""


@pytest.fixture()
def clients(isolated_settings, tmp_path, monkeypatch):
    from engine.main import create_app

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    folder = tmp_path / "home" / ".carlegid" / "workflows"
    folder.mkdir(parents=True)
    (folder / "two.yaml").write_text(WORKFLOW, encoding="utf-8")
    (folder / "bad.yaml").write_text("steps: 3", encoding="utf-8")
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        yield local, TestClient(app, client=("192.168.1.50", 50000)), app.state.services


def test_catalogue_run_page_and_resume(clients, monkeypatch):
    local, network, services = clients
    chat = services.conversations.create_conversation(title="Reviews")
    cid = chat["id"]
    from engine.agents.workflows.definition import parse_workflow

    digest = parse_workflow(WORKFLOW, "two").digest
    failed = run_state.RunState("workflow-1", "two", digest=digest, conversation_id=cid, status=run_state.FAILED,
                                failed_step="fix", order=["scan", "fix"], context={"model": "m"})
    failed.steps["scan"] = run_state.StepState(status=run_state.DONE, output="3 issues", attempts=1, steps=4,
                                               tool_calls=2, runs=["explorer-1"], seconds=2.5)
    failed.steps["fix"] = run_state.StepState(status=run_state.FAILED, error="model errors", attempts=1)
    run_state.save(services, failed)

    listed = local.get(f"/api/chat/{cid}/workflows")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert [w["name"] for w in body["workflows"]] == ["two"] and body["errors"][0]["path"].endswith("bad.yaml")
    assert body["runs"][0]["run_id"] == "workflow-1" and body["runs"][0]["failed_step"] == "fix"
    page = local.get(f"/api/chat/{cid}/workflows/runs/workflow-1").json()
    assert page["status"] == "failed" and page["steps"]["scan"]["output"] == "3 issues"
    assert page["cost"] == {"seconds": 2.5, "steps": 4, "tool_calls": 2, "runs": 1}
    assert "## fix: failed" in page["page"] and "Failure: model errors" in page["page"]
    assert local.get(f"/api/chat/{cid}/workflows/runs/nope").status_code == 404
    assert local.post(f"/api/chat/{cid}/workflows/runs/workflow-1/stop").json() == {"stopped": False}

    calls: list[str] = []

    def fake_agent_work(context, own):
        async def run(agent, task):
            calls.append(task)
            return AgentResult("fixed")
        return run

    from engine.agents.workflows import starter
    monkeypatch.setattr(starter, "agent_work", fake_agent_work)
    monkeypatch.setattr(starter, "unknown_agents", lambda workflow, context: [])
    resumed = local.post(f"/api/chat/{cid}/workflows/runs/workflow-1/resume")
    assert resumed.status_code == 200, resumed.text
    assert resumed.json() == {"run_id": "workflow-1"}
    for _ in range(100):
        if run_state.load(services, cid, "workflow-1").status == run_state.DONE:
            break
        time.sleep(0.02)
    assert calls == ["fix 3 issues"]                                   # scan reused, only fix ran
    again = local.post(f"/api/chat/{cid}/workflows/runs/workflow-1/resume")
    assert again.status_code == 409 and "completed" in again.json()["detail"]
    assert network.get(f"/api/chat/{cid}/workflows").status_code in (401, 403)
