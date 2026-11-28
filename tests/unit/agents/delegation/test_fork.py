"""
Forks (T23: delegate_task fork=true, engine/agents/delegation/fork.py), through the real ChatRunner:

  - the fork's first request is the main loop's last request byte for byte (messages, tool definitions, options)
    plus the delegate_task call and the fork's task: the prompt cache serves the shared part;
  - a fork cannot delegate (its delegate_task / delegate_parallel calls are refused), the main turn gets its report;
  - with background=true the fork extends the request the main agent had made when it asked, though it runs later;
  - a continued fork (agent.delegation_resume) is restored from disk with its prefix in a later turn.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.agents.delegation import background, fork
from tests.unit.agents.chat.test_background_wake_turns import idle
from tests.unit.agents.chat.test_workflow_examples import call
from tests.unit.agents.delegation.test_background_agents import background_chat, request
from tests.support.reliability_chat import drain

TASK = "Summarise what calc.py does in one sentence"
REPORT = "calc.py computes averages of lists of numbers."


def recording(services):
    """Every model request: messages, tool definitions and options as the backend got them (serialised at once)."""
    requests = []
    stream = services.ollama.chat_stream

    def chat_stream(model, messages, tools=None, *args, **kwargs):
        requests.append({"messages": json.dumps(messages, ensure_ascii=False),
                         "count": len(messages), "tools": json.dumps(tools or [], ensure_ascii=False),
                         "options": json.dumps(kwargs.get("options") or {}, sort_keys=True), "raw": messages})
        return stream(model, messages, tools, *args, **kwargs)

    services.ollama.chat_stream = chat_stream
    return requests


def fork_chat(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = background_chat(services, tmp_path, monkeypatch)

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("read_file", "search_code", "delegate_task")]

    services.tool_selector.select = select
    return runner, fake, chat, recording(services)


def is_fork(item) -> bool:
    return fork.FORK_NOTE.split("{task}")[0] in item["messages"]


def extends(child, parent) -> bool:
    """child's messages start with parent's, byte for byte (the JSON text of the list without its closing bracket)."""
    return child["messages"].startswith(parent["messages"][:-1] + ", ")


def test_a_fork_extends_the_parent_request_byte_for_byte(services, tmp_path, monkeypatch):
    runner, fake, chat, requests = fork_chat(services, tmp_path, monkeypatch)

    async def scenario():
        fake.scripts = [call("read_file", path="calc.py"),
                        call("delegate_task", agent="fork", task=TASK, fork=True),
                        call("delegate_task", agent="researcher", task="nested"),     # the fork tries to delegate
                        {"message": {"content": REPORT}, "done": True},
                        {"message": {"content": "The fork says: averages."}, "done": True}]
        return await drain(runner.stream_turn(request(chat, "Read calc.py, then fork a summary of it")))

    events = asyncio.run(scenario())
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    first_fork = next(index for index, item in enumerate(requests) if is_fork(item))
    parent, child = requests[first_fork - 1], requests[first_fork]
    assert not is_fork(parent) and extends(child, parent)                   # byte-exact prefix
    assert child["tools"] == parent["tools"] and child["options"] == parent["options"]
    extra = child["raw"][parent["count"]:]
    assert extra[0]["role"] == "assistant" and extra[0]["tool_calls"][0]["function"]["name"] == "delegate_task"
    assert extra[1] == {"role": "tool", "tool_name": "delegate_task", "content": fork.FORK_NOTE.format(task=TASK)}
    second = requests[first_fork + 1]                                        # its refused delegation, then its report
    assert is_fork(second) and fork.REFUSAL in second["messages"] and extends(second, child)
    messages = services.conversations.list_messages(chat["id"])
    result = [m for m in messages if m["role"] == "tool" and m.get("tool_name") == "delegate_task"][-1]
    assert "agent fork" in result["content"] and REPORT in result["content"]
    assert messages[-1]["content"] == "The fork says: averages."


def test_a_background_fork_extends_the_request_of_its_call(services, tmp_path, monkeypatch):
    runner, fake, chat, requests = fork_chat(services, tmp_path, monkeypatch)

    async def scenario():
        fake.scripts = [call("delegate_task", agent="fork", task=TASK, fork=True, background=True),
                        call("read_file", path="calc.py"),                            # the main turn goes on
                        {"message": {"content": "A fork works on the summary."}, "done": True},
                        {"message": {"content": REPORT}, "done": True},               # the fork, after the turn
                        {"message": {"content": "The fork finished: averages."}, "done": True}]   # woken turn
        first = await drain(runner.stream_turn(request(chat, "Fork a summary of calc.py in the background")))
        await idle(services, runner, chat)
        return first

    events = asyncio.run(scenario())
    assert events[-1]["type"] == "done"
    first_fork = next(index for index, item in enumerate(requests) if is_fork(item))
    assert first_fork >= 3                                                   # after the main turn's three requests
    assert extends(requests[first_fork], requests[0]) and requests[first_fork]["tools"] == requests[0]["tools"]
    task = services.background_tasks.tasks(chat["id"])[0]
    assert task.command == "fork-1" and task.label == f"fork: {TASK}" and task.status == "exited"
    woken = requests[first_fork + 1]
    assert "[Background agent finished] 'fork: " in woken["messages"] and REPORT in woken["messages"]


def test_a_fork_cannot_delegate_and_needs_a_request_to_fork():
    from engine.tools.orchestration.delegation import DelegateParallelTool, DelegateTaskTool

    settings = SimpleNamespace(agent=SimpleNamespace(max_tool_output_chars=4000))
    context = SimpleNamespace(fork=True, services=SimpleNamespace(settings=settings), delegation_depth=1)
    refused = asyncio.run(DelegateTaskTool().run({"agent": "researcher", "task": "x"}, context))
    parallel = asyncio.run(DelegateParallelTool().run({"tasks": [{"agent": "researcher", "task": "x"}]}, context))
    assert not refused.ok and fork.REFUSAL in refused.output and not parallel.ok and fork.REFUSAL in parallel.output
    turn = SimpleNamespace(main_loop=SimpleNamespace(_last_request=None))
    assert "nothing to fork" in fork.fork_state(SimpleNamespace(delegation=turn, delegation_depth=0), {})
    assert "only the main agent" in fork.fork_state(SimpleNamespace(delegation=turn, delegation_depth=1), {})
    assert background.BackgroundAgents.refusal("fork", SimpleNamespace(plan_mode=True, delegation_depth=0))


def test_a_fork_is_continued_in_a_later_turn_from_disk(services, tmp_path, monkeypatch):
    runner, fake, chat, requests = fork_chat(services, tmp_path, monkeypatch)

    async def scenario():
        fake.scripts = [call("delegate_task", agent="fork", task=TASK, fork=True),
                        {"message": {"content": REPORT}, "done": True},
                        {"message": {"content": "Done."}, "done": True}]
        await drain(runner.stream_turn(request(chat, "Fork a summary of calc.py")))
        before = len(requests)
        fake.scripts = [call("delegate_task", agent="fork", task="And in Italian?", **{"continue": "fork-1"}),
                        {"message": {"content": "calc.py calcola medie."}, "done": True},
                        {"message": {"content": "Fatto."}, "done": True}]
        await drain(runner.stream_turn(request(chat, "Ask the fork for it in Italian")))
        return before

    before = asyncio.run(scenario())
    forks = [item for item in requests if is_fork(item)]
    first, continued = forks[0], next(item for item in requests[before:] if is_fork(item))
    assert extends(continued, first) and continued["tools"] == first["tools"]
    assert continued["raw"][-1] == {"role": "user", "content": "[Follow-up from the main agent] And in Italian?"}


def test_a_named_domain_agent_is_never_forked():
    """Live 2026-11-14: agent="football" with fork=true ran a fork without the football tools (a script with invented
    odds): a named domain agent runs with its own tools, the fork flag is dropped; a built-in name still forks."""
    from engine.tools.orchestration.delegation import names_domain_agent

    assert names_domain_agent("football") is True
    assert names_domain_agent("chemistry") is True
    assert names_domain_agent("coder") is False
    assert names_domain_agent("") is False
