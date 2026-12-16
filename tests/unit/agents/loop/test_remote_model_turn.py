"""
A remote OpenAI-compatible endpoint as the MAIN model of real ChatRunner turns (remote_models): a multi-turn coding
turn whose tool calls come in the OpenAI format from a fake server (httpx MockTransport, no network), the
confidential-chat gate (engine/agents/loop/remote_gate.py) and the network-user rule, and the residency policy and
memory planner treating the model as remote (no VRAM, nothing to protect or evict).
"""

from __future__ import annotations

import asyncio
import copy
import json
import sys
from types import SimpleNamespace

import httpx
import pytest

from engine.agents.chat.runner import ChatRunner
from engine.agents.loop import agent_loop as al
from engine.agents.loop import remote_gate
from engine.core.settings import RemoteModelsSettings
from engine.llm.backends.openai_compatible import attach_remote_models
from engine.llm.catalogue.model_registry import ModelInfo
from engine.security.privacy.sensitive import HEALTH, LEGAL, mark_sensitive
from tests.unit.llm.context.test_turn_prefix_extension import (ANALYSIS, FIX_NEW, FIX_OLD, MAIN_SYSTEM_START, REQUEST,
                                                               REQUIREMENTS, drain, make_project, turn_request)

REMOTE = "coder-x@work"
BASE = "https://api.example.test/v1"


def sse_text(text: str) -> bytes:
    chunks = [{"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]},
              {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
              {"choices": [], "usage": {"prompt_tokens": 900, "completion_tokens": 20}}]
    return "".join(f"data: {json.dumps(c)}\n\n" for c in chunks).encode() + b"data: [DONE]\n\n"


def sse_call(name: str, arguments: dict, content: str = "") -> bytes:
    text = json.dumps(arguments)
    chunks = [{"choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}]},
              {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "call_srv", "type": "function",
                                                                   "function": {"name": name, "arguments": text[:7]}}]},
                            "finish_reason": None}]},
              {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": text[7:]}}]},
                            "finish_reason": "tool_calls"}]},
              {"choices": [], "usage": {"prompt_tokens": 1000, "completion_tokens": 30}}]
    return "".join(f"data: {json.dumps(c)}\n\n" for c in chunks).encode() + b"data: [DONE]\n\n"


class RemoteServer:
    """The user's endpoint: step requests follow the script, the rest gets short fixed answers."""

    def __init__(self, script):
        self.script = list(script)
        self.requests: list[dict] = []

    def _kind(self, body: dict) -> str:
        messages = body["messages"]
        if not str(messages[0].get("content") or "").startswith(MAIN_SYSTEM_START):
            return "other"
        return "analysis" if messages[-1].get("content") == al.ANALYSIS_REQUEST else "step"

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        kind = self._kind(body) if body.get("stream") else "side"
        self.requests.append({"kind": kind, "body": copy.deepcopy(body)})
        if kind == "side":
            text = REQUIREMENTS if str(body["messages"][-1].get("content") or "").startswith("[Requirements]") \
                else '{"ok": true, "problems": []}'
            return httpx.Response(200, json={"choices": [{"message": {"content": text}, "finish_reason": "stop"}],
                                             "usage": {"prompt_tokens": 100, "completion_tokens": 10}})
        if kind == "analysis":
            content = sse_text(ANALYSIS)
        elif kind == "step":
            content = self.script.pop(0) if self.script else sse_text("Done: accented titles are transliterated.")
        else:
            content = sse_text('{"ok": true, "problems": []}')
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=content)

    def of(self, kind: str) -> list[dict]:
        return [r["body"] for r in self.requests if r["kind"] == kind]


