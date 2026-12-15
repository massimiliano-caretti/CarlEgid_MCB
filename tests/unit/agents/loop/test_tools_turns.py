"""
I4 / I16 through the real ChatRunner (two turns of the same chat, fake model, no Ollama):
  - settings off (default): the requests sent to the model are byte-identical to a run without the turn-tools hook;
  - agent.helper_tools on: run_helper is offered from the FIRST request of a coding turn and its schema never changes
    inside the turn (helpers are listed in results), a helper is created and run, the next turn starts clean;
  - agent.code_mode on: one code_mode call batches inner calls, each through the permission path (a denied inner call
    is denied, an edit inside the script is refused and nothing is written), one tool result in the transcript;
  - agent.code_mode_programs on (A63-09): the same code_mode schema, one note per chat, a declared program's parallel
    calls through the permission path, an undeclared script refused.
"""

from __future__ import annotations

import asyncio
import copy
import difflib
import json
import re
from types import SimpleNamespace

from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.framework.base import ToolResult

MODEL = "m-turn-tools"
REQUEST = "Fix the bug in pkg/lib.py: parse must strip the text. Then run the tests."


class RecordingModel:
    """Fake Ollama: per-turn scripted steps, then a final text; records messages AND tool schemas of every request."""

    def __init__(self):
        self.scripts: list[dict] = []
        self.requests: list[dict] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.requests.append({"messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools)})
        last = str(messages[-1]["content"]) if messages else ""
        if last.startswith("[Before using the tools]"):
            chunk = {"message": {"content": "Analysis: look at lib.py."}, "done": True}
        elif self.scripts:
            chunk = self.scripts.pop(0)
        else:
            chunk = {"message": {"content": "Done."}, "done": True}

        async def stream():
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        return {"content": ""}


def tool_call(tool: str, **arguments) -> dict:
    return {"message": {"content": "", "tool_calls": [{"function": {"name": tool, "arguments": arguments}}]}, "done": True}


def offline_runner(services, context_length=8192):
    from engine.agents.chat.runner import ChatRunner

    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=context_length, parameter_size="7.6B")
    fake = RecordingModel()

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": context_length}

    async def select(*args, **kwargs):
        return [services.tools.get(n) for n in ("read_file", "search_code", "write_file", "run_tests")]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.lessons = None
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    services.ollama.embed = nothing
    return ChatRunner(services), fake


async def drain(stream):
    return [json.loads(sse[6:]) async for sse in stream]


def make_project(tmp_path):
    project = tmp_path / "proj"
    (project / "pkg").mkdir(parents=True)
    (project / "pkg" / "__init__.py").write_text("")
    (project / "pkg" / "lib.py").write_text("def parse(text):\n    return text\n")
    return project


def two_turns(services, project, scripts_1, scripts_2, context_length=8192):
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake = offline_runner(services, context_length)

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        fake.scripts = list(scripts_1)
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=REQUEST,
                                                               model=MODEL, language="en", verification="off")))
        turn_1 = list(fake.requests)
        fake.scripts = list(scripts_2)
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"],
                                                                message="Now fix the bug in parse for empty text too.",
                                                                model=MODEL, language="en", verification="off")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return first, second, turn_1, fake.requests[len(turn_1):], conversation["id"]

    return asyncio.run(scenario())


def names(request) -> list[str]:
    return [tool["function"]["name"] for tool in request["tools"] or []]


def assert_clean(events):
    assert events[-1]["type"] == "done"
    assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]


def stable_view(requests, chat_id: str):
    """What the prompt cache sees, minus what differs between two chats by nature (clock times, the chat's id)."""
    view = []
    for request in requests:
        messages = [{"role": m["role"], "content": re.sub(r"\d{1,2}:\d{2}(:\d{2})?", "HH:MM",
                                                          str(m.get("content")).replace(chat_id, "<chat>")),
                     "tool_calls": m.get("tool_calls")}
                    for m in request["messages"]]
        view.append({"tools": request["tools"], "messages": messages})
    return view


