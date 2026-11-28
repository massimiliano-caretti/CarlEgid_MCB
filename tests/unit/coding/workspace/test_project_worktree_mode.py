"""
User-facing worktree mode (engine/coding/workspace/chat_worktree.py): a chat runs in an isolated git worktree on a new branch,
then the user merges or discards it. The user's own folder (and its uncommitted work) is never touched without an
explicit confirmation; a discarded copy goes to the trash; a branch holding commits is kept.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from tests.unit.coding.workspace.test_project_hooks_events import two_turns
from tests.unit.agents.loop.test_tools_turns import tool_call

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout


def make_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "app.py").write_text("print('v1')\n")
    (repo / "old.txt").write_text("old\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "start")
    (repo / "wip.txt").write_text("my uncommitted work\n")                # the user's work in progress
    return repo


def chat_on(services, repo):
    conversation = services.conversations.create_conversation()
    services.conversations.update_conversation(conversation["id"], code_folder=str(repo))
    return services.conversations.get_conversation(conversation["id"])


def test_start_isolates_the_chat_and_carries_the_uncommitted_work(services, tmp_path):
    from engine.agents.chat.runner import ChatRunner
    from engine.coding.workspace import chat_worktree

    repo = make_repo(tmp_path)
    conversation = chat_on(services, repo)
    assert chat_worktree.status(services, conversation)["active"] is False
    worktree = asyncio.run(chat_worktree.start(services, conversation))
    assert worktree.kind == "git" and worktree.branch.startswith("carlegid/chat-")
    assert (worktree.path / "wip.txt").read_text() == "my uncommitted work\n"
    assert asyncio.run(chat_worktree.start(services, conversation)).path == worktree.path      # idempotent
    # The chat's turns now work in the copy (preparation._code_folder)
    assert ChatRunner(services)._code_folder(conversation) == worktree.path
    # Engine restart: the Arena's stale cleanup never touches a chat worktree
    asyncio.run(services.worktrees.cleanup_stale())
    assert worktree.path.is_dir()
    # Another folder opened in the chat: the mode does not apply to it
    other = tmp_path / "other"
    other.mkdir()
    services.conversations.update_conversation(conversation["id"], code_folder=str(other))
    assert ChatRunner(services)._code_folder(services.conversations.get_conversation(conversation["id"])) == other


def test_merge_writes_only_the_chat_changes_with_a_restore_point(services, tmp_path):
    from engine.coding.workspace import chat_worktree

    repo = make_repo(tmp_path)
    conversation = chat_on(services, repo)
    worktree = asyncio.run(chat_worktree.start(services, conversation))
    (worktree.path / "app.py").write_text("print('v2')\n")
    (worktree.path / "new.py").write_text("x = 1\n")
    (worktree.path / "old.txt").unlink()
    state = chat_worktree.status(services, conversation)
    assert {(c["path"], c["status"]) for c in state["changes"]} == {
        ("app.py", "modified"), ("new.py", "added"), ("old.txt", "deleted")}
    (repo / "wip.txt").write_text("my uncommitted work, edited meanwhile\n")    # untouched by the chat: no conflict
    result = chat_worktree.merge(services, conversation["id"], worktree)
    assert sorted(result["written"]) == ["app.py", "new.py", "old.txt"] and result["checkpoint_id"] is not None
    assert (repo / "app.py").read_text() == "print('v2')\n" and (repo / "new.py").exists() and not (repo / "old.txt").exists()
    assert (repo / "wip.txt").read_text() == "my uncommitted work, edited meanwhile\n"
    assert chat_worktree.status(services, conversation)["change_count"] == 0     # merged: nothing left to carry
    # Undo of the merge (restore point) brings the project back
    services.checkpoints.restore(conversation["id"], result["checkpoint_id"])
    assert (repo / "app.py").read_text() == "print('v1')\n" and (repo / "old.txt").read_text() == "old\n"


def test_merge_conflict_writes_nothing(services, tmp_path):
    from engine.coding.workspace import chat_worktree

    repo = make_repo(tmp_path)
    conversation = chat_on(services, repo)
    worktree = asyncio.run(chat_worktree.start(services, conversation))
    (worktree.path / "app.py").write_text("print('chat')\n")
    (worktree.path / "new.py").write_text("x = 1\n")
    (repo / "app.py").write_text("print('user')\n")                     # the user changed the same file meanwhile
    with pytest.raises(chat_worktree.ChatWorktreeError, match="app.py"):
        chat_worktree.merge(services, conversation["id"], worktree)
    assert (repo / "app.py").read_text() == "print('user')\n" and not (repo / "new.py").exists()


def test_discard_moves_the_copy_to_the_trash_and_never_touches_the_project(services, tmp_path):
    from engine.coding.workspace import chat_worktree
    from engine.storage.trash import Trash

    repo = make_repo(tmp_path)
    conversation = chat_on(services, repo)
    worktree = asyncio.run(chat_worktree.start(services, conversation))
    (worktree.path / "app.py").write_text("print('chat')\n")
    result = asyncio.run(chat_worktree.discard(services, conversation["id"], worktree))
    assert result["branch_kept"] == ""                                  # no commit on it: the branch goes
    assert not worktree.path.exists() and chat_worktree.current(services, conversation["id"]) is None
    assert (repo / "wip.txt").read_text() == "my uncommitted work\n" and (repo / "app.py").read_text() == "print('v1')\n"
    assert worktree.branch not in git(repo, "branch", "--list")
    assert str(worktree.path) not in git(repo, "worktree", "list")
    entries = Trash.for_services(services).list(conversation["id"])
    assert entries and entries[0]["original"] == str(worktree.path)     # restorable from the trash

    # A branch with a commit not merged is kept
    second = asyncio.run(chat_worktree.start(services, conversation))
    (second.path / "feature.py").write_text("y = 2\n")
    git(second.path, "add", "feature.py")
    git(second.path, "commit", "-q", "-m", "chat work")
    result = asyncio.run(chat_worktree.discard(services, conversation["id"], second))
    assert result["branch_kept"] == second.branch and second.branch in git(repo, "branch", "--list")


def test_folder_that_is_not_a_repository_gets_a_copy(services, tmp_path):
    from engine.coding.workspace import chat_worktree

    folder = tmp_path / "plain"
    folder.mkdir()
    (folder / "a.txt").write_text("a\n")
    conversation = chat_on(services, folder)
    worktree = asyncio.run(chat_worktree.start(services, conversation))
    assert worktree.kind == "copy" and (worktree.path / "a.txt").read_text() == "a\n"
    no_folder = services.conversations.create_conversation()
    with pytest.raises(chat_worktree.ChatWorktreeError):
        asyncio.run(chat_worktree.start(services, no_folder))


def test_routes_need_confirmation_ownership_and_an_idle_chat(services, tmp_path):
    from engine.api.routes.chat import workspace as routes
    from engine.api.dependencies import require_owner

    assert any(dep.dependency is require_owner for dep in routes.router.dependencies)
    repo = make_repo(tmp_path)
    conversation = services.conversations.create_conversation(user_id="owner")
    services.conversations.update_conversation(conversation["id"], code_folder=str(repo))
    idle, busy = SimpleNamespace(is_busy=lambda _: False), SimpleNamespace(is_busy=lambda _: True)
    with pytest.raises(HTTPException) as other:
        asyncio.run(routes.start_worktree(conversation["id"], user_id="someone", services=services, runner=idle))
    assert other.value.status_code == 404
    state = asyncio.run(routes.start_worktree(conversation["id"], user_id="owner", services=services, runner=idle))
    assert state["active"] is True
    for call in (routes.merge_worktree, routes.discard_worktree):
        with pytest.raises(HTTPException) as unconfirmed:
            asyncio.run(call(conversation["id"], routes.ConfirmBody(), user_id="owner", services=services, runner=idle))
        assert unconfirmed.value.status_code == 400
        with pytest.raises(HTTPException) as running:
            asyncio.run(call(conversation["id"], routes.ConfirmBody(confirm=True), user_id="owner", services=services,
                             runner=busy))
        assert running.value.status_code == 409
    worktree_path = state["path"]
    with open(f"{worktree_path}/app.py", "w") as handle:
        handle.write("print('v3')\n")
    merged = asyncio.run(routes.merge_worktree(conversation["id"], routes.ConfirmBody(confirm=True, close=True),
                                               user_id="owner", services=services, runner=idle))
    assert merged["written"] == ["app.py"] and merged["state"]["active"] is False
    assert (repo / "app.py").read_text() == "print('v3')\n"


def test_chat_runner_two_turns_in_a_worktree(services, tmp_path):
    from engine.coding.workspace import chat_worktree

    repo = make_repo(tmp_path)
    holder = {}

    async def setup(conversation_id):
        holder["worktree"] = await chat_worktree.start(services, services.conversations.get_conversation(conversation_id))

    steps_1 = [tool_call("write_file", path="feature.py", content="print('from the chat')\n"),
               {"message": {"content": "Done."}, "done": True}]
    first, second, turn_1, turn_2, _ = two_turns(services, repo, steps_1, [tool_call("read_file", path="feature.py")],
                                                 setup=setup)
    worktree = holder["worktree"]
    assert first[-1]["type"] == "done" and second[-1]["type"] == "done"
    assert (worktree.path / "feature.py").read_text() == "print('from the chat')\n"
    assert not (repo / "feature.py").exists()                          # the user's folder is untouched
    system = turn_1[0]["messages"][0]["content"]
    assert "Isolated worktree of" in system and str(worktree.path) in system
    assert any("from the chat" in str(m.get("content")) for m in turn_2[-1]["messages"] if m.get("role") == "tool")
