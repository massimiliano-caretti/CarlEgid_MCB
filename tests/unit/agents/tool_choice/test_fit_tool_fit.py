"""
Small-context models (engine/agents/tool_choice/tool_fit.py): the tool set shrunk to fit the model's largest context.

  - the rule: a request that fits keeps the same tools (same objects, same order); otherwise the least relevant
    optional tools are dropped until it fits, never the minimal set nor the tools the request names; nothing is
    dropped when even the minimal set cannot fit (the guard refuses);
  - find_tools in a fitted turn enables only what still fits, and says what it left off;
  - MULTI-TURN through the real ChatRunner with an 8k-max model and the real system prompt + tool definitions (about
    9k tokens): the turns are answered instead of refused, with a visible status, the reduced list is the same in
    every step of a turn and in the next turn of the chat (prompt cache), the guard never refuses them;
  - a model whose maximum holds everything gets byte-identical requests with the setting on or off;
  - the setting off restores the refusal.
"""

from __future__ import annotations

import asyncio
import json
import re
from types import SimpleNamespace

import pytest

from engine.agents.tool_choice import tool_fit as F
from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.llm.context import call_context
from tests.unit.llm.context.test_context_overflow import MODEL, FakeOllamaServer, clean_calibration, install  # noqa: F401

STATUS = "Small context: {count} less relevant tools left out so that the request fits {model} ({limit} tokens)"


class FakeTool:
    def __init__(self, name, size=300):
        self.name = name
        self.description = "x" * size

    def schema(self):
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": {}}}


@pytest.fixture(autouse=True)
def no_sticky():
    F.forget()
    yield
    F.forget()


# --------------------------------------------------------------------------- #
# The rule
# --------------------------------------------------------------------------- #

def test_a_request_that_fits_is_unchanged():
    tools = [FakeTool(name) for name in ("read_file", "send_email", "calendar_add_event")]
    fit = F.shrink("m", 8192, 1000, tools, {"read_file"})
    assert fit.tools is tools and fit.dropped == [] and fit.budget is None
    assert F.shrink("m", None, 100000, tools, set()).tools is tools          # unknown maximum: no change


def test_least_relevant_optional_tools_go_first():
    tools = [FakeTool(name, 3000) for name in ("read_file", "web_search", "send_email", "generate_music", "math")]
    one = F.request_tokens("m", 0, tools[:1]) - call_context.MIN_REPLY_TOKENS
    maximum = 3 * one + call_context.MIN_REPLY_TOKENS + 500 + 10          # fixed 500 + room for three tools
    relevance = {"read_file": 0.1, "web_search": 0.9, "send_email": 0.2, "generate_music": 0.4, "math": 0.3}
    fit = F.shrink("m", maximum, 500, tools, {"read_file"}, relevance)
    assert fit.dropped == ["send_email", "math"]                            # lowest similarity first, core kept
    assert [t.name for t in fit.tools] == ["read_file", "web_search", "generate_music"]   # order kept
    assert fit.fitted <= maximum < fit.needed
    assert fit.budget.tokens == F.definitions_tokens(fit.tools, "m") and fit.budget.keep == {"read_file"}
    # without embeddings: the latest in the list goes first
    plain = F.shrink("m", maximum, 500, tools, {"read_file"})
    assert plain.dropped == ["math", "generate_music"]
    # tools kept in the chat before are dropped last
    sticky = F.shrink("m", maximum, 500, tools, {"read_file"}, relevance, preferred={"send_email", "math"})
    assert sticky.dropped == ["generate_music", "web_search"]


def test_nothing_is_dropped_when_the_minimal_set_cannot_fit():
    tools = [FakeTool(name, 3000) for name in ("read_file", "write_file", "send_email")]
    fit = F.shrink("m", 2000, 500, tools, {"read_file", "write_file"})
    assert fit.impossible and fit.tools is tools and fit.dropped == []


