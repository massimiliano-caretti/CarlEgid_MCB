"""
Tests of the Arena: isolated worktrees (copy and git), records with apply/discard and restore
points, scoring, the arena run with a fake specialist (no LLM), isolated delegation, the API
with the permission stream, and the keyword selection.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from engine.coding.strategies.arena import ArenaError, ArenaStore, AttemptResult, score_attempt
from engine.coding.workspace.worktrees import FileChange, WorktreeManager, text_hash


def make_context(services, project_root=None, events=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        if events is not None:
            events.append(event)

    conversation = services.conversations.create_conversation()
    if project_root:
        services.conversations.update_conversation(conversation["id"], code_folder=str(project_root))
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project_root)


def make_project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (root / "test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    (root / "notes.txt").write_text("keep me\n")
    return root


# --------------------------------------------------------------------------- #
# Worktrees
# --------------------------------------------------------------------------- #

def test_copy_worktree_excludes_links_and_collects_changes(tmp_path):
    project = make_project(tmp_path / "proj")
    (project / "__pycache__").mkdir()
    (project / "__pycache__" / "calc.cpython-312.pyc").write_bytes(b"\0compiled")
    (project / "node_modules" / "lib").mkdir(parents=True)
    (project / "node_modules" / "lib" / "index.js").write_text("module.exports = 1\n")
    (project / ".venv" / "bin").mkdir(parents=True)
    (project / "big.bin").write_bytes(b"x" * (6 * 1024 * 1024))
    manager = WorktreeManager(tmp_path / "data" / "worktrees")

    worktree = asyncio.run(manager.create(project, "group1", 1))
    assert worktree.kind == "copy" and worktree.path.is_dir()
    assert (worktree.path / "calc.py").read_text() == (project / "calc.py").read_text()
    assert not (worktree.path / "__pycache__").exists() and not (worktree.path / "big.bin").exists()
    assert (worktree.path / "node_modules").is_symlink() and (worktree.path / ".venv").is_symlink()
    assert [w.number for w in manager.list("group1")] == [1]

    (worktree.path / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (worktree.path / "new_module.py").write_text("X = 1\n")
    (worktree.path / "notes.txt").unlink()
    (worktree.path / "image.png").write_bytes(b"\x89PNG\0\0binary")
    changes, skipped = manager.collect_changes(worktree)
    by_path = {c.path: c for c in changes}
    assert by_path["calc.py"].status == "modified" and "a + b" in by_path["calc.py"].after
    assert by_path["new_module.py"].status == "added" and by_path["notes.txt"].status == "deleted"
    assert by_path["calc.py"].before_hash == text_hash((project / "calc.py").read_text())
    assert skipped == ["image.png"]
    assert (project / "notes.txt").exists()                           # the real project is untouched

    asyncio.run(manager.remove_group("group1"))
    assert not worktree.path.exists() and manager.list() == []
    assert (project / "node_modules" / "lib" / "index.js").exists()  # linked folders are not deleted with the copy


def test_stale_worktrees_are_removed_but_active_ones_kept(tmp_path):
    project = make_project(tmp_path / "proj")
    manager = WorktreeManager(tmp_path / "wt")
    asyncio.run(manager.create(project, "old", 1))
    restarted = WorktreeManager(tmp_path / "wt")                        # a new engine process
    restarted.activate("busy")
    asyncio.run(restarted.create(project, "busy", 1))
    assert asyncio.run(restarted.cleanup_stale()) == 1
    assert [w.group for w in restarted.list()] == ["busy"]


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_git_worktree_starts_from_uncommitted_state(tmp_path):
    project = make_project(tmp_path / "repo")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(project)]
    subprocess.run(git + ["init", "-q"], check=True)
    subprocess.run(git + ["add", "."], check=True)
    subprocess.run(git + ["commit", "-qm", "init"], check=True)
    (project / "calc.py").write_text("def add(a, b):\n    return a - b  # uncommitted\n")
    (project / "draft.py").write_text("DRAFT = True\n")
    (project / "notes.txt").unlink()
    manager = WorktreeManager(tmp_path / "wt")

    worktree = asyncio.run(manager.create(project, "g1", 2))
    assert worktree.kind == "git" and worktree.branch == "carlegid/arena-g1-2"
    branches = subprocess.run(git + ["branch", "--list", "carlegid/*"], capture_output=True, text=True).stdout
    assert "carlegid/arena-g1-2" in branches
    assert "uncommitted" in (worktree.path / "calc.py").read_text()
    assert (worktree.path / "draft.py").exists() and not (worktree.path / "notes.txt").exists()
    assert manager.collect_changes(worktree) == ([], [])

    (worktree.path / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    changes, _ = manager.collect_changes(worktree)
    assert [c.path for c in changes] == ["calc.py"] and "uncommitted" in changes[0].before

    asyncio.run(manager.remove_group("g1"))
    assert not worktree.path.exists()
    branches = subprocess.run(git + ["branch", "--list", "carlegid/*"], capture_output=True, text=True).stdout
    worktrees = subprocess.run(git + ["worktree", "list"], capture_output=True, text=True).stdout
    assert branches.strip() == "" and str(worktree.path) not in worktrees


# --------------------------------------------------------------------------- #
# Records: apply with restore point, conflicts, discard; scoring
# --------------------------------------------------------------------------- #

def record_with_change(store: ArenaStore, conversation_id: str, project: Path):
    record = store.create(conversation_id, project, "fix add")
    attempt = AttemptResult(1, status="done")
    before = (project / "calc.py").read_text()
    attempt.set_changes([FileChange("calc.py", before, "def add(a, b):\n    return a + b\n", text_hash(before)),
                         FileChange("extra.py", None, "Y = 2\n", "")], [])
    record.attempts = [attempt, AttemptResult(2, status="failed")]
    record.status = "ready"
    store.save(record)
    return record


def test_apply_creates_restore_point_and_undo_reverts(services, tmp_path):
    from engine.tools.code.project import UndoChangesTool

    project = make_project(tmp_path / "proj")
    context = make_context(services, project)
    store = services.arenas
    record = record_with_change(store, context.conversation_id, project)
    assert record.attempts[0].diff_lines == 3 and "+    return a + b" in record.attempts[0].diff

    with pytest.raises(ArenaError):
        store.apply(services, store.get(record.id), 2)                 # attempt without changes
    written = store.apply(services, store.get(record.id), 1)
    assert sorted(written) == ["calc.py", "extra.py"] and "a + b" in (project / "calc.py").read_text()
    saved = store.get(record.id)
    assert saved.status == "applied" and saved.applied_attempt == 1 and saved.checkpoint_id
    with pytest.raises(ArenaError):
        store.apply(services, saved, 1)                                # only once

    undo = asyncio.run(UndoChangesTool().run({"action": "undo"}, context))
    assert undo.ok and "a - b" in (project / "calc.py").read_text() and not (project / "extra.py").exists()


def test_conflicting_project_change_blocks_apply_and_discard(services, tmp_path):
    project = make_project(tmp_path / "proj")
    context = make_context(services, project)
    store = services.arenas
    record = record_with_change(store, context.conversation_id, project)
    (project / "calc.py").write_text("# edited by the user meanwhile\n")
    with pytest.raises(ArenaError, match="changed in the project"):
        store.apply(services, store.get(record.id), 1)
    assert not (project / "extra.py").exists()                         # nothing written
    store.discard(store.get(record.id))
    saved = store.get(record.id)
    assert saved.status == "discarded" and saved.attempts[0].changes == []
    assert "changes" not in saved.public()["attempts"][0]


def test_scores_rank_tests_first():
    good = AttemptResult(1, status="done", tests_ran=True, tests_passed=3, judge_rating=8, diff_lines=10, changes=[{}])
    broken = AttemptResult(2, status="done", tests_ran=True, tests_passed=1, tests_failed=2, judge_rating=9,
                           diff_lines=5, changes=[{}])
    empty = AttemptResult(3, status="done")
    assert score_attempt(good, True) > score_attempt(broken, True) > score_attempt(empty, True) == 0
    from engine.agents.specialists.arena_runner import clamp_attempts, parse_test_counts
    assert parse_test_counts("Tests (pytest): ... - 4 passed, 1 failed, 0 errors, 0 skipped") == (4, 1, 0)
    assert parse_test_counts("all good", exit_code=0) == (0, 0, 0)          # uncounted success (E001)
    assert parse_test_counts("boom", exit_code=2) == (0, 1, 0)
    assert (clamp_attempts(None), clamp_attempts(9), clamp_attempts(1)) == (3, 4, 2)


# --------------------------------------------------------------------------- #
# Arena run and isolated delegation with a fake specialist (no LLM)
# --------------------------------------------------------------------------- #

def fake_specialist(monkeypatch, behaviour):
    """Replaces the specialist: behaviour(number, root) changes the worktree like an agent would."""
    calls = []

    async def run_specialist(agent, task, context, isolation=None):
        assert isolation is not None and "ISOLATED COPY" in task
        assert isolation.services.checkpoints is None                    # no restore points for the copies
        assert "shell_session" in isolation.excluded_tools
        number = int(re.search(r"#(\d+)", isolation.label).group(1)) if "#" in isolation.label else 1
        calls.append((number, isolation.options))
        behaviour(number, isolation.project_root)
        return f"attempt {number} done", []

    monkeypatch.setattr("engine.agents.specialists.specialist_runner.run_specialist", run_specialist)
    return calls


def fake_judge(monkeypatch, services):
    async def chat(model, messages, **kwargs):
        return {"content": "RATING: 7\nSUMMARY: changes add."}

    monkeypatch.setattr(services.ollama, "chat", chat)


def test_arena_runs_attempts_in_isolation_and_ranks_them(services, tmp_path, monkeypatch):
    from engine.tools.orchestration.arena import ArenaTool

    project = make_project(tmp_path / "proj")
    original = (project / "calc.py").read_text()

    def behaviour(number, root):
        if number == 1:
            (root / "calc.py").write_text("def add(a, b):\n    return a * b\n")      # wrong
        elif number == 2:
            (root / "calc.py").write_text("def add(a, b):\n    return a + b\n")      # right
        # attempt 3 changes nothing

    calls = fake_specialist(monkeypatch, behaviour)
    fake_judge(monkeypatch, services)
    context = make_context(services, project)
    result = asyncio.run(ArenaTool().run({"task": "fix add", "attempts": 3}, context))

    assert result.ok and result.cards and result.cards[0]["kind"] == "arena"
    assert [n for n, _ in calls] == [1, 2, 3]                               # one after another
    assert len({options["temperature"] for _, options in calls}) == 3       # varied sampling
    assert (project / "calc.py").read_text() == original                    # nothing applied yet
    record = services.arenas.get(result.cards[0]["arena_id"])
    assert record.status == "ready" and record.baseline_tests == {**record.baseline_tests, "passed": 0, "failed": 1}
    ranking = record.ranking()
    assert ranking[0].number == 2 and ranking[0].tests_passed == 1 and ranking[0].judge_rating == 7
    assert record.attempt(3).score == 0 and record.attempt(1).tests_failed == 1
    assert "Attempt 2: score" in result.output and "NOTHING HAS BEEN APPLIED" in result.output
    assert services.worktrees.list() == [] and not services.worktrees.active_groups   # cleaned up

    tool = ArenaTool()
    assert tool.requires_confirmation({"action": "apply"}, context) and not tool.requires_confirmation({}, context)
    applied = asyncio.run(tool.run({"action": "apply", "arena_id": record.id, "attempt": 2}, context))
    assert applied.ok and "a + b" in (project / "calc.py").read_text()


def test_arena_refusals(services, tmp_path):
    from engine.tools.orchestration.arena import ArenaTool

    no_project = make_context(services)
    assert "no project open" in asyncio.run(ArenaTool().run({"task": "x"}, no_project)).output
    restricted = make_context(services, make_project(tmp_path / "p"))
    restricted.restricted = True
    assert not asyncio.run(ArenaTool().run({"task": "x"}, restricted)).ok
    other_chat = make_context(services, tmp_path / "p")
    record = services.arenas.create("someone-else", tmp_path / "p", "t")
    assert "not found" in asyncio.run(ArenaTool().run({"action": "status", "arena_id": record.id}, other_chat)).output


def test_isolated_delegation_returns_diff_and_card(services, tmp_path, monkeypatch):
    from engine.tools.orchestration.delegation import DelegateParallelTool, DelegateTaskTool

    project = make_project(tmp_path / "proj")
    fake_specialist(monkeypatch, lambda number, root: (root / "calc.py").write_text("def add(a, b):\n    return b + a\n"))
    context = make_context(services, project)
    result = asyncio.run(DelegateTaskTool().run({"agent": "coder", "task": "fix add", "isolated": True}, context))
    assert result.ok and result.cards and "NOTHING applied" in result.output and "+    return b + a" in result.output
    assert "a - b" in (project / "calc.py").read_text()
    record = services.arenas.get(result.cards[0]["arena_id"])
    assert record.kind == "delegate" and record.status == "ready" and record.attempts[0].tests_passed == 1

    parallel = asyncio.run(DelegateParallelTool().run({"tasks": [
        {"agent": "coder", "task": "fix add", "isolated": True},
        {"agent": "coder", "task": "fix add again", "isolated": True}]}, context))
    assert len(parallel.cards) == 2 and services.worktrees.list() == []


# --------------------------------------------------------------------------- #
# API: card state, discard, apply through the permission system
# --------------------------------------------------------------------------- #

@pytest.fixture()
def client(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def sse_events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def decide_when_asked(client, decision):
    """Answers the permission dialog from another thread, as the user would (the TestClient waits for the full stream)."""
    permissions = client.app.state.services.permissions
    seen = {}

    def worker():
        for _ in range(400):
            pending = list(permissions._pending)
            if pending:
                seen["request_id"] = pending[0]
                seen["status"] = client.post(f"/api/permissions/{pending[0]}", json={"decision": decision}).status_code
                return
            time.sleep(0.025)

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    return thread, seen


def test_api_apply_asks_permission_then_writes(client, tmp_path):
    services = client.app.state.services
    project = make_project(tmp_path / "proj")
    chat = client.post("/api/conversations", json={}).json()
    services.conversations.update_conversation(chat["id"], code_folder=str(project))
    record = record_with_change(services.arenas, chat["id"], project)

    state = client.get(f"/api/arena/{record.id}").json()
    assert state["status"] == "ready" and state["best_attempt"] == 1 and "changes" not in state["attempts"][0]
    assert client.get("/api/arena/doesnotexist").status_code == 404
    assert client.post(f"/api/arena/{record.id}/apply", json={"attempt": 2}).status_code == 409

    thread, seen = decide_when_asked(client, "allow_once")
    events = sse_events(client.post(f"/api/arena/{record.id}/apply", json={"attempt": 1}))
    thread.join(5)
    assert seen["status"] == 200
    assert [e["type"] for e in events] == ["permission_request", "permission_resolved", "arena_update", "done"]
    assert events[0]["tool"] == "arena" and events[0]["request_id"] == seen["request_id"]
    update = events[2]
    assert update["applied"] == ["calc.py", "extra.py"] and update["arena"]["status"] == "applied"
    assert "a + b" in (project / "calc.py").read_text()
    assert services.checkpoints.list(chat["id"])[0]["id"] == update["arena"]["checkpoint_id"]


def test_api_denied_permission_and_discard(client, tmp_path):
    services = client.app.state.services
    project = make_project(tmp_path / "proj")
    chat = client.post("/api/conversations", json={}).json()
    services.conversations.update_conversation(chat["id"], code_folder=str(project))
    record = record_with_change(services.arenas, chat["id"], project)

    thread, _ = decide_when_asked(client, "deny")
    events = sse_events(client.post(f"/api/arena/{record.id}/apply", json={"attempt": 1}))
    thread.join(5)
    assert any(e["type"] == "arena_update" and e.get("denied") for e in events)
    assert "a - b" in (project / "calc.py").read_text()

    services.conversations.update_conversation(chat["id"], code_folder=str(tmp_path))
    assert client.post(f"/api/arena/{record.id}/apply", json={"attempt": 1}).status_code == 409   # other project open
    services.conversations.update_conversation(chat["id"], code_folder=str(project))
    services.permissions.set_full_access(chat["id"], True)                 # "Approve all": no dialog
    events = sse_events(client.post(f"/api/arena/{record.id}/apply", json={"attempt": 1}))
    assert [e["type"] for e in events] == ["arena_update", "done"] and "a + b" in (project / "calc.py").read_text()
    assert client.post(f"/api/arena/{record.id}/discard").status_code == 409                       # already applied

    other = record_with_change(services.arenas, chat["id"], project)
    assert client.post(f"/api/arena/{other.id}/discard").json()["status"] == "discarded"


# --------------------------------------------------------------------------- #
# Tool registration and keyword selection
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text", ["Usa l'arena per sistemare il parser", "prova più soluzioni per questo bug",
                                  "fai più tentativi", "try several approaches to fix the cache"])
def test_keywords_select_the_arena(text, services):
    from engine.agents.tool_choice.tool_selector import KEYWORD_TOOLS

    chosen = {name for pattern, names in KEYWORD_TOOLS if re.search(pattern, text.lower()) for name in names}
    assert "arena" in chosen and services.tools.get("arena") is not None
    assert services.permissions.policy_for("arena") == "auto"