def remote_services(services, server: RemoteServer, **endpoint):
    """The engine's services with the remote endpoint attached as the container does (gate included)."""
    settings = services.settings
    settings.remote_models = RemoteModelsSettings(enabled=True, endpoints={"work": {
        "models": ["coder-x"], "list_models": False, "context_window": 65536, **endpoint}})
    backend = attach_remote_models(services, credentials=lambda name: (BASE, "sk-test-remote"),
                                   gate=remote_gate.before_send, transport=httpx.MockTransport(server.handler))
    services.remote_models = backend
    services.residency.remote = backend
    info = ModelInfo(name=REMOTE, source="remote", provider="openai_compatible", capabilities=["tools"],
                     context_length=65536)

    async def get_model(name):
        return info if name == REMOTE else None

    async def nothing(*args, **kwargs):
        return []

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    tools = [services.tools.get(name) for name in ("read_file", "edit_file", "run_tests")]

    async def select(*args, **kwargs):
        return list(tools)

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.settings.agent.python_executable = sys.executable
    services.settings.agent.coding_trust_failing_test = False
    services.recall = None
    services.skills = None
    services.ollama.embed = nothing
    return backend


def asked_permissions(services):
    asked = []

    async def request(conversation_id, tool_name, arguments, summary, emit, **kwargs):
        asked.append({"tool": tool_name, "arguments": arguments, "warning": str(kwargs.get("warning") or ""),
                      "always_ask": kwargs.get("always_ask")})
        return asked_permissions.answer.get(tool_name, True)

    asked_permissions.answer = {}
    services.permissions.request = request
    return asked


def remote_request(cid, text, **kwargs):
    request = turn_request(cid, text, **kwargs)
    request.model = REMOTE
    return request


SCRIPT = [
    sse_call("run_tests", {"target": "tests/test_slug.py"}),
    sse_call("read_file", {"path": "slugkit/__init__.py"}, content="Reading the slug code."),
    sse_call("edit_file", {"path": "slugkit/__init__.py", "old_text": FIX_OLD, "new_text": FIX_NEW}),
    sse_call("run_tests", {"target": "tests/test_slug.py"}),
    sse_text("Fixed: slugify transliterates accented letters before building the slug."),
]


# --------------------------------------------------------------------------- #
# A coding chat on the remote model
# --------------------------------------------------------------------------- #

def test_multi_turn_coding_chat_with_tool_calls_on_the_remote_model(services, tmp_path):
    server = RemoteServer(SCRIPT + [sse_text("The regex kept only a-z.")])
    remote_services(services, server)
    asked = asked_permissions(services)
    project = make_project(tmp_path)
    cid = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(cid, code_folder=str(project))
    runner = ChatRunner(services)

    async def scenario():
        first = await drain(runner.stream_turn(remote_request(cid, REQUEST)))
        count = len(server.of("step"))
        second = await drain(runner.stream_turn(remote_request(cid, "Thanks. In one sentence, why did it fail?")))
        return first, second, count

    first, second, count = asyncio.run(scenario())
    for events in (first, second):
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
        assert events[-1]["type"] == "done"
    assert "unicodedata" in (project / "slugkit" / "__init__.py").read_text(encoding="utf-8")
    assert not [a for a in asked if a["tool"] == remote_gate.PERMISSION_TOOL]   # not confidential: no dialog

    steps = server.of("step")
    assert count >= 5 and all(body["model"] == "coder-x" for body in steps)
    # the prompt-cache contract holds on the remote wire too: every step extends the previous request exactly
    for previous, current in zip(steps[:count - 1], steps[1:count]):
        assert current["messages"][:len(previous["messages"])] == previous["messages"]
    assert steps[count]["messages"][:len(steps[count - 1]["messages"])] == steps[count - 1]["messages"]
    called = [c["function"]["name"] for m in steps[count - 1]["messages"] for c in m.get("tool_calls") or []]
    assert called == ["run_tests", "read_file", "edit_file", "run_tests"]
    stored = services.conversations.list_messages(cid)
    assert [m["model"] for m in stored if m["role"] == "assistant"][-2:] == [REMOTE, REMOTE]


# --------------------------------------------------------------------------- #
# Privacy and network users
# --------------------------------------------------------------------------- #

