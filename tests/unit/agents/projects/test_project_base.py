"""
PC-8 A2: every worker of a project starts from the same effective snapshot. In a scratch git repository: the base is
HEAD plus the local changes at the project's start, one commit object kept by a ref (the folder, its index and its
stash untouched); a commit and a branch switch in the folder between two workers change nothing for them; a base that
disappeared is pinned again and logged; a folder that is not a repository logs each change of its tree; "Rebase and
retry" logs the new start of the task; the ref goes with the project. Fake sub-agents: no model, no GPU.
"""

from __future__ import annotations

import asyncio
import json
import subprocess

import pytest

from engine.agents.delegation.outcome import SpecialistOutcome
from engine.agents.projects import actions, base, integration, workers
from engine.agents.projects.briefs import brief_of
from engine.agents.projects.coordinator import Coordinator
from engine.agents.projects.handoff import RESULT_FENCE, Budget
from engine.agents.projects.store import ProjectStore
from engine.agents.runs import agent_runs

DONE_BLOCK = "```" + RESULT_FENCE + "\n" + json.dumps(
    {"status": "done", "summary": "ok", "evidence": [{"kind": "command", "text": "edited"}]}) + "\n```"


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=True).stdout


@pytest.fixture()
def repo(tmp_path):
    folder = tmp_path / "repo"
    folder.mkdir()
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.email", "t@example.org")
    git(folder, "config", "user.name", "T")
    (folder / "app.py").write_text("x = 1\n")
    (folder / "old.py").write_text("old\n")
    (folder / ".gitignore").write_text("*.log\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "first")
    (folder / "app.py").write_text("x = 2  # local, not committed\n")
    (folder / "new.txt").write_text("untracked\n")
    (folder / "debug.log").write_text("ignored\n")
    (folder / "old.py").unlink()
    return folder


def test_the_base_is_head_plus_the_local_changes_and_touches_nothing(repo):
    status, head = git(repo, "status", "--porcelain"), git(repo, "rev-parse", "HEAD").strip()
    found = base.pin(str(repo), "p1")
    assert found["kind"] == base.GIT and found["head"] == head and found["commit"] != head
    assert found["local"] == ["app.py", "new.txt", "old.py"] and found["local_count"] == 3
    assert git(repo, "show", f"{found['commit']}:app.py") == "x = 2  # local, not committed\n"
    assert git(repo, "show", f"{found['commit']}:new.txt") == "untracked\n"
    files = git(repo, "ls-tree", "--name-only", found["commit"]).split()
    assert "old.py" not in files and "debug.log" not in files            # deleted stays deleted, ignored stays out
    assert git(repo, "rev-parse", base.REF_PREFIX + "p1").strip() == found["commit"]
    assert git(repo, "status", "--porcelain") == status and git(repo, "stash", "list") == ""
    assert git(repo, "rev-parse", "HEAD").strip() == head
    assert "+ 3 local change(s) (app.py, new.txt, old.py)" in base.describe(found)
    base.release(str(repo), "p1")
    assert subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q", base.REF_PREFIX + "p1"],
                          capture_output=True).returncode != 0


@pytest.fixture()
def seen_roots(monkeypatch):
    seen: list[dict] = []

    async def fake_outcome(agent, task, context, isolation=None, accept=False):
        root = isolation.project_root
        seen.append({"app": (root / "app.py").read_text(), "new": (root / "new.txt").exists(),
                     "old": (root / "old.py").exists()})
        for name in ("a", "b"):                         # an implementer that says done changed a file
            if f"Write {name}" in task:
                (root / f"{name}.py").write_text(f"{name} = 1\n")
        registry = agent_runs.current()
        run_id = registry.start(agent, "specialist", task)
        registry.end(run_id)
        return SpecialistOutcome(agent, DONE_BLOCK, run_id="r1")

    async def no_wait(services, model_name, run_id=""):
        return 0.0

    monkeypatch.setattr("engine.agents.specialists.specialist_runner.run_specialist_outcome", fake_outcome)
    monkeypatch.setattr("engine.agents.delegation.background.wait_for_model", no_wait)
    return seen


