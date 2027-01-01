"""
enter_worktree / exit_worktree (engine/tools/code/worktree.py): the model moves the chat into its isolated worktree and
out of it through the functions of "/worktree" (engine/coding/workspace/chat_worktree.py), so the /worktree state is
the same. Refused in plan mode / for a network user / in a delegated run; keep needs no dialog, merge asks every time,
discard needs the explicit destructive confirmation; a real ChatRunner turn enters, edits in the copy and keeps it,
and the next turn works in the real folder.
"""

from __future__ import annotations

import asyncio
import shutil

import pytest

from engine.coding.workspace import chat_worktree
from engine.tools.code.worktree import EnterWorktreeTool, ExitWorktreeTool, with_exit_tool
from engine.tools.framework.base import ToolContext
from tests.unit.coding.workspace.test_project_worktree_mode import chat_on, git, make_repo

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def context_for(services, conversation, **extra) -> tuple[ToolContext, list]:
    events: list = []

    async def emit(event):
        events.append(event)

    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=chat_worktree.main_folder(services, conversation), **extra), events


def enter(context):
    return asyncio.run(EnterWorktreeTool().run({}, context))


def leave(context, action, **arguments):
    return asyncio.run(ExitWorktreeTool().run({"action": action, **arguments}, context))


# --------------------------------------------------------------------------- #
# enter_worktree
# --------------------------------------------------------------------------- #

def test_enter_moves_the_turn_into_the_copy_and_the_ui_state_follows(services, tmp_path):
    from engine.agents.chat.runner import ChatRunner

    repo = make_repo(tmp_path)
    conversation = chat_on(services, repo)
    context, events = context_for(services, conversation)
    result = enter(context)
    worktree = chat_worktree.current(services, conversation["id"])
    assert result.ok and worktree is not None and context.project_root == worktree.path
    assert "exit_worktree" in result.output and result.enable_tools == ["exit_worktree"]
    assert chat_worktree.status(services, conversation)["active"] is True               # what /worktree shows
    assert ChatRunner(services)._code_folder(conversation) == worktree.path             # the next turns too
    assert any(e.type == "status" for e in events)
    assert enter(context).ok and chat_worktree.current(services, conversation["id"]).path == worktree.path


def test_enter_is_refused_in_plan_mode_for_network_users_and_delegated_runs(services, tmp_path):
    repo = make_repo(tmp_path)
    conversation = chat_on(services, repo)
    for extra in ({"plan_mode": True}, {"restricted": True}, {"delegation_depth": 1}):
        context, _ = context_for(services, conversation, **extra)
        assert not enter(context).ok
    assert chat_worktree.current(services, conversation["id"]) is None
    plain = services.conversations.create_conversation()                               # no code folder open
    context, _ = context_for(services, plain)
    assert "open_project" in enter(context).output


# --------------------------------------------------------------------------- #
# exit_worktree
# --------------------------------------------------------------------------- #

def test_exit_keep_leaves_the_copy_as_it_is_and_enter_resumes_it(services, tmp_path):
    from engine.agents.chat.runner import ChatRunner

    repo = make_repo(tmp_path)
    conversation = chat_on(services, repo)
    context, _ = context_for(services, conversation)
    enter(context)
    worktree = chat_worktree.current(services, conversation["id"])
    (worktree.path / "app.py").write_text("print('v2')\n")
    result = leave(context, "keep")
    assert result.ok and context.project_root == repo
    assert (repo / "app.py").read_text() == "print('v1')\n"                              # the real folder: untouched
    state = chat_worktree.status(services, conversation)
    assert state["active"] and state["left"] and [c["path"] for c in state["changes"]] == ["app.py"]
    assert ChatRunner(services)._code_folder(conversation) == repo                       # next turns: the real folder
    assert not leave(context, "keep").ok                                                 # already out
    enter(context)                                                                       # back into the same copy
    assert context.project_root == worktree.path and (worktree.path / "app.py").read_text() == "print('v2')\n"
    assert chat_worktree.status(services, conversation)["left"] is False


def test_exit_merge_writes_the_changes_and_closes_the_copy(services, tmp_path):
    repo = make_repo(tmp_path)
    conversation = chat_on(services, repo)
    context, _ = context_for(services, conversation)
    enter(context)
    worktree = chat_worktree.current(services, conversation["id"])
    (worktree.path / "app.py").write_text("print('v2')\n")
    result = leave(context, "merge")
    assert result.ok and "Merged 1 files" in result.output and context.project_root == repo
    assert (repo / "app.py").read_text() == "print('v2')\n" and (repo / "wip.txt").exists()
    assert chat_worktree.current(services, conversation["id"]) is None and not worktree.path.exists()


def test_exit_merge_conflict_changes_nothing(services, tmp_path):
    repo = make_repo(tmp_path)
    conversation = chat_on(services, repo)
    context, _ = context_for(services, conversation)
    enter(context)
    worktree = chat_worktree.current(services, conversation["id"])
    (worktree.path / "app.py").write_text("print('copy')\n")
    (repo / "app.py").write_text("print('user')\n")                                     # the user changed it meanwhile
    result = leave(context, "merge")
    assert not result.ok and (repo / "app.py").read_text() == "print('user')\n"
    assert chat_worktree.current(services, conversation["id"]) is not None


