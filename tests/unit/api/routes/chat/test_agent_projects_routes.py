"""
/api/projects/agents (engine/api/routes/chat/agent_projects.py, PC-7.1): a project is its account's only (another
account gets a 404, a network account cannot run one), it runs in the background of the engine with fake roles (no
model), its tasks and decisions survive in the database, and its integrated patch reaches the folder ONLY on the
user's confirmed decision.
"""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from engine.agents.projects import runtime, workers
from engine.agents.projects.handoff import RESULT_FENCE
from engine.agents.projects.roles import Execution
from engine.coding.workspace.worktrees import FileChange

DONE_BLOCK = "```" + RESULT_FENCE + "\n" + json.dumps({"status": "done", "summary": "written",
                                                      "evidence": [{"kind": "test", "text": "2 passed"}]}) + "\n```"
PLAN = [{"id": "write", "title": "Write hello.txt", "role": "implementer", "files": ["hello.txt"]},
        {"id": "check", "title": "Check it", "role": "tester", "needs": ["write"]}]


class FakeWorkers:
    """The executor the route's coordinator gets instead of real sub-agents."""

    def __init__(self):
        self.context = type("Context", (), {"model_name": "fake-model"})()
        self.calls: list[str] = []
        self.checked: list[str] = []
        self.passing = True
        self.services = None

    def known(self, name):
        return False

    async def __call__(self, brief, run):
        self.calls.append(run.task.id)
        changes = [FileChange("hello.txt", None, "hello\n", "")] if run.task.id == "write" else []
        return Execution(text=DONE_BLOCK, tokens=42, changes=changes)

    def verify_patch(self, project, tasks):
        """The integration checks with a fake test run: it passes when the scratch tree holds hello.txt."""
        from engine.agents.projects import checks

        async def tests(worktree, target):
            present = (worktree.path / "hello.txt").exists()
            self.checked.append((worktree.path / "hello.txt").read_text() if present else "")
            ok = self.passing or not present                  # failing: only with the patch, the base passes
            return {"passed": 1 if ok else 0, "failed": 0 if ok else 1, "errors": 0,
                    "failing_names": [] if ok else ["test_hello"], "command": "pytest"}
        return checks.verify(self.services, project, tasks, tests)


@pytest.fixture()
def clients(isolated_settings, monkeypatch, tmp_path):
    from engine.main import create_app

    fake = FakeWorkers()

    def executor_for(services, project):
        fake.services = services
        return fake
    monkeypatch.setattr(workers, "executor_for", executor_for)
    monkeypatch.setattr(runtime, "batch_room", lambda services, runner, model: None)
    app = create_app()
    folder = tmp_path / "code"
    folder.mkdir()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        guest = local.post("/api/auth/register", json={"username": "guest", "password": "secret1234-test-passphrase"}).json()
        yield local, TestClient(app, client=("192.168.1.50", 50000)), \
            {"Authorization": f"Bearer {guest['token']}"}, folder, fake


