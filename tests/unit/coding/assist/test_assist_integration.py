"""
Model-gap assists wired into the agent loop (engine/coding/assist/loop_hooks.py): notes appended to the edit results,
the turn-end gate, the repetition guard with resampling and the escalation to a bigger model. Two turns of the same
chat go through the real chat runner (a second turn must work). Fake model clients only (no Ollama, no GPU).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.framework.base import Tool, ToolContext, ToolResult

MODEL = "m-assist"


# --------------------------------------------------------------------------- #
# MULTI-TURN: a project open in the chat, two turns through the real chat runner
# --------------------------------------------------------------------------- #

class ChatModel:
    """Fake Ollama: steps follow a per-turn script, then a final text; side questions get an empty answer."""

    def __init__(self):
        self.scripts: list[dict] = []
        self.calls: list[list[dict]] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.calls.append(messages)
        last = str(messages[-1]["content"]) if messages else ""
        if last.startswith("[Before using the tools]"):
            chunk = {"message": {"content": "Analysis: change lib.py."}, "done": True}
        elif self.scripts:
            chunk = self.scripts.pop(0)
        else:
            chunk = {"message": {"content": "Done."}, "done": True}

        async def stream():
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        return {"content": ""}


def tool_call(name: str, **arguments) -> dict:
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]},
            "done": True}


def offline_runner(services):
    from engine.agents.chat.runner import ChatRunner

    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192, parameter_size="7.6B")
    fake = ChatModel()

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def select(*args, **kwargs):
        return [services.tools.get("read_file"), services.tools.get("write_file"), services.tools.get("replace_symbol")]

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
    for name in ("write_file", "replace_symbol"):
        services.permissions.set_policy(name, "auto")
    return ChatRunner(services), fake


async def drain(stream):
    return [json.loads(sse[6:]) async for sse in stream]


def sent_texts(calls: list[list[dict]], role: str) -> list[str]:
    return [str(m.get("content") or "") for messages in calls for m in messages if m["role"] == role]


def test_two_turns_with_signature_watch_constraints_and_turn_end_gate(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest

    project = tmp_path / "proj"
    (project / "pkg").mkdir(parents=True)
    (project / "pkg" / "__init__.py").write_text("")
    (project / "pkg" / "lib.py").write_text("def parse(text, strict=False):\n    return text.strip()\n")
    (project / "pkg" / "app.py").write_text("from pkg.lib import parse\n\n\ndef main(raw):\n"
                                            "    return parse(raw, True)\n")
    runner, fake = offline_runner(services)
    new_lib = "import json\n\n\ndef parse(text, *, strict):\n    return json.dumps(text.strip()) if strict else text\n"
    first = ("Make strict a required keyword-only argument of parse in pkg/lib.py. "
             "Use only the standard library, no external dependencies.")

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        fake.scripts = [tool_call("read_file", path="pkg/lib.py"),
                        tool_call("write_file", path="pkg/lib.py", content=new_lib),
                        {"message": {"content": "Done: parse changed."}, "done": True}]
        events1 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=first,
                                                                 model=MODEL, language="en", verification="light")))
        calls_turn1 = list(fake.calls)
        fake.scripts = [{"message": {"content": "parse now needs strict=..."}, "done": True}]
        events2 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"],
                                                                 message="What did you change in parse?",
                                                                 model=MODEL, language="en", verification="light")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return events1, events2, calls_turn1

    events1, events2, calls_turn1 = asyncio.run(scenario())
    for events in (events1, events2):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    tool_texts = sent_texts(calls_turn1, "tool")
    edit_result = next(text for text in tool_texts if "pkg/lib.py" in text and "lines" in text and "File" in text)
    # The edit result carries the outstanding call site of the changed signature
    assert "app.py:5" in edit_result and "parse" in edit_result
    # Before the final answer: the call site is still outstanding -> the model is sent back once
    user_texts = sent_texts(calls_turn1, "user")
    gate = [text for text in user_texts if text.startswith("[Checks before your final answer]")]
    assert gate and "app.py" in gate[0]
    # sent back once: one request ends with the gate note (later side requests, e.g. a compaction, may repeat it)
    assert len([messages for messages in calls_turn1 if messages and messages[-1]["role"] == "user"
                and str(messages[-1]["content"]).startswith("[Checks before your final answer]")]) == 1


def test_stdlib_only_edit_gets_a_constraint_warning(services, tmp_path):
    from engine.coding.assist import loop_hooks

    project = tmp_path / "proj"
    project.mkdir()
    loop = make_loop(services, project, request="Write a fetcher using only the standard library.")
    path = project / "fetch.py"
    path.write_text("import requests\n\n\ndef get(url):\n    return requests.get(url).text\n")
    result = ToolResult("File created: fetch.py (5 lines)")
    result.edit_texts = (path, None, path.read_text())
    asyncio.run(loop_hooks.after_tool(loop, {"name": "write_file", "arguments": {"path": "fetch.py"}}, result, False))
    assert "requests" in result.output and "standard library" in result.output


# --------------------------------------------------------------------------- #
# Agent loop: repetition guard and escalation
# --------------------------------------------------------------------------- #

class LoopingModel:
    """The first answer loops on the same line; the resampled one is fine."""

    def __init__(self):
        self.options: list[dict] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.options.append(dict(options or {}))
        looping = len(self.options) == 1

        async def stream():
            if looping:
                for _ in range(40):
                    yield {"message": {"content": "I will now check the file again.\n"}}
                yield {"message": {"content": ""}, "done": True}
            else:
                yield {"message": {"content": "The fix is in place."}, "done": True}
        return stream()


class FakeTool(Tool):
    group = "code"

    def __init__(self, name):
        self.name = name

    async def run(self, arguments, context):
        return ToolResult("ok")


def make_loop(services, project, request: str = "Fix the bug in calc.py", model: ModelInfo | None = None):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.prompts.prompts import PromptParts
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.coding.assist.loop_hooks import start_turn

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def prompt():
        return PromptParts("You are a test agent.", "time: now")

    services.memory_planner.options_for = options_for
    statuses = []

    async def emit(event):
        if event.type == "status":
            statuses.append(event.data["text"])

    context = ToolContext(conversation_id="chat-assist", model_name="m", services=services, emit=emit,
                          project_root=project)
    model = model or ModelInfo(name="qwen3:4b", capabilities=["tools"], context_length=8192, parameter_size="4.0B")
    loop = AgentLoop(services, AgentConfig(model=model, tools=[FakeTool("read_file")], max_steps=6, coding=True,
                                           initial_analysis=False),
                     EphemeralTranscript(request, 32768), context, prompt)
    loop.statuses = statuses
    start_turn(loop, request)
    return loop


def test_degenerate_loop_is_cut_and_resampled(services, tmp_path, monkeypatch):
    monkeypatch.setattr("engine.coding.verification.loop_hooks.create_session", lambda loop: None)
    fake = LoopingModel()
    services.ollama.chat_stream = fake.chat_stream
    loop = make_loop(services, tmp_path)
    final = asyncio.run(loop.run())
    assert final == "The fix is in place."
    assert len(fake.options) == 2 and fake.options[1].get("repeat_penalty", 0) > 1.0
    assert any("repeating itself" in s for s in loop.statuses)


def test_escalation_switches_to_a_bigger_installed_model(services, tmp_path, monkeypatch):
    from engine.coding.assist import loop_hooks

    monkeypatch.setattr("engine.coding.verification.loop_hooks.create_session", lambda loop: None)
    small = ModelInfo(name="qwen3:4b", capabilities=["tools"], parameter_size="4.0B")
    coder = ModelInfo(name="qwen2.5-coder:14b", capabilities=["tools"], parameter_size="14.8B")
    embed = ModelInfo(name="nomic-embed-text", capabilities=["embedding"], parameter_size="137M")

    async def installed():
        return [small, coder, embed]

    async def fits(model, context, model_info=None):
        return {"fits": True, "needed_mb": 9000, "available_mb": 12000}

    services.models.list_models = installed
    services.memory_planner.fit_estimate = fits
    loop = make_loop(services, tmp_path, model=small)
    loop._steps_without_progress = 5                     # stuck: the small model hands over
    asyncio.run(loop_hooks._maybe_escalate(loop, loop.assist))
    assert loop._config.model.name == "qwen2.5-coder:14b"
    assert any(note.startswith("[Handoff") for note in loop._pending_notes)
    assert any("bigger model" in s for s in loop.statuses)
    loop._steps_without_progress = 9                     # once per turn
    asyncio.run(loop_hooks._maybe_escalate(loop, loop.assist))
    assert loop._config.model.name == "qwen2.5-coder:14b"


def test_assists_off_and_non_coding_turns_have_no_session(services, tmp_path):
    services.settings.agent.assist = False
    assert make_loop(services, tmp_path).assist is None
