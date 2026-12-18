"""
Tests of the plan mode ("Plan first"): read-only declaration of the tools, tools of a
plan turn, refusal of the other tools in the agent loop, prompt, plan attachment,
approved plan as the task of a normal turn, per-chat switch and plan API.
"""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

PLAN_TEXT = """## Goal
Add a --verbose flag.
## Files involved
- cli.py - parse the flag
## Steps
1. Add the argument to the parser.
2. Pass it to run().
## Risks
None.
## Verification
Run the tests."""


def test_read_only_is_explicit_with_a_safe_default():
    from engine.tools.framework.base import Tool
    from engine.tools.framework.registry import ToolRegistry

    assert Tool.read_only is False
    tools = {tool.name: tool for tool in ToolRegistry().all()}
    for name in ("read_file", "list_directory", "search_code", "find_files", "file_outline", "code_navigation",
                 "git_status", "git_diff", "git_log", "web_search", "fetch_webpage", "find_tools", "ask_user"):
        assert tools[name].read_only, name
    for name in ("write_file", "edit_file", "multi_edit", "run_shell", "run_python", "shell_session", "python_session",
                 "run_tests", "install_package", "send_email", "git_commit", "delegate_task", "generate_image",
                 "remember", "update_working_memory", "open_project", "try_candidates", "ocr_document"):
        assert not tools[name].read_only, name


def test_plan_tools_keep_only_read_only_ones(services):
    from engine.agents.modes.plan_mode import plan_tools

    selected = services.tools.select(["write_file", "read_file", "run_shell", "web_search"])
    names = {tool.name for tool in plan_tools(services, selected, computer_access=True)}
    assert {"read_file", "web_search", "search_code", "git_diff"} <= names
    assert not names & {"write_file", "run_shell"}
    # Assistant limited to some tools: nothing outside its list
    limited = plan_tools(services, services.tools.select(["read_file"]), True, allowed={"read_file"})
    assert [tool.name for tool in limited] == ["read_file"]
    # Without computer access the code tools stay out (git is in the "code" group)
    assert "git_status" not in {t.name for t in plan_tools(services, [], computer_access=False)}


def make_loop(services, tool_names, plan_mode=True):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                          plan_mode=plan_mode)
    model = SimpleNamespace(name="m", has_tools=True, has_thinking=False, has_vision=False)

    async def prompt():
        return "system"

    tools = [services.tools.get(name) for name in tool_names]
    return AgentLoop(services, AgentConfig(model=model, tools=tools), EphemeralTranscript("task", 4096), context, prompt), context


def test_agent_loop_refuses_writing_tools_in_plan_mode(services):
    loop, context = make_loop(services, ["read_file", "write_file"])
    target = context.workspace / "outputs" / "plan.txt"
    result, _ = asyncio.run(loop._run_tool_safely({"id": "1", "name": "write_file",
                                                   "arguments": {"path": str(target), "content": "x"}}))
    assert not result.ok and "PLAN MODE" in result.output and not target.exists()
    # A tool that is not even offered gets the same explanation (not "tool not available")
    result, _ = asyncio.run(loop._run_tool_safely({"id": "2", "name": "run_shell", "arguments": {"command": "touch /tmp/x"}}))
    assert "PLAN MODE" in result.output
    # Read-only tools work
    (context.workspace / "notes.txt").write_text("hello", encoding="utf-8")
    result, _ = asyncio.run(loop._run_tool_safely({"id": "3", "name": "read_file", "arguments": {"path": "notes.txt"}}))
    assert result.ok and "hello" in result.output
    # find_tools cannot enable writing tools in plan mode
    loop._enable_tools(["write_file", "search_code"])
    assert "search_code" in context.active_tools and "write_file" in context.active_tools  # write_file was offered already
    loop2, context2 = make_loop(services, ["read_file"])
    loop2._enable_tools(["edit_file", "search_code"])
    assert "search_code" in context2.active_tools and "edit_file" not in context2.active_tools