def wait_until_ended(client, project_id, seconds=10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        view = client.get(f"/api/projects/agents/{project_id}").json()
        if not view["running"] and view["status"] != "running":
            return view
        time.sleep(0.05)
    raise AssertionError("the project did not end")


def test_a_project_runs_in_the_background_and_its_patch_waits_for_the_decision(clients):
    local, _, _, folder, fake = clients
    created = local.post("/api/projects/agents", json={"goal": "Say hello", "folder": str(folder), "plan": PLAN,
                                                       "budget": {"tokens": 1000}})
    assert created.status_code == 200, created.text
    project = created.json()
    assert project["status"] == "planned" and [t["id"] for t in project["tasks"]] == ["write", "check"]
    assert project["conversation_id"] and project["decisions"][0]["kind"] == "plan"
    assert local.post(f"/api/projects/agents/{project['id']}/run").status_code == 200
    view = wait_until_ended(local, project["id"])
    assert view["status"] == "done" and fake.calls == ["write", "check"]
    assert view["counts"]["done"] == 2 and view["budget"]["tokens"]["used"] == 84
    write = view["tasks"][0]
    assert write["result"]["artifacts"] == ["hello.txt"] and write["result"]["evidence"][0]["text"] == "2 passed"
    assert view["integration"]["status"] == "ready" and not (folder / "hello.txt").exists()
    assert view["integration"]["checks"]["state"] == "verified" and fake.checked == ["hello\n"]
    assert [d for d in view["decisions"] if d["kind"] == "checks"][-1]["text"].startswith("integrated patch verified")
    patch = local.get(f"/api/projects/agents/{project['id']}/patch").json()
    assert "+hello" in patch["diff"]
    refused = local.post(f"/api/projects/agents/{project['id']}/apply", json={})
    assert refused.status_code == 400 and not (folder / "hello.txt").exists()
    assert fake.checked == ["hello\n"], "the checks ran on something else than the combined change"
    applied = local.post(f"/api/projects/agents/{project['id']}/apply", json={"confirm": True}).json()
    assert applied["written"] == ["hello.txt"] and (folder / "hello.txt").read_text() == "hello\n"
    assert applied["project"]["integration"]["status"] == "applied"
    kinds = [d["kind"] for d in applied["project"]["decisions"]]
    assert kinds[0] == "plan" and kinds[-1] == "apply"


def test_a_patch_its_checks_did_not_verify_is_applied_only_when_said_explicitly(clients):
    local, _, _, folder, fake = clients
    fake.passing = False
    project = local.post("/api/projects/agents", json={"goal": "Say hello", "folder": str(folder), "plan": PLAN,
                                                       "run": True}).json()
    view = wait_until_ended(local, project["id"])
    base = f"/api/projects/agents/{project['id']}"
    assert view["integration"]["checks"]["state"] == "failed"         # failing here, and on the base it passes
    assert [row["what"] for row in view["integration"]["checks"]["runs"]] == ["combined change", "base"]
    refused = local.post(f"{base}/apply", json={"confirm": True})
    assert refused.status_code == 409 and "not verified" in refused.json()["detail"]
    assert not (folder / "hello.txt").exists()
    fake.passing = True
    assert local.post(f"{base}/checks").status_code == 200
    again = wait_until_ended(local, project["id"])
    assert again["integration"]["checks"]["state"] == "verified"
    fake.passing = False
    local.post(f"{base}/checks")
    wait_until_ended(local, project["id"])
    applied = local.post(f"{base}/apply", json={"confirm": True, "unverified": True}).json()
    assert applied["written"] == ["hello.txt"] and applied["project"]["integration"]["applied_unverified"] is True
    assert "UNVERIFIED" in applied["project"]["decisions"][-1]["text"]
    assert local.post(f"{base}/checks").status_code == 409                # nothing ready to check any more


def test_another_account_never_sees_nor_runs_the_project(clients):
    local, network, guest, folder, _ = clients
    project = local.post("/api/projects/agents", json={"goal": "Mine", "plan": PLAN}).json()
    assert network.get(f"/api/projects/agents/{project['id']}", headers=guest).status_code == 404
    assert network.get("/api/projects/agents", headers=guest).json() == {"projects": []}
    assert [p["id"] for p in local.get("/api/projects/agents").json()["projects"]] == [project["id"]]
    theirs = network.post("/api/projects/agents", headers=guest, json={"goal": "Theirs", "plan": PLAN}).json()
    assert network.post(f"/api/projects/agents/{theirs['id']}/run", headers=guest).status_code == 403
    assert network.post("/api/projects/agents", headers=guest,
                        json={"goal": "x", "folder": str(folder)}).status_code == 403


def test_bad_plans_reopen_replan_and_delete(clients):
    local, _, _, _, _ = clients
    cyclic = [{"id": "a", "title": "A", "role": "implementer", "needs": ["b"]},
              {"id": "b", "title": "B", "role": "tester", "needs": ["a"]}]
    refused = local.post("/api/projects/agents", json={"goal": "x", "plan": cyclic})
    assert refused.status_code == 400 and "cycle" in refused.json()["detail"]
    project = local.post("/api/projects/agents", json={"goal": "Two steps", "plan": PLAN}).json()
    base = f"/api/projects/agents/{project['id']}"
    assert local.post(f"{base}/tasks/write/reopen", json={}).status_code == 409        # waiting: nothing to reopen
    assert local.post(f"{base}/tasks/nope/reopen", json={}).status_code == 404
    assert local.post(f"{base}/tasks/write/stop").status_code == 409
    replanned = local.post(f"{base}/tasks/write/replan", json={"tasks": [
        {"id": "w2", "title": "Write it smaller", "role": "implementer"},
        {"id": "c2", "title": "Check", "role": "tester", "needs": ["w2"]}]})
    assert replanned.status_code == 200, replanned.text
    assert [t["id"] for t in replanned.json()["tasks"]] == ["w2", "c2"]
    assert replanned.json()["decisions"][-1]["kind"] == "replan"
    assert local.delete(base).json() == {"deleted": True}
    assert local.get(base).status_code == 404


def test_a_project_left_running_by_a_restart_is_stopped_when_read(clients):
    local, _, _, _, _ = clients
    project = local.post("/api/projects/agents", json={"goal": "x", "plan": PLAN}).json()
    from engine.agents.projects.store import ProjectStore

    store = ProjectStore(local.app.state.services.database)
    found = store.load(project["id"])
    found.status = "running"
    store.save_project(found)
    task = store.task(project["id"], "write")
    task.status = "running"
    store.save_task(task)
    view = local.get(f"/api/projects/agents/{project['id']}").json()
    # no folder: the implementer writes where it runs, so it may have acted already and waits for the user
    assert view["status"] == "stopped" and view["tasks"][0]["status"] == "blocked"
    assert view["tasks"][0]["side_effects"] and "reopen" in view["tasks"][0]["note"]
    assert view["decisions"][-1]["kind"] == "interrupted"


def test_rebase_and_retry_from_the_api(clients):
    from engine.agents.projects import integration
    from engine.agents.projects.store import ProjectStore

    local, _, _, folder, _ = clients
    services = local.app.state.services
    project = local.post("/api/projects/agents", json={"goal": "Clash", "folder": str(folder), "plan": [
        {"id": "a", "title": "A", "role": "implementer"}, {"id": "b", "title": "B", "role": "implementer"}]}).json()
    base = f"/api/projects/agents/{project['id']}"
    store = ProjectStore(services.database)
    found = store.load(project["id"])
    for task in store.tasks(project["id"]):
        integration.save_changes(services, found, task, [FileChange("hello.txt", None, f"{task.id}\n", "")])
        task.status = "done"
        store.save_task(task)
    store.save_project(found)
    patch = local.post(f"{base}/patch").json()["integration"]
    assert patch["status"] == "conflict" and patch["clashes"] == [{"path": "hello.txt", "earlier": "a", "later": "b"}]
    assert local.post(f"{base}/tasks/a/rebase", json={}).status_code == 409
    assert local.post(f"{base}/tasks/nope/rebase", json={}).status_code == 404
    rebased = local.post(f"{base}/tasks/b/rebase", json={"note": "on top of a"})
    assert rebased.status_code == 200, rebased.text
    task = next(item for item in rebased.json()["tasks"] if item["id"] == "b")
    assert task["status"] == "waiting" and task["depends"] == ["a"]
    assert rebased.json()["decisions"][-1]["kind"] == "rebase" and rebased.json()["integration"]["clashes"] == []


def test_deleting_an_account_removes_its_projects(clients):
    from engine.agents.projects.store import ProjectStore

    local, network, _, _, _ = clients
    third = local.post("/api/auth/register", json={"username": "third", "password": "secret1234-test-passphrase"}).json()
    headers = {"Authorization": f"Bearer {third['token']}"}
    project = network.post("/api/projects/agents", headers=headers, json={"goal": "Theirs", "plan": PLAN}).json()
    mine = local.post("/api/projects/agents", json={"goal": "Mine", "plan": PLAN}).json()
    store = ProjectStore(local.app.state.services.database)
    assert store.load(project["id"]) is not None
    assert local.delete(f"/api/auth/users/{third['user']['id']}").status_code == 200
    assert store.load(project["id"]) is None and store.tasks(project["id"]) == []
    assert store.decisions(project["id"]) == [] and store.load(mine["id"]) is not None
