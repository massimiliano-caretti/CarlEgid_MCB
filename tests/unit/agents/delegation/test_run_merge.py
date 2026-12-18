"""
SG-7, merging a chat's isolated runs (engine/agents/delegation/run_merge.py): the real services, two isolated runs as
Arena records of the chat, the arena tool's "merge" action, ONE restore point for the whole merge, the records marked
applied, the hint the model reads, and the card's route (GET merge_with, POST .../merge through the permission dialog).
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import threading
import time
from pathlib import Path

import pytest

from engine.agents.delegation import run_merge
from engine.coding.run_merge.coordinator import NONE, RelatedTests
from engine.coding.strategies.arena import STATUS_APPLIED, AttemptResult, arena_store
from engine.coding.workspace.worktrees import WorktreeManager

IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")
CALC = "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"


def make_project(root: Path) -> Path:
    root.mkdir(parents=True)
    (root / "calc.py").write_text(CALC, encoding="utf-8")
    (root / "util.py").write_text("X = 1\n", encoding="utf-8")
    for args in (("init", "-q", "-b", "main"), ("add", "-A"), ("commit", "-q", "-m", "start")):
        subprocess.run(["git", *IDENTITY, *args], cwd=root, capture_output=True, check=True)
    return root


def add_run(services, conversation_id: str, project: Path, run_id: str, edits: dict[str, str], task: str):
    """An isolated delegation's record: a real copy edited, its changes kept as attempt 1."""
    manager = WorktreeManager(project.parent / "worktrees")

    async def collect():
        copy = await manager.create(project, run_id, 1)
        for path, text in edits.items():
            (copy.path / path).write_text(text, encoding="utf-8")
        changes, skipped = manager.collect_changes(copy)
        await manager.remove(copy)
        return changes, skipped

    changes, skipped = asyncio.run(collect())
    store = arena_store(services)
    record = store.create(conversation_id, project.resolve(), task, kind="delegate", agent="coder")
    attempt = AttemptResult(1, status="done")
    attempt.set_changes(changes, skipped)
    record.attempts, record.status = [attempt], "ready"
    store.save(record)
    return record


def make_context(services, project: Path):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation()
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project)


@pytest.fixture()
def no_tests(monkeypatch):
    async def tests(root, paths):
        return RelatedTests(NONE, "no test covers the touched files")
    monkeypatch.setattr(run_merge, "_tests", lambda context: tests)


def test_the_arena_tool_merges_the_chats_runs_with_one_restore_point(services, tmp_path, no_tests):
    from engine.tools.orchestration.arena import ArenaTool

    project = make_project(tmp_path / "proj")
    context = make_context(services, project)
    tool = ArenaTool()
    assert tool.requires_confirmation({"action": "merge"}, context)
    first = add_run(services, context.conversation_id, project, "ra", {"util.py": "X = 2\n"}, "util to 2")
    assert run_merge.merge_hint(services, context.conversation_id, project) == ""          # one run: apply it
    assert "fewer than two" in asyncio.run(tool.run({"action": "merge"}, context)).output
    second = add_run(services, context.conversation_id, project, "rb",
                     {"calc.py": CALC.replace("a - b", "b - a")}, "swap sub")
    assert "arena(action='merge')" in run_merge.merge_hint(services, context.conversation_id, project)

    result = asyncio.run(tool.run({"action": "merge"}, context))
    assert result.ok and "MERGED: run" in result.output and "Restore point" in result.output
    assert (project / "util.py").read_text() == "X = 2\n" and "b - a" in (project / "calc.py").read_text()
    store = arena_store(services)
    merged = [store.get(first.id), store.get(second.id)]
    assert {record.status for record in merged} == {STATUS_APPLIED}
    assert merged[0].checkpoint_id == merged[1].checkpoint_id is not None and merged[0].message == "merged"
    assert run_merge.merge_hint(services, context.conversation_id, project) == ""
    points = services.checkpoints.list(context.conversation_id)
    assert len(points) == 1
    services.checkpoints.restore(context.conversation_id, points[0]["id"])                # one undo takes both back
    assert (project / "util.py").read_text() == "X = 1\n" and (project / "calc.py").read_text() == CALC