def test_off_by_default_requests_are_unchanged(services, tmp_path, monkeypatch, frozen_clock):
    from engine.agents.loop import turn_tools

    assert services.settings.agent.helper_tools is False and services.settings.agent.code_mode is False
    services.settings.agent.think_tool = "off"       # the think tool (auto for this non-thinking model) has its own tests
    steps = [tool_call("read_file", path="pkg/lib.py"), {"message": {"content": "Looked."}, "done": True}]
    project = make_project(tmp_path)
    first, second, turn_1, turn_2, chat_a = two_turns(services, project, steps, [])
    assert_clean(first) and assert_clean(second)
    for request in turn_1 + turn_2:
        assert "run_helper" not in names(request) and "code_mode" not in names(request)
    # The same two turns (new chat, same project) with the hook removed entirely: the same requests
    monkeypatch.setattr(turn_tools, "offer_turn_tools", lambda loop: None)
    _, _, again_1, again_2, chat_b = two_turns(services, project, steps, [])
    assert [r["tools"] for r in again_1 + again_2] == [r["tools"] for r in turn_1 + turn_2]
    assert len(again_1 + again_2) == len(turn_1 + turn_2)
    for left, right in zip(stable_view(again_1 + again_2, chat_b), stable_view(turn_1 + turn_2, chat_a)):
        assert len(left["messages"]) == len(right["messages"])
        for a, b in zip(left["messages"], right["messages"]):
            assert a == b, "\n".join(difflib.unified_diff(str(b["content"]).splitlines(), str(a["content"]).splitlines(),
                                                          lineterm="", n=0))[:3000]


def test_helper_tools_on_two_turns(services, tmp_path, monkeypatch):
    from engine.tools.code import helpers as helper_tools
    from engine.sandbox.core import SandboxRun

    services.settings.agent.helper_tools = True
    services.permissions.set_policy("run_helper", "auto")
    ran = []

    async def fake_sandbox(plan, command, cwd, timeout_s, **kwargs):
        ran.append((plan.writable, command[-1]))
        return SandboxRun(0, "1 failures\nFAILED test_x", plan, "", [], 0.1)

    monkeypatch.setattr("engine.sandbox.core.runner.run_sandboxed", fake_sandbox)
    monkeypatch.setattr(helper_tools, "helper_plan", lambda context, out, readable, cwd, timeout: SimpleNamespace(
        writable=[str(out)], isolated=True, describe=lambda: {}))
    code = "import sys\nprint(open(sys.argv[1]).read().count('FAILED'), 'failures')\n"
    steps = [tool_call("run_helper", action="create", name="count_failed", code=code, purpose="count FAILED lines"),
             tool_call("run_helper", action="run", name="count_failed", args=["build.log"]),
             {"message": {"content": "The helper found 1 failure."}, "done": True}]
    project = make_project(tmp_path)
    first, second, turn_1, turn_2, conversation_id = two_turns(
        services, project, steps, [tool_call("run_helper", action="list"), {"message": {"content": "ok"}, "done": True}])
    assert_clean(first) and assert_clean(second)
    # Offered from the FIRST request of the turn, schema byte-identical in every request (prompt-cache contract)
    schemas = [json.dumps(r["tools"], sort_keys=True) for r in turn_1]
    assert "run_helper" in names(turn_1[0]) and len(set(schemas)) == 1
    assert ran and ran[0][1] == "build.log" and ran[0][0][0].endswith("helpers/out/count_failed")
    results = [m["content"] for m in turn_1[-1]["messages"] if m["role"] == "tool"]
    assert any("count_failed: count FAILED lines" in text for text in results)          # listed in the RESULT
    assert any("not verification evidence" in text for text in results)
    # Second turn: a fresh helper set (the previous turn's helpers are gone)
    later = [m["content"] for m in turn_2[-1]["messages"] if m["role"] == "tool"]
    assert any("No helpers defined in this turn" in text for text in later)
    workspace = services.settings.paths.workspace_dir / conversation_id / "helpers"
    assert not (workspace / "code" / "count_failed.py").exists()


def test_code_mode_on_batches_through_the_permission_path(services, tmp_path):
    services.settings.agent.code_mode = True
    project = make_project(tmp_path)
    asked = []
    original = services.permissions.request

    async def request(conversation_id, tool_name, arguments, summary, emit, **kwargs):
        asked.append(tool_name)
        if tool_name == "search_code":
            return False                                  # the user denies this inner call
        return await original(conversation_id, tool_name, arguments, summary, emit, **kwargs)

    services.permissions.request = request
    script = ("src = read_file(path='pkg/lib.py')\n"
              "hits = search_code(pattern='parse')\n"
              "print('lib ok' if src.ok else 'lib failed', '| search', 'ok' if hits.ok else 'denied')\n")
    edit = "write_file(path='pkg/lib.py', content='broken')\n"
    steps = [tool_call("code_mode", script=script), tool_call("code_mode", script=edit),
             {"message": {"content": "Read it."}, "done": True}]
    first, second, turn_1, turn_2, _ = two_turns(services, project, steps, [])
    assert_clean(first) and assert_clean(second)
    assert "code_mode" in names(turn_1[0]) and len({json.dumps(r["tools"]) for r in turn_1}) == 1
    assert "read_file" in asked and "search_code" in asked
    results = [m["content"] for m in turn_1[-1]["messages"] if m["role"] == "tool"]
    batch = next(text for text in results if text.startswith("Code mode: 2 tool call(s)"))
    assert "lib ok | search denied" in batch
    refused = next(text for text in results if "write_file cannot be called inside code mode" in text)
    assert refused and (project / "pkg" / "lib.py").read_text() == "def parse(text):\n    return text\n"
    # one tool result per code_mode call in the transcript (the inner calls are not separate messages)
    assert len([m for m in turn_1[-1]["messages"] if m["role"] == "tool"]) == 2