def test_two_workers_start_from_the_same_base_after_a_commit_and_a_branch_switch(services, repo, seen_roots):
    project = actions.create(services, None, {"goal": "Two steps", "folder": str(repo), "plan": [
        {"id": "a", "title": "Write a", "role": "implementer", "files": ["a.py"]},
        {"id": "b", "title": "Write b", "role": "implementer", "files": ["b.py"], "needs": ["a"]}]})
    store = ProjectStore(services.database)
    pinned = project.integration["base"]
    assert pinned["kind"] == base.GIT and store.decisions(project.id)[-1].kind == "base"
    executor = workers.executor_for(services, project)
    moved = executor.__call__

    async def between(brief, run):                     # the user commits and switches branch between the workers
        if run.task.id == "b":
            (repo / "app.py").write_text("x = 3  # committed later\n")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "later")
            git(repo, "checkout", "-q", "-b", "other")
        return await moved(brief, run)

    async def go():
        coordinator = Coordinator(store, project.id, between, known=lambda name: False,
                                  changes=lambda p, t, c: integration.save_changes(services, p, t, c),
                                  integrate=lambda p, ts: integration.prepare(services, p, ts, {"b": ["a"]}))
        return await coordinator.run()
    finished = asyncio.run(go())
    assert [task.status for task in store.tasks(project.id)] == ["done", "done"]
    assert seen_roots[0] == seen_roots[1] == {"app": "x = 2  # local, not committed\n", "new": True, "old": False}
    assert finished.integration["base"]["commit"] == pinned["commit"]
    brief = store.task(project.id, "b").brief
    assert brief["snapshot"] == pinned["commit"] and brief["local_changes"] == ["app.py", "new.txt", "old.py"]


def test_a_vanished_base_is_pinned_again_and_logged(services, repo):
    project = actions.create(services, None, {"goal": "x", "folder": str(repo), "plan": [
        {"id": "a", "title": "A", "role": "implementer"}]})
    store = ProjectStore(services.database)
    project.integration = {**project.integration, "base": {**project.integration["base"], "commit": "0" * 40}}
    store.save_project(project)
    fresh = base.ensure(store, project, "a")
    assert fresh["commit"] != "0" * 40 and fresh["history"][-1]["from"].startswith("commit 0000000000")
    decision = store.decisions(project.id)[-1]
    assert decision.kind == "base" and decision.task_id == "a" and "no longer in the repository" in decision.why
    assert base.ensure(store, store.load(project.id)) == store.load(project.id).integration["base"]


def test_a_plain_folder_logs_each_change_of_its_tree(services, tmp_path):
    folder = tmp_path / "plain"
    folder.mkdir()
    (folder / "a.txt").write_text("1\n")
    project = actions.create(services, None, {"goal": "x", "folder": str(folder), "plan": [
        {"id": "a", "title": "A", "role": "implementer"}]})
    store = ProjectStore(services.database)
    assert project.integration["base"]["kind"] == base.FOLDER and base.start(project) == {}
    base.ensure(store, project)
    assert [d.kind for d in store.decisions(project.id)].count("base") == 1          # only the first record
    (folder / "a.txt").write_text("2\n")
    base.ensure(store, project, "a")
    assert [d.kind for d in store.decisions(project.id)].count("base") == 2
    assert "not a git repository" in store.decisions(project.id)[-1].why


def test_rebase_logs_the_new_start_and_delete_releases_the_ref(services, repo):
    project = actions.create(services, None, {"goal": "Clash", "folder": str(repo), "plan": [
        {"id": "a", "title": "A", "role": "implementer"}, {"id": "b", "title": "B", "role": "implementer"}]})
    store = ProjectStore(services.database)
    for task in store.tasks(project.id):
        task.status = "done"
        store.save_task(task)
    project.integration = {**project.integration, "clashes": [{"path": "a.py", "earlier": "a", "later": "b"}]}
    actions.rebase(services, store, project, "b")
    kinds = [(d.kind, d.task_id) for d in store.decisions(project.id)]
    assert ("base", "b") in kinds
    text = [d.text for d in store.decisions(project.id) if d.kind == "base" and d.task_id == "b"][0]
    assert "b now starts from the changes of a" in text and project.integration["base"]["commit"][:10] in text
    actions.delete(services, store, project)
    assert subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q", base.REF_PREFIX + project.id],
                          capture_output=True).returncode != 0


def test_the_brief_names_the_base_and_its_local_changes(services, repo):
    project = actions.create(services, None, {"goal": "x", "folder": str(repo), "plan": [
        {"id": "a", "title": "A", "role": "implementer"}]})
    task = ProjectStore(services.database).task(project.id, "a")
    text = brief_of(project, task, [task], [], Budget()).render()
    assert f"Start from commit: {project.integration['base']['commit']}" in text
    assert "local changes included: app.py, new.txt, old.py" in text


def test_the_fixed_base_can_be_switched_off(services, repo):
    services.settings.agent.project_fixed_base = False
    project = actions.create(services, None, {"goal": "x", "folder": str(repo), "plan": [
        {"id": "a", "title": "A", "role": "implementer"}]})
    assert "base" not in project.integration and base.start(project) == {}
