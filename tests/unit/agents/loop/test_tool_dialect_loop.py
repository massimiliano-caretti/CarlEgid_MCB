"""
Tool dialects in the agent loop (engine/agents/loop/dialect_hooks.py): with tool_dialect carlegid nothing changes (the
same schema objects, messages and texts); with pi a coding turn shows the model pi's tools and framing, the model's
calls by pi names (native or written as Qwen XML in the text) run as the CarlEgid tools through the loop's one path
(the write scope still refuses a file outside the project), the chat keeps CarlEgid's canonical calls, and the history
goes back to the model in pi's form. Conversation turns never use a dialect.
"""

from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace

import pytest

from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.context.context_builder import ContextBuilder
from engine.llm.residency.memory_planner import GpuMemory, MemoryPlanner

CORE = ["read_file", "write_file", "edit_file", "multi_edit", "run_shell", "search_code", "find_files",
        "list_directory", "git_diff"]


class ScriptedModel:
    """One scripted answer per request; records what each request carried."""

    def __init__(self, answers: list[dict]):
        self.answers, self.requests = answers, []
        self.gpu = SimpleNamespace(generation_busy=False)
        self.loaded: dict[str, int] = {}

    async def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.requests.append({"messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools), "think": think})
        self.loaded[model] = (options or {}).get("num_ctx", 8192)
        message = self.answers[min(len(self.requests), len(self.answers)) - 1]
        yield {"message": message, "done": True, "prompt_eval_count": 0, "eval_count": 0, "done_reason": "stop"}

    async def chat(self, model, messages, tools=None, think=None, options=None):
        return {"content": ""}

    async def list_running(self):
        return [{"name": name, "model": name, "context_length": ctx} for name, ctx in self.loaded.items()]


@pytest.fixture()
def project(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    return root


def make_loop(services, project, answers, dialect="pi", coding=True, tools=CORE):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.prompts.prompts import PromptParts
    from engine.agents.runs.transcripts import PersistentTranscript
    from engine.tools.framework.base import ToolContext

    fake = ScriptedModel(answers)
    services.ollama = fake
    services.context_builder = ContextBuilder(8192)
    planner = MemoryPlanner(fake, 8192)

    async def no_gpu():
        return GpuMemory()

    planner.gpu = no_gpu
    services.memory_planner = planner
    services.settings.agent.tool_dialect = dialect
    services.settings.agent.first_token_warning_s = 0
    conversation = services.conversations.create_conversation()
    services.conversations.add_message(conversation["id"], "user", "Change f to return 2.")

    async def emit(event):
        pass

    async def prompt():
        return PromptParts("You are CarlEgid. Read files with read_file, change them with edit_file.", "[turn note]")

    model = ModelInfo(name="qwen3.8:27b-pi", capabilities=["tools"], context_length=8192)
    context = ToolContext(conversation_id=conversation["id"], model_name=model.name, services=services, emit=emit,
                          project_root=project)
    config = AgentConfig(model=model, tools=[services.tools.get(name) for name in tools], coding=coding, max_steps=6)
    loop = AgentLoop(services, config, PersistentTranscript(services, conversation["id"]), context, prompt)
    return loop, fake, conversation["id"]


ANALYSIS = {"content": "Goal: f returns 2. Plan: read a.py, edit it."}     # the initial analysis of the coding turn


def call(name, **arguments) -> dict:
    return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


def test_carlegid_dialect_changes_nothing(services, project):
    from engine.agents.loop import dialect_hooks

    loop, _, _ = make_loop(services, project, [{"content": "ok"}], dialect="carlegid")
    assert loop._tool_schemas() == [tool.schema() for tool in loop._tools.values()]
    messages = [{"role": "tool", "content": "ERROR: read_file", "tool_name": "read_file"}]
    assert dialect_hooks.outbound(loop, messages) is messages and dialect_hooks.rewrite(loop, "read_file") == "read_file"
    assert dialect_hooks.view(loop) is None and dialect_hooks.thinking_off(loop) is False


def test_conversation_turns_keep_carlegid_tools(services, project):
    loop, _, _ = make_loop(services, project, [{"content": "ok"}], coding=False)
    assert "read_file" in [schema["function"]["name"] for schema in loop._tool_schemas()]


def asked_dialogs(services, monkeypatch) -> list:
    """Every permission dialog (CarlEgid tool names), answered without a person: yes, except for write_file."""
    asked = []

    async def answer(conversation_id, tool_name, arguments, summary, emit, **kwargs):
        asked.append(tool_name)
        return tool_name != "write_file"

    monkeypatch.setattr(services.permissions, "request", answer)
    return asked


def run_turn(loop):
    return asyncio.run(asyncio.wait_for(loop.run(), 60))


def test_a_pi_turn_runs_through_the_carlegid_tools(services, project, monkeypatch):
    answers = [ANALYSIS, call("read", path="a.py"),
               call("edit", path="a.py", edits=[{"oldText": "return 1", "newText": "return 2"}]),
               call("write", path=str(project.parent / "outside.txt"), content="x"),
               {"content": "Done."}]
    loop, fake, conversation_id = make_loop(services, project, answers)
    asked = asked_dialogs(services, monkeypatch)
    run_turn(loop)
    assert (project / "a.py").read_text() == "def f():\n    return 2\n"
    # the permission path saw CarlEgid's tools: the dialog of write_file was asked, and its "no" kept the file out
    assert "write_file" in asked and not {"read", "edit", "write"} & set(asked)
    assert not (project.parent / "outside.txt").exists()
    first = fake.requests[1]                                          # the first step (after the analysis)
    names = [tool["function"]["name"] for tool in first["tools"]]
    assert names[:7] == ["read", "write", "edit", "bash", "grep", "find", "ls"] and "git_diff" in names
    assert not {"read_file", "edit_file", "multi_edit", "run_shell"} & set(names)
    system = first["messages"][0]["content"]
    assert system.startswith("You work as the coding assistant of CarlEgid") and "<tools>\n- read:" in system
    assert "read_file" not in system and "edit_file" not in system
    # the chat keeps CarlEgid's canonical calls
    stored = services.conversations.list_messages(conversation_id)
    assert [m["tool_name"] for m in stored if m["role"] == "tool"] == ["read_file", "multi_edit", "write_file"]
    # the last request shows the history in pi's form
    history = fake.requests[-1]["messages"]
    calls = [c["function"] for m in history if m.get("role") == "assistant" for c in m.get("tool_calls") or []]
    assert [c["name"] for c in calls] == ["read", "edit", "write"]
    assert calls[1]["arguments"] == {"path": "a.py", "edits": [{"oldText": "return 1", "newText": "return 2"}]}
    results = [m for m in history if m.get("role") == "tool"]
    assert results[0]["content"] == "def f():\n    return 1" and results[0]["tool_name"] == "read"
    assert results[1]["content"].startswith("Successfully replaced 1 block(s) in a.py.")
    assert results[2]["content"].startswith("ERROR:") and "write_file" not in results[2]["content"]


def test_a_qwen_xml_call_in_the_text_is_recovered_by_its_pi_name(services, project, monkeypatch):
    text = "<tool_call>\n<function=read>\n<parameter=path>\na.py\n</parameter>\n</function>\n</tool_call>"
    loop, fake, conversation_id = make_loop(services, project, [ANALYSIS, {"content": text}, {"content": "Done."}])
    asked_dialogs(services, monkeypatch)
    run_turn(loop)
    stored = services.conversations.list_messages(conversation_id)
    tool = next(m for m in stored if m["role"] == "tool")
    assert tool["tool_name"] == "read_file" and "return 1" in tool["content"]


def test_standard_only_and_thinking(services, project, monkeypatch):
    from engine.agents.loop import adaptive_thinking, dialect_hooks

    loop, _, _ = make_loop(services, project, [{"content": "ok"}])
    services.settings.agent.tool_dialect_standard_only = True
    loop.__dict__.pop("_dialect_view", None)
    assert [s["function"]["name"] for s in loop._tool_schemas()] == ["read", "write", "edit", "bash"]
    assert dialect_hooks.thinking_off(loop) is True
    monkeypatch.setattr("engine.llm.catalogue.model_families.thinking_supported", lambda model, settings: True)
    assert loop._think_mode() == adaptive_thinking.NEVER
    services.settings.agent.tool_dialect_thinking = False
    assert dialect_hooks.thinking_off(loop) is False


def test_plan_mode_offers_no_standard_writer(services, project):
    loop, _, _ = make_loop(services, project, [{"content": "ok"}], tools=["read_file", "search_code", "git_diff"])
    assert [s["function"]["name"] for s in loop._tool_schemas()] == ["read", "grep", "git_diff"]


# --------------------------------------------------------------------------- the request's own dialect (one turn)

def names_of(loop) -> list[str]:
    return [s["function"]["name"] for s in loop._tool_schemas()]


def test_a_request_dialect_holds_for_its_turn_only(services, project):
    first, _, _ = make_loop(services, project, [{"content": "ok"}], dialect="carlegid")
    default_schemas = [tool.schema() for tool in first._tools.values()]
    first.tool_dialect = "pi"                                      # what loop_run sets from the request
    assert names_of(first)[:4] == ["read", "write", "edit", "bash"]
    nxt, _, _ = make_loop(services, project, [{"content": "ok"}], dialect="carlegid")
    nxt.tool_dialect = nxt.tool_dialect_standard_only = None      # the next turn's request sets nothing
    assert nxt._tool_schemas() == default_schemas                  # byte-identical to CarlEgid's own tools
    assert services.settings.agent.tool_dialect == "carlegid"     # the setting itself never changed


def test_a_request_standard_only_and_carlegid_over_the_setting(services, project):
    from engine.agents.loop import dialect_hooks

    loop, _, _ = make_loop(services, project, [{"content": "ok"}], dialect="carlegid")
    loop.tool_dialect, loop.tool_dialect_standard_only = "pi", True
    assert names_of(loop) == ["read", "write", "edit", "bash"]
    dual, _, _ = make_loop(services, project, [{"content": "ok"}], dialect="carlegid")
    dual.tool_dialect, dual.tool_dialect_standard_only = "pi", False
    assert "git_diff" in names_of(dual)
    other, _, _ = make_loop(services, project, [{"content": "ok"}], dialect="pi")
    other.tool_dialect = "carlegid"                                 # the request turns the global dialect off
    assert dialect_hooks.view(other) is None and "read_file" in names_of(other)