def test_the_chosen_runs_must_be_ready_in_this_chat(services, tmp_path, no_tests):
    project = make_project(tmp_path / "proj")
    context = make_context(services, project)
    first = add_run(services, context.conversation_id, project, "ra", {"util.py": "X = 2\n"}, "a")
    with pytest.raises(run_merge.NothingToMerge, match="not ready"):
        asyncio.run(run_merge.merge_in_chat(context, [first.id, "unknown"]))
    other_chat = make_context(services, project)
    add_run(services, other_chat.conversation_id, project, "rb", {"calc.py": CALC + "\n"}, "b")
    with pytest.raises(run_merge.NothingToMerge, match="fewer than two"):
        asyncio.run(run_merge.merge_in_chat(context))
    assert (project / "util.py").read_text() == "X = 1\n"


# --------------------------------------------------------------------------- #
# The card's route
# --------------------------------------------------------------------------- #

@pytest.fixture()
def client(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def allow_when_asked(client) -> threading.Thread:
    permissions = client.app.state.services.permissions

    def worker():
        for _ in range(400):
            pending = list(permissions._pending)
            if pending:
                client.post(f"/api/permissions/{pending[0]}", json={"decision": "allow_once"})
                return
            time.sleep(0.025)

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    return thread


def test_the_card_offers_and_runs_the_merge(client, tmp_path, no_tests):
    services = client.app.state.services
    project = make_project(tmp_path / "proj")
    chat = client.post("/api/conversations", json={}).json()
    services.conversations.update_conversation(chat["id"], code_folder=str(project))
    first = add_run(services, chat["id"], project, "ra", {"util.py": "X = 2\n"}, "util")
    assert client.get(f"/api/arena/{first.id}").json()["merge_with"] == []
    assert client.post(f"/api/arena/{first.id}/merge", json={}).status_code == 409        # nothing to merge with
    second = add_run(services, chat["id"], project, "rb", {"calc.py": CALC.replace("a - b", "b - a")}, "calc")
    assert client.get(f"/api/arena/{first.id}").json()["merge_with"] == [second.id]

    thread = allow_when_asked(client)
    response = client.post(f"/api/arena/{first.id}/merge", json={})
    thread.join(5)
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    kinds = [event["type"] for event in events]
    assert kinds[:2] == ["permission_request", "permission_resolved"] and kinds[-2:] == ["arena_update", "done"]
    assert events[0]["tool"] == "arena" and "status" in kinds
    report = events[-2]["merge"]
    assert [o["status"] for o in report["outcomes"]] == ["merged", "merged"]
    assert events[-2]["arena"]["status"] == "applied" and report["checkpoint_id"] is not None
    assert (project / "util.py").read_text() == "X = 2\n" and "b - a" in (project / "calc.py").read_text()


def test_the_chat_tests_hook_runs_the_related_tests_in_the_sandbox_runner(tmp_path, monkeypatch):
    """_tests: the impact selection of the touched files, each test file through run_worktree_tests."""
    from engine.agents.specialists import arena_runner

    project = tmp_path / "proj"
    (project / "tests").mkdir(parents=True)
    (project / "calc.py").write_text(CALC)
    (project / "util.py").write_text("X = 1\n")
    (project / "tests" / "test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(1, 1) == 2\n")
    ran: list[str] = []

    async def fake_run(context, root, command, target):
        ran.append(target)
        return {"passed": 1, "failed": 1, "errors": 0, "failing_names": ["tests/test_calc.py::test_add"]}

    monkeypatch.setattr(arena_runner, "run_worktree_tests", fake_run)
    hook = run_merge._tests(object())
    none = asyncio.run(hook(project, ["util.py"]))
    assert none.status == NONE and none.detail.key == "no test covers the touched files" and ran == []
    failed = asyncio.run(hook(project, ["calc.py"]))
    assert ran == ["tests/test_calc.py"] and failed.status == "failed"
    assert failed.failing == ["tests/test_calc.py::test_add"] and str(failed.detail).startswith("1 passed, 1 failed")
