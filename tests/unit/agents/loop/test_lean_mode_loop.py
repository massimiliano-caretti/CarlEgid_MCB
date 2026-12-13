"""
The lean coding mode in the agent loop (agent.coding_lean_mode, engine/agents/loop/lean_mode.py), end to end with a
fake model that emits scripted tool calls on a tiny scratch project: the model sees terminal / editor / finish only and
the short prompt; its calls run as CarlEgid's own tools (the persistent shell keeps its folder, the edit result shows
the lines around the change, insert lands after its line), a write the request protects and a syntax error are refused
by the same guards as in a full turn, finish is the final answer, and the chat keeps CarlEgid's canonical calls.
Fakes only: no Ollama, no GPU.
"""

from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace

import pytest

from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.context.context_builder import ContextBuilder
from engine.llm.residency.memory_planner import GpuMemory, MemoryPlanner

LEAN_TOOLS = ["shell_session", "read_file", "write_file", "edit_file", "undo_changes", "list_directory"]
SOURCE = "def total(prices):\n    return sum(prices)\n\n\ndef double(x):\n    return x * 2\n"


class ScriptedModel:
    """One scripted answer per request; records what each request carried."""

    def __init__(self, answers: list[dict]):
        self.answers, self.requests = answers, []
        self.gpu = SimpleNamespace(generation_busy=False)
        self.loaded: dict[str, int] = {}

    async def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.requests.append({"messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools)})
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
    (root / "shop").mkdir(parents=True)
    (root / "shop" / "cart.py").write_text(SOURCE, encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_cart.py").write_text("from shop.cart import total\n", encoding="utf-8")
    return root


def call(name, **arguments) -> dict:
    return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


def make_loop(services, project, answers, request="Make total() round to 2 decimals.", protected=()):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.prompts.lean_coding import lean_prompt
    from engine.agents.prompts.prompts import PromptContext
    from engine.agents.runs.transcripts import PersistentTranscript
    from engine.tools.framework.base import ToolContext

    fake = ScriptedModel(answers)
    services.ollama = fake
    services.context_builder = ContextBuilder(16384)
    planner = MemoryPlanner(fake, 16384)

    async def no_gpu():
        return GpuMemory()

    planner.gpu = no_gpu
    services.memory_planner = planner
    services.settings.agent.first_token_warning_s = 0
    for name in LEAN_TOOLS:
        services.permissions.set_policy(name, "auto")
    conversation = services.conversations.create_conversation()
    services.conversations.add_message(conversation["id"], "user", request)

    async def emit(event):
        pass

    model = ModelInfo(name="qwen3.5:9b", capabilities=["tools"], context_length=16384, parameter_size="9.7B")

    async def prompt():
        return lean_prompt(PromptContext(model_name=model.name, model_has_vision=False, model_has_tools=True,
                                         workspace=project.parent / "chat", computer_access=True, coding_task=True,
                                         project_root=project,
                                         lean_mode=True))

    context = ToolContext(conversation_id=conversation["id"], model_name=model.name, services=services, emit=emit,
                          project_root=project)
    context.request_protected = list(protected)
    services.checkpoints.begin(conversation["id"], request)
    config = AgentConfig(model=model, tools=[services.tools.get(name) for name in LEAN_TOOLS], coding=True,
                         max_steps=12, initial_analysis=False, lean=True, lean_mode=True)
    loop = AgentLoop(services, config, PersistentTranscript(services, conversation["id"]), context, prompt)
    return loop, fake, conversation["id"]


def run(loop) -> str:
    return asyncio.run(asyncio.wait_for(loop.run(), 120))


def tool_results(services, conversation_id) -> list[dict]:
    return [m for m in services.conversations.list_messages(conversation_id) if m["role"] == "tool"]


def test_a_lean_turn_runs_through_carlegid_tools_and_finish_ends_it(services, project):
    answers = [
        call("terminal", command="cd shop && pwd"),
        call("terminal", command="ls"),                                         # still in shop/: a persistent shell
        call("editor", command="view", path="shop"),                            # a folder: its entries
        call("editor", command="view", path="shop/cart.py", view_range=[1, 2]),
        call("editor", command="str_replace", path="shop/cart.py", old_str="    return sum(prices)\n",
             new_str="    return round(sum(prices), 2)\n"),
        call("editor", command="insert", path="shop/cart.py", insert_line=2, new_str="\n\nTAX = 0.22"),
        call("finish", message="total() now rounds to 2 decimals; TAX added."),
    ]
    loop, fake, conversation_id = make_loop(services, project, answers)
    final = run(loop)
    assert "rounds to 2 decimals" in final
    text = (project / "shop" / "cart.py").read_text()
    assert "return round(sum(prices), 2)\n" in text and text.index("TAX = 0.22") > text.index("round(")
    assert text.index("TAX = 0.22") < text.index("def double")
    # what the model saw: three tools, the short prompt, no CarlEgid tool name
    first = fake.requests[0]
    assert [t["function"]["name"] for t in first["tools"]] == ["terminal", "editor", "finish"]
    system = first["messages"][0]["content"]
    assert system.startswith("You are CarlEgid, a coding agent") and "read_file" not in system
    # the chat keeps CarlEgid's canonical calls
    results = tool_results(services, conversation_id)
    assert [m["tool_name"] for m in results] == ["shell_session", "shell_session", "list_directory", "read_file",
                                                 "edit_file", "edit_file"]
    assert results[0]["content"].rstrip().endswith(str(project / "shop")) or str(project / "shop") in results[0]["content"]
    assert "cart.py" in results[1]["content"]                                    # ls ran in shop/
    assert "cart.py" in results[2]["content"]
    assert "return round(sum(prices), 2)" in results[4]["content"]                # the lines around the edit
    # the history goes back to the model in the lean form
    history = fake.requests[-1]["messages"]
    names = [c["function"]["name"] for m in history if m.get("role") == "assistant" for c in m.get("tool_calls") or []]
    assert set(names) == {"terminal", "editor"}


def test_guards_hold_in_a_lean_turn(services, project):
    answers = [
        call("editor", command="view", path="tests/test_cart.py"),
        call("editor", command="str_replace", path="tests/test_cart.py", old_str="from shop.cart import total\n",
             new_str="from shop.cart import total, double\n"),                  # the request protects tests/
        call("editor", command="view", path="shop/cart.py"),
        call("editor", command="str_replace", path="shop/cart.py", old_str="    return x * 2\n",
             new_str="    return x * (2\n"),                                    # a syntax error: refused at write
        call("finish", message="I could not change the tests (protected) and my edit was refused."),
    ]
    from engine.coding.workspace.request_protections import globs_from_request

    request = "Fix double(); do not touch the tests."
    loop, fake, conversation_id = make_loop(services, project, answers, request=request,
                                            protected=globs_from_request(request))
    final = run(loop)
    assert (project / "tests" / "test_cart.py").read_text() == "from shop.cart import total\n"
    assert (project / "shop" / "cart.py").read_text() == SOURCE
    results = tool_results(services, conversation_id)
    assert "the user's request says not to change" in results[1]["content"]
    assert results[3]["content"].startswith("ERROR") and "syntax" in results[3]["content"].lower()
    # the refusals reach the model in the editor's words, and the answer claims nothing done
    shown = [m["content"] for m in fake.requests[-1]["messages"] if m.get("role") == "tool"]
    assert "edit_file" not in shown[1] and "could not" in final


def test_a_command_repeated_with_the_same_result_gets_a_note_then_stops(services, project):
    answers = [call("terminal", command="echo same")] * 6
    loop, fake, _ = make_loop(services, project, answers)
    final = run(loop)
    assert final.startswith("I stopped") and "echo same" in final
    notes = [m["content"] for r in fake.requests for m in r["messages"] if m.get("role") == "user"
             and "[Stuck:" in str(m.get("content"))]
    assert notes and "ask_user" not in notes[0]
    assert len(fake.requests) <= 5                         # three runs, the note, one more run: the turn ends
