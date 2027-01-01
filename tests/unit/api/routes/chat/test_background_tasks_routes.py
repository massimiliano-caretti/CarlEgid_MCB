"""
GET /api/chat/{id}/background-tasks and POST .../{task}/stop (engine/api/routes/chat/background.py, T17): the chat's
background tasks with their state, a stop through the task's own stop (which never wakes the chat), and only for the
chat's own user (404 for another user's chat, as every chat route).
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


def test_list_and_stop(clients):
    local, network, mario, services = clients
    chat = services.conversations.create_conversation(title="Builds")
    stopped = []

    async def stop():
        stopped.append(True)
        return True

    registry = services.background_tasks
    done = registry.register(chat["id"], "shell", "lint", command="ruff check", output_path="/tmp/lint.log")
    registry.finish(done, 0)
    running = registry.register(chat["id"], "shell", "server", command="npm run dev", stop=stop)
    listed = local.get(f"/api/chat/{chat['id']}/background-tasks")
    assert listed.status_code == 200, listed.text
    tasks = listed.json()["tasks"]
    assert [(t["label"], t["status"], t["exit_code"]) for t in tasks] == [("lint", "exited", 0), ("server", "running", None)]
    assert tasks[0]["output_path"] == "/tmp/lint.log" and tasks[1]["command"] == "npm run dev"
    answer = local.post(f"/api/chat/{chat['id']}/background-tasks/{running.id}/stop")
    assert answer.status_code == 200 and answer.json()["stopped"] is True and answer.json()["task"]["status"] == "stopped"
    assert stopped == [True] and [t.label for t in registry.unnoticed(chat["id"])] == ["lint"]   # never the stopped one
    again = local.post(f"/api/chat/{chat['id']}/background-tasks/{running.id}/stop").json()
    assert again["stopped"] is False
    assert local.post(f"/api/chat/{chat['id']}/background-tasks/nope/stop").status_code == 404
    # another user's chat: not found, nothing listed or stopped
    assert network.get(f"/api/chat/{chat['id']}/background-tasks", headers=mario).status_code == 404
    assert network.post(f"/api/chat/{chat['id']}/background-tasks/{done.id}/stop", headers=mario).status_code == 404


def test_a_watch_is_listed_and_stopped_like_the_other_tasks(clients, tmp_path):
    import re

    from engine.agents.runs.background_registry import KIND_WATCH
    from engine.agents.runs.output_watch import OutputWatch

    local, _, _, services = clients
    chat = services.conversations.create_conversation(title="Watched")
    log = tmp_path / "app.log"
    log.write_text("")
    watch = OutputWatch("watch:app.log", log, on=re.compile("error"))
    watch._pending["error: pending"] = 1                    # matched, not told yet

    async def stop():
        watch.stop()
        return True

    task = services.background_tasks.register(chat["id"], KIND_WATCH, watch.label, command=watch.describe(),
                                              output_path=log, notify_on_exit=False, stop=stop, events=watch)
    listed = local.get(f"/api/chat/{chat['id']}/background-tasks").json()["tasks"]
    assert [(t["kind"], t["label"], t["status"], t["command"]) for t in listed] == \
        [("watch", "watch:app.log", "running", "on /error/")]
    answer = local.post(f"/api/chat/{chat['id']}/background-tasks/{task.id}/stop").json()
    assert answer["stopped"] is True and answer["task"]["status"] == "stopped"
    assert watch.stopped and services.background_tasks.with_events(chat["id"]) == []   # never told after a stop
