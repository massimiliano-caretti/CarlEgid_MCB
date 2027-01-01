"""
F121: changing provider and model inside one chat keeps its state, the tool calls of every provider are validated
before anything runs, and the chat records which model (and so which endpoint) each answer came from. Two
OpenAI-compatible endpoints ("work" and "home", remote_models) answer from fake servers (httpx MockTransport, no
network); the second endpoint receives the whole conversation of the first.
"""

from __future__ import annotations

import asyncio
import json
import sys
from types import SimpleNamespace

import httpx

from engine.agents.chat.runner import ChatRunner
from engine.agents.loop import remote_gate
from engine.core.settings import RemoteModelsSettings
from engine.llm.backends.openai_compatible import attach_remote_models
from engine.llm.catalogue.model_registry import ModelInfo
from tests.unit.agents.loop.test_remote_model_turn import RemoteServer, asked_permissions, sse_call, sse_text
from tests.unit.llm.context.test_turn_prefix_extension import FIX_OLD, REQUEST, drain, make_project, turn_request

WORK, HOME = "coder-x@work", "chat-y@home"


def two_endpoints(services, work: RemoteServer, home: RemoteServer):
    servers = {"work.example.test": work, "home.example.test": home}
    services.settings.remote_models = RemoteModelsSettings(enabled=True, endpoints={
        "work": {"models": ["coder-x"], "list_models": False, "context_window": 65536},
        "home": {"models": ["chat-y"], "list_models": False, "context_window": 65536}})
    backend = attach_remote_models(services, credentials=lambda name: (f"https://{name}.example.test/v1", "sk-test"),
                                   gate=remote_gate.before_send,
                                   transport=httpx.MockTransport(lambda r: servers[r.url.host].handler(r)))
    services.remote_models = backend
    services.residency.remote = backend
    infos = {name: ModelInfo(name=name, source="remote", provider="openai_compatible", capabilities=["tools"],
                             context_length=65536) for name in (WORK, HOME)}

    async def get_model(name):
        return infos.get(name)

    async def nothing(*args, **kwargs):
        return []

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    tools = [services.tools.get(name) for name in ("read_file", "edit_file", "run_tests")]

    async def select(*args, **kwargs):
        return list(tools)

    services.models.get, services.models.list_models = get_model, nothing
    services.long_term_memory.search = nothing
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.settings.agent.python_executable = sys.executable
    services.settings.agent.coding_trust_failing_test = False
    services.recall = services.skills = None
    services.ollama.embed = nothing


def request(cid, text, model):
    built = turn_request(cid, text)
    built.model = model
    return built


def test_switching_provider_keeps_the_chat_and_validates_every_tool_call(services, tmp_path):
    # work: a malformed edit (no old_text / new_text) and a tool that does not exist, then the answer
    work = RemoteServer([sse_call("edit_file", {"path": "slugkit/__init__.py"}),
                         sse_call("delete_everything", {"path": "/"}),
                         sse_text("The bug is in the regex of slugify.")])
    home = RemoteServer([sse_text("Yes: the regex keeps only a-z, so accented letters are dropped.")])
    two_endpoints(services, work, home)
    asked = asked_permissions(services)
    project = make_project(tmp_path)
    before = (project / "slugkit" / "__init__.py").read_text(encoding="utf-8")
    cid = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(cid, code_folder=str(project))
    runner = ChatRunner(services)

    async def scenario():
        first = await drain(runner.stream_turn(request(cid, REQUEST, WORK)))
        second = await drain(runner.stream_turn(request(cid, "So the regex is the cause?", HOME)))
        return first, second

    first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done", [e for e in events if e["type"] == "error"]
    # validated before running: nothing was edited, and the provider was told why each call was refused
    assert (project / "slugkit" / "__init__.py").read_text(encoding="utf-8") == before and FIX_OLD in before
    steps = work.of("step")
    results = [str(m.get("content") or "") for m in steps[-1]["messages"] if m.get("role") == "tool"]
    assert any("invalid arguments for edit_file" in text and "old_text" in text for text in results), results
    assert any("'delete_everything' not available" in text for text in results), results
    assert not any(a["tool"] == "delete_everything" for a in asked)          # never offered to the permission dialog
    # the state follows the chat to the other provider: its first request carries the first turn and its answer
    first_home = home.of("step")[0]["messages"]
    contents = [str(m.get("content") or "") for m in first_home]
    assert any(REQUEST in text for text in contents)
    assert any("The bug is in the regex of slugify." in text for text in contents)
    assert all(body["model"] == "chat-y" for body in home.of("step"))
    assert all(body["model"] == "coder-x" for body in work.of("step"))
    stored = [m["model"] for m in services.conversations.list_messages(cid) if m["role"] == "assistant"]
    assert stored[-2:] == [WORK, HOME]                                         # which endpoint answered, per answer
    assert not [e for e in json.loads(json.dumps(first + second)) if e["type"] == "error"]