def test_without_plan_mode_nothing_changes(services):
    loop, context = make_loop(services, ["write_file"], plan_mode=False)
    target = context.workspace / "outputs" / "free.txt"
    result, _ = asyncio.run(loop._run_tool_safely({"id": "1", "name": "write_file",
                                                   "arguments": {"path": str(target), "content": "x"}}))
    assert result.ok and target.read_text() == "x"


def test_prompt_and_plan_helpers(tmp_path):
    from engine.agents.modes.plan_mode import APPROVED_PLAN_PREFIX, approved_plan_message, looks_like_plan
    from engine.agents.prompts.prompts import PromptContext, build_orchestrator_prompt

    base = dict(model_name="m", model_has_vision=False, model_has_tools=True, workspace=tmp_path, computer_access=True)
    assert "PLAN MODE" in build_orchestrator_prompt(PromptContext(**base, plan_mode=True, coding_task=True)).stable
    assert "PLAN MODE" not in build_orchestrator_prompt(PromptContext(**base)).stable
    assert looks_like_plan(PLAN_TEXT)
    assert not looks_like_plan("Which file do you mean?")
    assert approved_plan_message(PLAN_TEXT).startswith(APPROVED_PLAN_PREFIX)
    assert approved_plan_message(approved_plan_message(PLAN_TEXT)) == approved_plan_message(PLAN_TEXT)   # no double prefix


def test_chat_runner_plan_attachment_and_approved_plan(services):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.agents.modes.plan_mode import APPROVED_PLAN_PREFIX

    runner = ChatRunner(services)
    conversation = runner._prepare_conversation(ChatTurnRequest(conversation_id=None, message="x", plan_mode=True))
    assert services.conversations.get_conversation(conversation["id"])["plan_mode"] is True    # remembered per chat
    services.conversations.add_message(conversation["id"], "assistant", PLAN_TEXT)
    events = []

    async def emit(event):
        events.append(event)

    asyncio.run(runner._attach_plan(conversation["id"], PLAN_TEXT, emit))
    last = services.conversations.list_messages(conversation["id"])[-1]
    plan = last["attachments"][0]
    assert plan["kind"] == "plan" and plan["status"] == "pending" and plan["message_id"] == last["id"]
    assert events[0].type == "attachment"
    # A question is not a plan: no card
    asyncio.run(runner._attach_plan(conversation["id"], "Which file?", emit))
    assert len(events) == 1
    # Approving: the plan becomes the task of a normal turn
    approved = ChatTurnRequest(conversation_id=conversation["id"], message=PLAN_TEXT, plan_mode=True, plan_approved=True)
    assert runner._record_user_message(approved, conversation["id"]).startswith(APPROVED_PLAN_PREFIX)


@pytest.fixture()
def client(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def test_plan_api_and_switch(client):
    from engine.agents.modes.plan_mode import plan_attachment

    services = client.app.state.services
    chat = client.post("/api/conversations", json={}).json()
    assert chat["plan_mode"] is False
    assert client.patch(f"/api/conversations/{chat['id']}", json={"plan_mode": True}).json()["plan_mode"] is True
    message = services.conversations.add_message(chat["id"], "assistant", PLAN_TEXT)
    plan = plan_attachment(PLAN_TEXT, message["id"])
    services.conversations.append_attachment(message["id"], plan)

    url = f"/api/plans/{message['id']}/{plan['id']}"
    edited = client.patch(url, json={"text": "1. one\n2. two"})
    assert edited.status_code == 200 and edited.json()["text"] == "1. one\n2. two"
    assert client.patch(url, json={"status": "approved"}).json()["status"] == "approved"
    saved = services.conversations.get_message(message["id"])["attachments"][0]
    assert saved["status"] == "approved" and saved["text"] == "1. one\n2. two"
    assert client.patch(url, json={"status": "done"}).status_code == 400
    assert client.patch(url, json={"text": "  "}).status_code == 400
    assert client.patch(f"/api/plans/{message['id']}/missing", json={"status": "discarded"}).status_code == 404

    # Another user's chat: not found
    token = client.post("/api/auth/register", json={"username": "altro", "password": "segreta123-test-passphrase"}).json()["token"]
    assert client.patch(url, json={"status": "discarded"}, headers={"Authorization": f"Bearer {token}"}).status_code == 404
