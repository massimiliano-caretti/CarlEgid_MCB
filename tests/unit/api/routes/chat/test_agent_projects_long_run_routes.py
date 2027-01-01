"""
A63-01 through /api/projects/agents: a long run is created only with agent.project_long_runs on (off: refused, and
every answer as before), shows its progress (state, deadline, checkpoint, evidence kept, pending decisions), pauses
with the board's Stop, resumes with Run in the same window (the same deadline) and is cancelled with /cancel, which an
ordinary project refuses. Fake roles that wait until they are stopped: no model, no GPU.
"""

from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from engine.agents.projects import runtime, workers
from tests.unit.api.routes.chat.test_agent_projects_routes import PLAN, FakeWorkers

ISOLATED = [{**PLAN[0], "side_effects": False}, PLAN[1]]       # no folder: the write is told it acts in its copy


class Waiting(FakeWorkers):
    """The write task works until it is stopped (a pause, a cancel)."""

    def __init__(self):
        super().__init__()
        self.cancelled = 0

    async def __call__(self, brief, run):
        self.calls.append(run.task.id)
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        return await super().__call__(brief, run)


@pytest.fixture()
def client(isolated_settings, monkeypatch):
    from engine.main import create_app

    fake = Waiting()
    monkeypatch.setattr(workers, "executor_for", lambda services, project: fake)
    monkeypatch.setattr(runtime, "batch_room", lambda services, runner, model: None)
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as local:
        yield local, isolated_settings, fake


def until(client, url, check, seconds=10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        view = client.get(url).json()
        if check(view):
            return view
        time.sleep(0.05)
    raise AssertionError(f"never reached: {client.get(url).json()}")


def test_off_a_long_run_is_refused_and_the_answers_are_as_before(client):
    local, settings, _ = client
    assert settings.agent.project_long_runs is False
    refused = local.post("/api/projects/agents", json={"goal": "Long", "plan": PLAN, "long_run": True})
    assert refused.status_code == 400 and "Long runs are off" in refused.json()["detail"]
    project = local.post("/api/projects/agents", json={"goal": "Short", "plan": PLAN}).json()
    assert "long_run" not in project and "long_runs" not in local.get("/api/projects/agents").json()
    assert local.post(f"/api/projects/agents/{project['id']}/cancel").status_code == 409
    assert local.post("/api/projects/agents", json={"goal": "x", "long_run_hours": 25}).status_code == 422


def test_a_long_run_pauses_resumes_in_its_window_and_is_cancelled(client):
    local, settings, fake = client
    settings.agent.project_long_runs = True
    listed = local.get("/api/projects/agents").json()
    assert listed["long_runs"] == {"enabled": True, "default_hours": 4.0, "max_hours": 24.0}
    created = local.post("/api/projects/agents", json={"goal": "Keep going", "plan": ISOLATED, "long_run": True,
                                                        "long_run_hours": 2, "run": True})
    assert created.status_code == 200, created.text
    base = f"/api/projects/agents/{created.json()['id']}"
    running = until(local, base, lambda view: view["tasks"][0]["status"] == "running")
    assert running["long_run"]["state"] == "active" and running["long_run"]["hours"] == 2.0
    assert 0 < running["long_run"]["seconds_left"] <= 7200 and running["long_run"]["next"] == ["check"]
    deadline = running["long_run"]["deadline_at"]
    paused = local.post(f"{base}/stop").json()
    assert paused["long_run"]["state"] == "paused" and paused["status"] == "stopped"
    assert paused["tasks"][0]["status"] == "stopped" and paused["running"] is False and fake.cancelled == 1
    assert local.post(f"{base}/run").status_code == 200
    resumed = until(local, base, lambda view: view["tasks"][0]["status"] == "running")
    assert resumed["long_run"]["state"] == "active" and resumed["long_run"]["deadline_at"] == deadline
    cancelled = local.post(f"{base}/cancel").json()
    assert cancelled["long_run"]["state"] == "cancelled" and cancelled["running"] is False
    assert cancelled["note"] == "cancelled by the user" and fake.cancelled == 2
    assert {"long run", "pause", "cancel"} <= {item["kind"] for item in cancelled["decisions"]}
    assert fake.calls == ["write", "write"], "the check task ran although the write never finished"