def test_minimal_sets_and_requested_tools():
    assert {"find_tools", "read_file", "edit_file", "run_tests"} <= F.minimal_names(True, set())
    assert "send_email" not in F.minimal_names(False, set())
    requested = F.requested_tools("Send an email to Anna about tomorrow")
    assert {"send_email", "calendar_add_event"} <= requested
    assert "send_email" in F.minimal_names(False, requested)


def test_find_tools_in_a_fitted_turn_keeps_the_size():
    current = [FakeTool("read_file", 300), FakeTool("recall", 300), FakeTool("show_data", 300)]
    candidates = [FakeTool("send_email", 300), FakeTool("huge", 3000)]
    every, removed, refused = F.make_room(current, candidates, None, set(), "m")
    assert every == current + candidates and removed == refused == []          # not a fitted turn: unchanged
    budget = F.ToolBudget(F.definitions_tokens(current, "m"), {"read_file"})
    tools, removed, refused = F.make_room(current, candidates, budget, {"recall"}, "m")
    assert [t.name for t in tools] == ["read_file", "recall", "send_email"]     # show_data unused: swapped out
    assert [t.name for t in removed] == ["show_data"] and [t.name for t in refused] == ["huge"]
    assert F.definitions_tokens(tools, "m") <= budget.tokens and budget.enabled == {"send_email"}
    # a tool enabled in this turn is never swapped out again
    more, removed, refused = F.make_room(tools, [FakeTool("calendar", 300)], budget, {"recall"}, "m")
    assert [t.name for t in refused] == ["calendar"] and removed == [] and more == tools


def test_find_tools_result_lists_only_what_a_fitted_turn_enabled():
    listing = "Tools enabled (you can use them now):\n- send_email: Sends mail.\n- huge: A huge tool."
    assert F.fitted_listing(listing, [], []) == listing                          # nothing swapped: byte-identical
    text = F.fitted_listing(listing, [FakeTool("show_data")], [FakeTool("huge")])
    assert "- send_email: Sends mail." in text and "- huge:" not in text         # refused: no description, no room
    assert text.endswith("Removed to make room (the model's context is small): show_data\n"
                         "Not enabled (the model's context has no room for their definitions): huge")
    only_refused = F.fitted_listing("Tools enabled (you can use them now):\n- huge: A huge tool.", [], [FakeTool("huge")])
    assert only_refused == "Not enabled (the model's context has no room for their definitions): huge"


# --------------------------------------------------------------------------- #
# Through the real ChatRunner: an 8k model, the real prompt and tool definitions
# --------------------------------------------------------------------------- #

async def drain(stream) -> list[dict]:
    return [json.loads(sse[6:]) async for sse in stream]


def turn(conversation_id, text) -> ChatTurnRequest:
    return ChatTurnRequest(conversation_id=conversation_id, message=text, model=MODEL, language="en")


def small_model(services, maximum, server=None):
    """The model's largest context; the fake server reports it loaded with that context (it cannot be more)."""
    from engine.llm.catalogue.model_registry import ModelInfo

    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=maximum, size_bytes=5 << 30)
    services.models._cache = {MODEL: model}
    services.ollama.note_model_context(MODEL, maximum)
    services.ollama._ps_cache = None
    if server is not None:
        server.loaded_context = maximum


def offered(request) -> list[str]:
    return [tool["function"]["name"] for tool in request.get("tools") or []]


def agent_steps(server, before) -> list[dict]:
    """The requests of the turn's loop since `before` (the ones that offer tools: not the side calls)."""
    return [request for request in server.main_requests()[before:] if request.get("tools")]


def request_size(request) -> int:
    return call_context.prompt_tokens(MODEL, request["messages"], request.get("tools"))