def test_exit_discard_needs_the_explicit_confirmation(services, tmp_path):
    repo = make_repo(tmp_path)
    conversation = chat_on(services, repo)
    context, _ = context_for(services, conversation)
    enter(context)
    worktree = chat_worktree.current(services, conversation["id"])
    asked = []

    async def confirm(conversation_id, tool_name, arguments, summary, preview, emit):
        asked.append(preview)
        return answer

    services.permissions.confirm_destructive = confirm
    answer = "denied"
    assert not leave(context, "discard").ok and worktree.path.is_dir()                  # refused: nothing removed
    answer = "confirmed"
    result = leave(context, "discard")
    assert result.ok and not worktree.path.exists() and len(asked) == 2
    assert chat_worktree.current(services, conversation["id"]) is None
    assert (repo / "wip.txt").read_text() == "my uncommitted work\n" and context.project_root == repo
    git(repo, "status")                                                                  # the repository is fine


def test_permission_rules_of_each_action(services, tmp_path):
    repo = make_repo(tmp_path)
    conversation = chat_on(services, repo)
    context, _ = context_for(services, conversation)
    tool = ExitWorktreeTool()
    assert tool.permission_plan({"action": "keep"}, context).skip                        # changes nothing on disk
    assert tool.permission_plan({"action": "discard"}, context).confirms_itself          # the destructive dialog
    merge = {"action": "merge"}
    assert tool.always_confirm(merge, context) and tool.requires_confirmation(merge, context)
    assert not tool.always_confirm({"action": "discard"}, context)
    enter(context)
    (chat_worktree.current(services, conversation["id"]).path / "app.py").write_text("print('v3')\n")
    assert "modified: app.py" in tool.permission_plan({"action": "merge"}, context).summary
    policies = services.settings.agent.permissions
    assert policies["enter_worktree"] == "ask" and policies["exit_worktree"] == "ask"
    for cls in (EnterWorktreeTool, ExitWorktreeTool):
        assert cls.owner_only and not cls.read_only


def test_the_way_out_is_offered_only_inside_a_worktree(services):
    tools = [services.tools.get("read_file")]
    assert with_exit_tool(services, tools, False) == tools
    assert [t.name for t in with_exit_tool(services, tools, True)] == ["read_file", "exit_worktree"]


def test_tools_carry_the_coding_feature(services):
    from engine.tools.framework.catalogue import feature_of

    assert feature_of(services.tools.get("enter_worktree")) == "coding"
    assert feature_of(services.tools.get("exit_worktree")) == "coding"


# --------------------------------------------------------------------------- #
# Through the real ChatRunner: enter, edit in the copy, exit keep; the next turn works
# --------------------------------------------------------------------------- #

def test_chat_turn_enters_edits_keeps_then_the_next_turn_works(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, runner_with_small_model
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    repo = make_repo(tmp_path)
    runner, fake, _ = runner_with_small_model(services, repo, enabled=False)
    services.settings.agent.harness_delegation = "off"

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("read_file", "write_file", "enter_worktree")]

    services.tool_selector.select = select
    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(repo))
    services.permissions.set_policy("enter_worktree", "auto")
    seen_tools: list[list[str]] = []
    stream = fake.chat_stream

    def chat_stream(model, messages, tools=None, *args, **kwargs):
        seen_tools.append([t["function"]["name"] for t in tools or []])
        return stream(model, messages, tools, *args, **kwargs)

    services.ollama.chat_stream = chat_stream
    fake.scripts = [call("enter_worktree"), call("read_file", path="app.py"),
                    call("write_file", path="app.py", content="print('v2')\n"), call("exit_worktree", action="keep"),
                    {"message": {"content": "Changed app.py in the isolated worktree and kept it."}, "done": True}]
    events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message="In an isolated worktree change app.py to print v2",
        model=MODEL, language="en", verification="off"))))
    worktree = chat_worktree.current(services, conversation["id"])
    assert worktree is not None and worktree.left
    assert (worktree.path / "app.py").read_text() == "print('v2')\n"                     # edited inside the copy
    assert (repo / "app.py").read_text() == "print('v1')\n"                              # never in the real folder
    results = {e["name"]: e["ok"] for e in events if e.get("type") == "tool_result"}
    assert results == {"enter_worktree": True, "read_file": True, "write_file": True, "exit_worktree": True}
    assert any("exit_worktree" in names for names in seen_tools)                         # enabled by enter_worktree
    assert not any(e.get("type") == "permission_request" for e in events)                # keep: no dialog
    fake.scripts = [call("read_file", path="app.py"),
                    {"message": {"content": "app.py still prints v1 here."}, "done": True}]
    second = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message="What does app.py print now?", model=MODEL, language="en",
        verification="off"))))
    read = next(e for e in second if e.get("type") == "tool_result" and e["name"] == "read_file")
    assert "v1" in read["output"]                                                        # the real folder again
    assert any(e.get("type") == "done" for e in second)
    assert services.conversations.list_messages(conversation["id"])[-1]["content"].startswith("app.py still")
    assert chat_worktree.status(services, conversation)["left"] is True                  # /worktree still shows it
