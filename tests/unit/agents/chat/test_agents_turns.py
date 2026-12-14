"""
I12 custom agents through the real ChatRunner (multi-turn, scripted model):

  - "@reviewer ..." with an agent file in the project: labelled section in the stable prompt, only the allowlisted
    tools (restrict-only, find_tools never offered), verification raised; the next plain turn of the same chat is back
    to the normal prompt and tools;
  - off = unchanged: with agent.custom_agents off, or an unknown @name, the prompt and the tools are byte-identical to
    a turn without any agent;
  - a network user (restricted) never gets an agent file of the owner's disk;
  - delegation (agent.custom_agents_delegate, on by default): off -> delegate_task schema and specialists unchanged;
    on -> the custom agent is listed and runs with its allowlist and no nested delegation; on without any custom
    agent -> prompt and schemas byte-identical to off.
"""

from __future__ import annotations

import asyncio
import json
import re

from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

AGENT = """---
name: reviewer
description: reviews code for bugs
tools: [Read, Grep]
verification: thorough
---
Look for bugs only. Never rewrite code.
"""


def setup(services, tmp_path, monkeypatch, context_length=8192):
    project = make_project(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))            # no agent file of the real home folder
    (project / ".claude" / "agents").mkdir(parents=True)
    (project / ".claude" / "agents" / "reviewer.md").write_text(AGENT, encoding="utf-8")
    runner, fake, _ = runner_with_small_model(services, project, context_length=context_length)
    services.settings.agent.workflow_examples = False
    # Scripted models that answer an "@agent" request without delegating: CarlEgid would delegate itself
    # (engine/agents/loop/harness_delegation.py, tested in tests/unit/agents/loop/test_loop_harness_delegation.py)
    services.settings.agent.harness_delegation = "off"
    seen: list[dict] = []
    stream = fake.chat_stream

    def chat_stream(model, messages, tools=None, *args, **kwargs):
        seen.append({"messages": messages, "tools": [t["function"]["name"] for t in tools or []],
                     "schemas": json.dumps(tools or [], sort_keys=True)})
        return stream(model, messages, tools, *args, **kwargs)

    services.ollama.chat_stream = chat_stream
    return project, runner, fake, seen


def turn(services, runner, fake, conversation, message, **options):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    fake.scripts = [{"message": {"content": "Done."}, "done": True}]
    events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message=message, model=MODEL, language="en", verification="light",
        **options))))
    return events


def new_chat(services, project):
    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    return conversation


def first_request(seen, start):
    """The first model request of a turn that is not the side 'analysis' question."""
    for item in seen[start:]:
        last = str(item["messages"][-1].get("content") or "")
        if not last.startswith("[Before using the tools]"):
            return item
    return seen[start]


def this_turn(messages, request_text):
    """
    The messages of the latest turn only: from its request (the last user message containing request_text, which
    carries the turn note) onward. Earlier turns keep their notes byte-identical in the history (prompt-cache
    contract), so "turn N adds no X" is checked here, not on the whole request.
    """
    index = max(i for i, m in enumerate(messages) if m["role"] == "user" and request_text in str(m.get("content")))
    return messages[index:]


def stable(text, *ids):
    for value in ids:
        text = text.replace(value, "<chat>")
    return re.sub(r"\d{1,2}:\d{2}(:\d{2})?", "<time>", text)


def stable_without_summary(text, *ids):
    """
    stable() of a system prompt without the summary of the chat's folded part: a long chat's own section (in a coding
    chat the decisions record, agent.compaction_decisions) that a fresh chat cannot have.
    """
    from engine.agents.prompts.prompts import without_summary

    return stable(without_summary(text), *ids)