class ToolCallingServer(FakeOllamaServer):
    """A main request calls `self.call`, the one after the tool result answers: two steps per turn."""

    def __init__(self):
        super().__init__()
        self.turn_steps = 0
        self.call = ("recall", {"query": "football"})
        self.loaded_context = 16384

    async def handler(self, request):
        import httpx

        body = json.loads(request.content or b"{}") if request.method == "POST" else {}
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": MODEL, "size": 5 << 30, "size_vram": 5 << 30,
                                                          "context_length": self.loaded_context}]})
        if request.url.path == "/api/chat" and body.get("stream"):
            self.chat_requests.append(body)
            self.turn_steps += 1
            if body["messages"][-1].get("role") != "tool" and self.turn_steps < 20:
                call = {"function": {"name": self.call[0], "arguments": self.call[1]}}
                lines = [{"message": {"content": "", "tool_calls": [call]}, "done": False},
                         {"message": {"content": ""}, "done": True, "prompt_eval_count": 10, "eval_count": 5}]
            else:
                lines = [{"message": {"content": "Done."}, "done": False},
                         {"message": {"content": ""}, "done": True, "prompt_eval_count": 10, "eval_count": 5}]
            return httpx.Response(200, content="\n".join(json.dumps(line) for line in lines).encode())
        return await super().handler(request)