def test_code_mode_programs_keep_the_schema_and_take_the_permission_path(services, tmp_path):
    """A63-09: agent.code_mode_programs adds no tool schema (code_mode's own, byte-identical), one note per chat."""
    from engine.tools.code.code_program import PROGRAM_NOTE

    services.settings.agent.code_mode = True
    project = make_project(tmp_path)
    plain_steps = [tool_call("read_file", path="pkg/lib.py"), {"message": {"content": "Looked."}, "done": True}]
    _, _, plain_1, _, _ = two_turns(services, project, plain_steps, [])
    services.settings.agent.code_mode_programs = True
    asked = []
    original = services.permissions.request

    async def request(conversation_id, tool_name, arguments, summary, emit, **kwargs):
        asked.append(tool_name)
        return await original(conversation_id, tool_name, arguments, summary, emit, **kwargs)

    services.permissions.request = request
    program = ("uses('read_file', 'search_code')\n"
               "src, hits = parallel([read_file(path='pkg/lib.py'), search_code(pattern='parse')])\n"
               "print('def parse' in src, hits.ok)\n")
    steps = [tool_call("code_mode", script=program), tool_call("code_mode", script="print(read_file(path='x'))"),
             {"message": {"content": "Read it."}, "done": True}]
    first, second, turn_1, turn_2, _ = two_turns(services, project, steps, [])
    assert_clean(first) and assert_clean(second)
    schema = [tool for tool in turn_1[0]["tools"] if tool["function"]["name"] == "code_mode"]
    assert schema == [tool for tool in plain_1[0]["tools"] if tool["function"]["name"] == "code_mode"]
    assert len({json.dumps(r["tools"]) for r in turn_1}) == 1
    note = PROGRAM_NOTE.format(seconds=900)
    assert note in json.dumps(turn_1[0]["messages"]) and note not in json.dumps(plain_1)
    assert json.dumps(turn_2[-1]["messages"]).count(note) <= 1                  # once per chat
    assert "read_file" in asked and "search_code" in asked                       # every inner call asked its policy
    results = [m["content"] for m in turn_1[-1]["messages"] if m["role"] == "tool"]
    batch = next(text for text in results if text.startswith("Code mode: 2 tool call(s)"))
    assert batch.endswith("--- printed ---\nTrue True") and "return text" not in batch
    assert any("starts with uses(" in text for text in results)                # undeclared: refused


def test_plan_mode_and_non_coding_turns_get_neither_tool():
    from engine.agents.loop.turn_tools import offer_turn_tools

    agent = SimpleNamespace(helper_tools=True, code_mode=True, helper_max_per_turn=8)
    for coding, plan_mode in ((False, False), (True, True)):
        loop = SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=agent)),
                               _ctx=SimpleNamespace(plan_mode=plan_mode, computer_access=True, restricted=False,
                                                    active_tools=["read_file"], call_tool=None),
                               _config=SimpleNamespace(coding=coding, model=SimpleNamespace(has_tools=True)),
                               _tools={"read_file": object()}, successful_scripts=[])
        offer_turn_tools(loop)
        assert list(loop._tools) == ["read_file"] and loop._ctx.call_tool is None


def test_network_users_never_get_helpers(tmp_path):
    from engine.agents.loop.turn_tools import offer_turn_tools

    agent = SimpleNamespace(helper_tools=True, code_mode=False, helper_max_per_turn=8)
    loop = SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=agent)),
                           _ctx=SimpleNamespace(plan_mode=False, computer_access=True, restricted=True, active_tools=[]),
                           _config=SimpleNamespace(coding=True, model=SimpleNamespace(has_tools=True)),
                           _tools={}, successful_scripts=[])
    offer_turn_tools(loop)
    assert "run_helper" not in loop._tools
    assert ToolResult  # imported for the fixtures above