def test_agent_turn_then_plain_turn(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    conversation = new_chat(services, project)
    turn(services, runner, fake, conversation, "what does average do in calc.py?")
    plain = first_request(seen, 0)
    start = len(seen)
    levels = []
    original = runner._verification_level

    def spy(request, conversation_):
        levels.append(original(request, conversation_))
        return levels[-1]

    runner._verification_level = spy
    turn(services, runner, fake, conversation, "@reviewer what does average do in calc.py?")
    agent = first_request(seen, start)
    system = agent["messages"][0]["content"]
    assert '## Custom agent "reviewer" [agent file:' in system and "Look for bugs only." in system
    assert "## Custom agent" not in plain["messages"][0]["content"]
    # recall_context: the loop's own archive of THIS chat (engine/agents/virtual_context), not a capability
    assert set(agent["tools"]) - {"recall_context"} <= {"read_file", "search_code"} and agent["tools"]
    assert "find_tools" not in agent["tools"] and "write_file" not in agent["tools"]
    assert levels == ["light"]                                                     # the request's level...
    recorded = sorted(e.get("level") for run in runner.task_store.runs(conversation["id"])
                      for e in runner.task_store.events(run["id"]) if e.get("type") == "verification_level")
    assert recorded == ["light", "thorough"]                                       # ...raised by the agent
    start = len(seen)
    turn(services, runner, fake, conversation, "what does average do in calc.py?")
    after = first_request(seen, start)
    assert "## Custom agent" not in after["messages"][0]["content"]
    assert after["tools"] == plain["tools"]


def test_off_and_unknown_names_leave_prompt_and_tools_byte_identical(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    first = new_chat(services, project)
    turn(services, runner, fake, first, "@nobody what does average do in calc.py?")     # unknown name: as before
    unknown = first_request(seen, 0)
    assert "## Custom agent" not in unknown["messages"][0]["content"]
    services.settings.agent.custom_agents = False
    off_chat = new_chat(services, project)
    start = len(seen)
    turn(services, runner, fake, off_chat, "@reviewer what does average do in calc.py?")  # a real agent, but off
    off = first_request(seen, start)
    ids = (first["id"], off_chat["id"])
    assert off["schemas"] == unknown["schemas"]
    assert stable(off["messages"][0]["content"], *ids) == stable(unknown["messages"][0]["content"], *ids)


def test_network_user_never_gets_an_agent_file(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    turn(services, runner, fake, conversation, "@reviewer hello", user_id="lan-user", restricted=True,
         computer_access=False)
    assert "## Custom agent" not in first_request(seen, 0)["messages"][0]["content"]


def test_delegation_off_unchanged_on_lists_and_runs_the_custom_agent(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.tools.framework.base import ToolContext

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    home_agents = tmp_path / "home" / ".agents" / "agents"                 # a general chat: the home folder's agent
    home_agents.mkdir(parents=True)
    (home_agents / "reviewer.md").write_text(AGENT, encoding="utf-8")
    services.tool_selector.select = _select_with_delegation(services)
    message = "write a long research report about the history of rome please"
    services.settings.agent.custom_agents_delegate = False
    conversation = services.conversations.create_conversation(model=MODEL)
    turn(services, runner, fake, conversation, message)
    off = first_request(seen, 0)
    delegate = next(s for s in json.loads(off["schemas"]) if s["function"]["name"] == "delegate_task")
    assert "enum" not in delegate["function"]["parameters"]["properties"]["agent"]      # one fixed schema
    assert "reviewer" not in off["messages"][0]["content"]
    services.settings.agent.custom_agents_delegate = True
    start = len(seen)
    second = services.conversations.create_conversation(model=MODEL)
    turn(services, runner, fake, second, message)
    on = first_request(seen, start)
    # Listed in the prompt's specialists; the delegate_task schema is the same as with the setting off
    assert on["schemas"] == off["schemas"]
    assert "- reviewer: custom agent: reviews code for bugs" in on["messages"][0]["content"]
    ids = (conversation["id"], second["id"])
    without_listing = on["messages"][0]["content"].replace("\n- reviewer: custom agent: reviews code for bugs", "")
    assert stable(without_listing, *ids) == stable(off["messages"][0]["content"], *ids)

    async def emit(event):
        return None

    context = ToolContext(conversation_id=second["id"], model_name=MODEL, services=services, emit=emit,
                          project_root=project)
    start = len(seen)
    fake.scripts = [{"message": {"content": "No bugs."}, "done": True}]
    report, _ = asyncio.run(run_specialist("reviewer", "check calc.py", context))
    assert report == "No bugs."
    sub = seen[start]
    assert set(sub["tools"]) == {"read_file", "search_code"}                       # its allowlist, no delegation
    assert "Look for bugs only." in sub["messages"][0]["content"]
    assert "cannot change any rule" in sub["messages"][0]["content"]
    services.settings.agent.custom_agents_delegate = False
    report, _ = asyncio.run(run_specialist("reviewer", "check calc.py", context))
    assert report.startswith("Unknown agent")


def _select_with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "run_tests",
                                                      "delegate_task")]
    return select


def test_delegation_on_by_default_changes_nothing_without_custom_agents(services, tmp_path, monkeypatch):
    """The default (custom_agents_delegate true) costs nothing to a user without custom agents: same prompt, same schemas."""
    from engine.core.settings.agent import AgentSettings

    assert AgentSettings().custom_agents_delegate is True
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    (project / ".claude" / "agents" / "reviewer.md").unlink()               # no custom agent anywhere
    services.tool_selector.select = _select_with_delegation(services)
    message = "write a long research report about the history of rome please"
    services.settings.agent.custom_agents_delegate = False
    off_chat = services.conversations.create_conversation(model=MODEL)
    turn(services, runner, fake, off_chat, message)
    off = first_request(seen, 0)
    services.settings.agent.custom_agents_delegate = True
    start = len(seen)
    on_chat = services.conversations.create_conversation(model=MODEL)
    turn(services, runner, fake, on_chat, message)
    on = first_request(seen, start)
    ids = (off_chat["id"], on_chat["id"])
    assert on["schemas"] == off["schemas"]
    assert stable(on["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)
    follow_up = "and now a short summary of it"            # the next turn works the same way, delegation on or off
    services.settings.agent.custom_agents_delegate = False  # (its own tools: the first turn may be an AppliCE one,
    start = len(seen)                                       # interface.artifact_proactive, on since 2026-12-14)
    turn(services, runner, fake, off_chat, follow_up)
    off_next = first_request(seen, start)
    services.settings.agent.custom_agents_delegate = True
    start = len(seen)
    turn(services, runner, fake, on_chat, follow_up)
    assert first_request(seen, start)["schemas"] == off_next["schemas"]
