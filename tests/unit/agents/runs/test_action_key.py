"""
The idempotency key of a side-effecting call (engine/agents/runs/task_store/common.py action_key, T40): one action
whatever its spelling, so a resumed turn recognises what it already did. The behaviour through a whole crash and
resume is tested in tests/integration/robustness/test_resume_side_effects.py.
"""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

from engine.agents.runs import task_store as ts
from engine.tools.framework.base import ToolContext


def _context(services, folder):
    async def emit(event):
        return None
    return ToolContext(conversation_id="c1", model_name="m", services=services, emit=emit, project_root=folder)


def test_paths_and_defaults_make_one_key(services, tmp_path):
    context = _context(services, tmp_path)
    write = services.tools.get("write_file")
    key = ts.action_key("write_file", {"path": "app.py", "content": "x"}, write, context)
    for same in ({"path": "./app.py", "content": "x"}, {"path": str(tmp_path / "app.py"), "content": "x"},
                 {"path": "sub/../app.py", "content": "x"}):
        assert ts.action_key("write_file", same, write, context) == key
    for other in ({"path": "app.py", "content": "y"}, {"path": "other.py", "content": "x"}):
        assert ts.action_key("write_file", other, write, context) != key
    assert key != ts.action_signature("write_file", {"path": "app.py", "content": "x"})


def test_run_shell_ignores_its_time_limit_and_resolves_its_folder(services, tmp_path):
    (tmp_path / "sub").mkdir()
    context = _context(services, tmp_path)
    shell = services.tools.get("run_shell")
    key = ts.action_key("run_shell", {"command": "make deploy"}, shell, context)
    assert ts.action_key("run_shell", {"command": "make deploy ", "timeout_s": 600, "cwd": "."}, shell, context) == key
    assert ts.action_key("run_shell", {"command": "make deploy", "cwd": "sub"}, shell, context) != key
    assert ts.action_key("run_shell", {"command": "make deploy", "network": True}, shell, context) != key
    assert ts.action_key("run_shell", {"command": "make clean"}, shell, context) != key


def test_git_push_names_the_branch_it_pushes(services, tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "feat/x", str(tmp_path)], check=True)
    context = _context(services, tmp_path)
    push = services.tools.get("git_push")
    key = ts.action_key("git_push", {}, push, context)
    assert ts.action_key("git_push", {"branch": "feat/x", "remote": "origin", "repo": "."}, push, context) == key
    assert ts.action_key("git_push", {"branch": "feat/y"}, push, context) != key
    assert ts.action_key("git_push", {"remote": "upstream"}, push, context) != key


def test_head_branch_without_a_git_process(tmp_path):
    from engine.tools.git.git.git_push import head_branch

    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "feat/x", str(repo)], check=True)
    (repo / "pkg").mkdir()
    assert head_branch(repo) == "feat/x" and head_branch(repo / "pkg") == "feat/x"
    for args in (("-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "a"),
                 ("worktree", "add", "-q", "-b", "feat/y", str(tmp_path / "linked"))):
        subprocess.run(["git", *args], cwd=repo, check=True)
    assert head_branch(tmp_path / "linked") == "feat/y"                      # .git is a file naming its git folder
    subprocess.run(["git", "checkout", "-q", "--detach"], cwd=repo, check=True)
    assert head_branch(repo) == "" and head_branch(tmp_path / "nowhere") == ""


def test_without_a_tool_or_on_errors_the_exact_signature(services, tmp_path):
    arguments = {"path": "app.py"}
    assert ts.action_key("write_file", arguments, None, None) == ts.action_signature("write_file", arguments)

    class Broken:
        input_schema = {"properties": {}}
        path_scope = "file_write"

        def target_paths(self, arguments, context):
            raise ValueError("bad path")
    assert ts.action_key("x", arguments, Broken(), _context(services, tmp_path)) == ts.action_signature("x", arguments)


def test_keys_are_recorded_only_with_the_switch_on(services, tmp_path):
    chat = services.conversations.create_conversation()
    store = ts.TaskStore(services.database)
    run_id = store.begin_run(chat["id"], None, request_text="write it")
    recorder = ts.TaskRecorder(store, run_id, chat["id"], context=_context(services, tmp_path))
    write = services.tools.get("write_file")
    call = {"id": "c1", "name": "write_file", "arguments": {"path": "./a.txt", "content": "x"}}
    recorder.side_effect_starting(call, write)
    assert store.state(run_id)["pending_side_effects"][0]["key"] == ts.action_key(
        "write_file", {"path": "a.txt", "content": "x"}, write, recorder.context)
    recorder.tool_finished(call, SimpleNamespace(output="written", ok=True), tool=write)
    done = store.state(run_id)["side_effects"][0]
    assert done["key"] and done["signature"] == ts.action_signature("write_file", call["arguments"])
    assert ts.keys_of({done["signature"]: done}) == {done["key"]} and ts.keys_of([{"signature": "s"}]) == set()
    assert ts.keys_of({done["signature"]: done}, "write_file") == {done["key"]}
    assert ts.keys_of({done["signature"]: done}, "read_file") == set()     # another tool's call computes no key

    services.settings.agent.resume_equivalent_actions = False
    recorder.side_effect_starting({"id": "c2", "name": "write_file", "arguments": {"path": "b.txt"}}, write)
    assert "key" not in store.state(run_id)["pending_side_effects"][0]     # entries exactly as before


def test_restore_drops_a_running_call_done_under_another_spelling():
    loop = SimpleNamespace()
    state = {"side_effects": [{"signature": "write_file:a", "key": "k1"}],
             "pending_side_effects": [{"signature": "write_file:b", "key": "k1"},
                                      {"signature": "git_push:c", "key": "k2"}, {"signature": "old:d"}]}
    ts.restore_into_loop(loop, {"state": state})
    assert set(loop.completed_actions) == {"write_file:a"}
    assert set(loop.unknown_outcome_actions) == {"git_push:c", "old:d"}