@pytest.mark.asyncio
async def test_an_8k_model_answers_with_fewer_tools_across_turns(services, monkeypatch):
    server = ToolCallingServer()
    install(services, server, monkeypatch)
    runner = ChatRunner(services)
    question = "Can you look up the latest results of the Italian football league and summarize them in a table?"
    # Sports results also offer the Society & Culture agent (its note and delegate_task): this test is about fitting
    # the plain tool list, so the on-demand domain agents stay out
    services.settings.agent.domain_agents = False

    # The real size of this turn (stable prompt + tool definitions + note) on a model with a large maximum
    small_model(services, 32768, server)
    conversation = services.conversations.create_conversation(model=MODEL)
    services.permissions.set_full_access(conversation["id"], True)
    await asyncio.wait_for(drain(runner.stream_turn(turn(conversation["id"], question))), 60)
    await asyncio.wait_for(asyncio.gather(*runner._background), 30)
    full = server.main_requests()[0]
    full_size = request_size(full)
    assert full_size + call_context.MIN_REPLY_TOKENS > 8192, full_size      # ~9k: refused on 8k without fitting
    assert full_size > 7000

    # The same chat on an 8k model: answered with fewer tools, the status says so
    small_model(services, 8192, server)
    chat = services.conversations.create_conversation(model=MODEL)
    services.permissions.set_full_access(chat["id"], True)
    before = len(server.main_requests())
    first = await asyncio.wait_for(drain(runner.stream_turn(turn(chat["id"], question))), 60)
    await asyncio.wait_for(asyncio.gather(*runner._background), 30)
    assert not [e for e in first if e["type"] == "error"], first
    statuses = [e for e in first if e["type"] == "status" and e.get("key") == STATUS]
    assert len(statuses) == 1
    steps = agent_steps(server, before)
    assert len(steps) >= 2                                                   # a tool call, then the answer
    assert all(offered(step) == offered(steps[0]) for step in steps)         # the same list in every request
    kept = offered(steps[0])
    # The minimal chat set (tool_fit.MINIMAL_CHAT) is always kept; the other tools go by relevance and by the room
    # left, which changes as tools are added to the registry
    assert set(kept) < set(offered(full)) and {"find_tools", "web_search", "fetch_webpage", "read_file"} <= set(kept)
    assert [name for name in offered(full) if name in kept] == kept          # the order is kept
    assert all(request_size(step) + call_context.MIN_REPLY_TOKENS <= 8192 for step in server.main_requests()[before:])
    decision = [e for e in runner.task_store.events(runner.task_store.latest_run(chat["id"])["id"])
                if e["kind"] == "decision" and e.get("type") == "tool_fit"]
    assert decision and decision[0]["maximum"] == 8192
    # recall_context is the loop's own (recall.py offers it when its schema fits the history budget): not tool_fit's
    assert sorted(decision[0]["dropped"]) == sorted(set(offered(full)) - set(kept) - {"recall_context"})

    # The next turn of the chat reuses the same reduced list (the tool definitions are the cached prefix)
    before = len(server.main_requests())
    await asyncio.wait_for(drain(runner.stream_turn(turn(chat["id"], "And the second division too?"))), 60)
    await asyncio.wait_for(asyncio.gather(*runner._background), 30)
    following = agent_steps(server, before)
    assert following and all(offered(step) == kept for step in following)

    # find_tools in a fitted turn enables only what still fits and names the rest
    server.call = ("find_tools", {"query": "email calendar contacts video music"})
    server.turn_steps = 0                 # its count of 20 also takes the summaries and a rewrite of the earlier turns
    before = len(server.main_requests())
    events = await asyncio.wait_for(drain(runner.stream_turn(turn(chat["id"], "Now the third division"))), 60)
    await asyncio.wait_for(asyncio.gather(*runner._background), 30)
    assert not [e for e in events if e["type"] == "error"]
    result = [e for e in events if e["type"] == "tool_result" and e["name"] == "find_tools"][0]["output"]
    assert "Removed to make room (the model's context is small)" in result
    # find_tools returns at most tool_search.MAX_RESULTS (5) tools: here they fit once others made room, so the
    # refusal note (covered above, test of the note alone) appears only when something is still left out
    listed = result.split("Tools enabled")[1].split("Removed")[0]
    assert "Not enabled (the model's context has no room for their definitions)" in result or listed.count("\n- ") >= 1
    steps = agent_steps(server, before)
    assert len(steps) >= 2 and offered(steps[0]) == kept
    enabled_tools = set(offered(steps[-1])) - set(kept)
    assert enabled_tools and enabled_tools <= set(result.split("Tools enabled")[1].split("Removed")[0].replace(
        "-", " ").replace(":", " ").split())
    assert call_context.tools_tokens(steps[-1]["tools"]) <= call_context.tools_tokens(steps[0]["tools"]) + 5
    assert all(request_size(step) + call_context.MIN_REPLY_TOKENS <= 8192 for step in server.main_requests()[before:])
    server.call = ("recall", {"query": "football"})

    # Setting off: the turn is refused as before (nothing sent)
    services.settings.agent.fit_tools_to_context = False
    F.forget()
    other = services.conversations.create_conversation(model=MODEL)
    before = len(server.main_requests())
    refused = await asyncio.wait_for(drain(runner.stream_turn(turn(other["id"], question))), 60)
    await asyncio.wait_for(asyncio.gather(*runner._background), 30)
    assert [e for e in refused if e["type"] == "error"][-1]["text"].startswith("Prompt is too long")
    assert len(server.main_requests()) == before


@pytest.mark.asyncio
async def test_a_model_that_fits_gets_byte_identical_requests(services, monkeypatch):
    server = FakeOllamaServer()
    install(services, server, monkeypatch)
    small_model(services, 32768)
    runner = ChatRunner(services)
    sent = {}
    for setting in (True, False):
        services.settings.agent.fit_tools_to_context = setting
        conversation = services.conversations.create_conversation(model=MODEL)
        before = len(server.main_requests())
        events = await asyncio.wait_for(drain(runner.stream_turn(turn(conversation["id"], "Hello, how are you?"))), 60)
        await asyncio.wait_for(asyncio.gather(*runner._background), 30)
        assert not [e for e in events if e.get("key") == STATUS]
        request = server.main_requests()[before]
        # the clock and the chat's id differ between two chats: digits and ids masked
        sent[setting] = {"tools": request.get("tools"), "options": request.get("options"),
                         "messages": [re.sub(r"[0-9a-f]{32}|\d", "0", str(m.get("content")))
                                      for m in request["messages"]]}
    assert sent[True] == sent[False] and sent[True]["tools"]