def test_a_confidential_chat_asks_first_and_a_denial_sends_nothing(services):
    server = RemoteServer([])
    remote_services(services, server)
    asked = asked_permissions(services)
    asked_permissions.answer = {remote_gate.PERMISSION_TOOL: False}
    cid = services.conversations.create_conversation()["id"]
    mark_sensitive(cid, LEGAL, "contract.docx")
    events = asyncio.run(drain(ChatRunner(services).stream_turn(remote_request(cid, "Summarise the contract terms."))))
    gate = [a for a in asked if a["tool"] == remote_gate.PERMISSION_TOOL]
    assert len(gate) == 1 and gate[0]["always_ask"] and "LEGAL DATA WARNING" in gate[0]["warning"]
    assert gate[0]["arguments"]["sensitive"] == ["legal"]
    assert server.requests == []                                         # nothing left the computer
    errors = [e for e in events if e["type"] == "error"]
    assert errors and "not approved" in json.dumps(errors)

    asked_permissions.answer = {remote_gate.PERMISSION_TOOL: True}       # approved: the turn runs remotely
    events = asyncio.run(drain(ChatRunner(services).stream_turn(remote_request(cid, "Summarise the contract terms."))))
    assert not [e for e in events if e["type"] == "error"] and server.requests


def test_health_data_with_remote_calls_refuse_is_never_sent(services):
    server = RemoteServer([])
    remote_services(services, server)
    asked = asked_permissions(services)
    services.settings.medimaging.remote_calls = "refuse"
    cid = services.conversations.create_conversation()["id"]
    mark_sensitive(cid, HEALTH, "scan.dcm")
    events = asyncio.run(drain(ChatRunner(services).stream_turn(remote_request(cid, "What does the scan show?"))))
    assert server.requests == [] and not [a for a in asked if a["tool"] == remote_gate.PERMISSION_TOOL]
    assert "Choose a local model" in json.dumps([e for e in events if e["type"] == "error"])


def test_health_data_is_refused_by_default(services):
    """The owner's rule (2026-12-16): health data never goes to an online model unless "ask" is written on purpose."""
    from engine.core.settings import MedImagingSettings

    server = RemoteServer([])
    remote_services(services, server)
    asked = asked_permissions(services)
    services.settings.medimaging.remote_calls = MedImagingSettings().remote_calls
    cid = services.conversations.create_conversation()["id"]
    mark_sensitive(cid, HEALTH, "sleep.fit")
    events = asyncio.run(drain(ChatRunner(services).stream_turn(remote_request(cid, "How did I sleep?"))))
    assert server.requests == [] and not [a for a in asked if a["tool"] == remote_gate.PERMISSION_TOOL]
    assert "Choose a local model" in json.dumps([e for e in events if e["type"] == "error"])


@pytest.mark.parametrize("allowed", [False, True])
def test_network_users_only_when_the_endpoint_allows_them(services, allowed):
    server = RemoteServer([])
    remote_services(services, server, network_users=allowed)
    asked_permissions(services)
    cid = services.conversations.create_conversation()["id"]
    events = asyncio.run(drain(ChatRunner(services).stream_turn(remote_request(cid, "Hello there, how are you?",
                                                                               restricted=True))))
    errors = [e for e in events if e["type"] == "error"]
    if allowed:
        assert not errors and server.requests
    else:
        assert server.requests == [] and "network" in json.dumps(errors)


# --------------------------------------------------------------------------- #
# Residency and memory planner
# --------------------------------------------------------------------------- #

def test_residency_and_the_memory_planner_treat_it_as_remote(services):
    server = RemoteServer([])
    backend = remote_services(services, server)
    residency = services.residency
    calls = []

    async def no_probe(*args, **kwargs):
        calls.append("gpu")
        raise AssertionError("a remote model needs no VRAM probe")

    residency._gpu_probe = no_probe
    residency.chat_turn_on(REMOTE)
    assert not residency.holds_chat_cache(REMOTE)                   # no local prompt cache to protect
    assert asyncio.run(residency.fits_alongside(REMOTE))            # nothing to evict
    assert asyncio.run(residency.can_coexist(["qwen3:8b", REMOTE])) is True
    residency.turn_finished(REMOTE)

    info = ModelInfo(name=REMOTE, source="remote", provider="openai_compatible", capabilities=["tools"],
                     context_length=65536)
    planner = services.memory_planner
    planner.gpu = no_probe
    options = asyncio.run(planner.options_for(info, 16384, min_ctx=20000))
    assert options["num_ctx"] == 20000 and "num_gpu" not in options and calls == []
    assert asyncio.run(planner.options_for(info, 200000))["num_ctx"] == 65536    # never above its window
    assert backend.is_remote(REMOTE) and not backend.routable(REMOTE)
