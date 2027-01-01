"""
Running sub-agents of a turn (agents/agent_runs.py): the "agents" stream events behind "● 2 agents running".

  - a scripted delegate_parallel run through ChatRunner: two explorers start, one ends, then none (multi-turn)
  - the requests sent to the model are byte-identical with and without the registry (UI-only events)
  - the events are never stored with the turn, a reconnecting listener gets the current list after the replay,
    the end of the turn clears a list left behind
  - an entry owned by track() is reused by the agent loop inside it (queued -> running -> scoring, one entry)
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.agents.runs import agent_runs
from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.runs.turn_broadcast import TurnBroadcast
from engine.core.stream_events import StreamEvent
from engine.llm.catalogue.model_registry import ModelInfo

MODEL = "m-test"
EXPLORER_MARK = "code EXPLORER"
SLOW_QUESTION = "Who calls greet"           # the second explorer answers later than the first one
ANSWER = "## Answer\nIn greet.py.\n## References\n- greet.py:1"


def text_chunk(text):
    return [{"message": {"content": text}, "done": True}]


def call_chunk(name, arguments):
    return [{"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]},
             "done": True}]


class ScriptedModel:
    """Main agent: delegate_parallel of two explorers, then an answer. Explorers: one answer each, the slow one later."""

    def __init__(self, turns: int = 1):
        self.main = []
        for _ in range(turns):
            self.main += [call_chunk("delegate_parallel", {"tasks": [
                {"agent": "explorer", "task": "Where is greet defined?"},
                {"agent": "explorer", "task": f"{SLOW_QUESTION}?"}]}), text_chunk("Both explorers answered.")]
        self.requests: list[str] = []

    def __call__(self, model, messages, tools=None, think=None, options=None):
        self.requests.append(json.dumps({"model": model, "messages": messages, "tools": tools, "think": think,
                                         "options": options}, sort_keys=True, default=str))
        flat = json.dumps(messages)
        explorer = EXPLORER_MARK in str(messages[0].get("content") or "")
        script = text_chunk(ANSWER) if explorer else (self.main.pop(0) if self.main else text_chunk("Done."))
        delay = (0.25 if SLOW_QUESTION in flat else 0.05) if explorer else 0

        async def stream():
            if delay:
                await asyncio.sleep(delay)
            for chunk in script:
                yield chunk
        return stream()


def offline(services, routed):
    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192)
    tools = [services.tools.get("delegate_parallel")]

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def select(*args, **kwargs):
        return list(tools)

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    async def chat(*args, **kwargs):
        return {"content": ""}

    async def allow(*args, **kwargs):
        return True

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
    services.ollama.chat_stream = routed
    services.ollama.chat = chat
    services.ollama.embed = nothing
    services.permissions.request = allow


async def drain(stream):
    return [json.loads(sse[6:]) async for sse in stream]


def request(conversation_id, text):
    return ChatTurnRequest(conversation_id=conversation_id, message=text, model=MODEL, effort="fast", language="en")


def run_turns(services, texts):
    cid = services.conversations.create_conversation()["id"]
    routed = ScriptedModel(turns=len(texts))
    offline(services, routed)
    runner = ChatRunner(services)

    async def scenario():
        turns = []
        for text in texts:
            turns.append(await drain(runner.stream_turn(request(cid, text))))
            await asyncio.sleep(0)
        return turns

    return cid, routed, asyncio.run(scenario())


def test_delegate_parallel_through_chat_runner_lists_the_running_agents(services):
    cid, _, turns = run_turns(services, ["Where is greet defined and who calls it?", "Check again, please"])
    for events in turns:
        assert not [e for e in events if e["type"] == "error"], events
        assert events[-1]["type"] == "done"
        agents = [e for e in events if e["type"] == "agents"]
        # two explorers start, the fast one ends, then none
        assert [e["count"] for e in agents] == [1, 2, 1, 0]
        assert [len(e["agents"]) for e in agents] == [e["count"] for e in agents]
        both = agents[1]["agents"]
        assert [a["name"] for a in both] == ["explorer", "explorer"]
        assert {a["kind"] for a in both} == {"explorer"} and {a["state"] for a in both} == {"running"}
        assert [a["task"] for a in both] == ["Where is greet defined?", "Who calls greet?"]
        assert len({a["id"] for a in both}) == 2
        assert all(isinstance(a["started_at"], float) and a["started_at"] <= agents[1]["now"] for a in both)
        assert agents[2]["agents"][0]["task"] == "Who calls greet?"   # the slow one remains
        # the events are UI-only: before the final answer, never inside a stored message
        assert events.index(agents[-1]) < len(events) - 1
    stored = json.dumps(services.conversations.list_messages(cid))
    assert '"agents"' not in stored and "started_at" not in stored


def test_model_requests_are_byte_identical_without_the_registry(services, monkeypatch, frozen_clock):
    texts = ["Where is greet defined and who calls it?", "Check again, please"]
    cid_on, with_registry, turns = run_turns(services, texts)
    assert any(e["type"] == "agents" for e in turns[0])
    monkeypatch.setattr(agent_runs, "current", lambda: None)            # the feature switched off
    cid_off, without_registry, turns_off = run_turns(services, texts)
    assert not any(e["type"] == "agents" for events in turns_off for e in events)

    # The only difference allowed: the id of the chat (its working folder); parallel explorers may call the model
    # in either order
    on = sorted(r.replace(cid_on, "<chat>") for r in with_registry.requests)
    off = sorted(r.replace(cid_off, "<chat>") for r in without_registry.requests)
    assert len(on) == len(off) > 4
    assert on == off


def test_reconnect_gets_the_current_list_and_the_end_clears_it():
    async def scenario():
        broadcast = TurnBroadcast("c1", None)
        live = broadcast.subscribe()
        registry = broadcast.agents
        first = registry.start("coder #2", "arena", "Fix the parser\nmore details", agent_runs.STARTING)
        registry.start("researcher", "specialist", "Find the docs")
        registry.update(first, agent_runs.RUNNING)
        await broadcast.emit(StreamEvent("token", {"text": "hello"}))
        replayed = broadcast.subscribe(replay=True)
        replay = []
        while not replayed.empty():
            replay.append(replayed.get_nowait())
        stored = [e.type for e in broadcast.events]
        broadcast.finish()
        received = []
        while not live.empty():
            received.append(live.get_nowait())
        return replay, stored, received

    replay, stored, received = asyncio.run(scenario())
    assert "agents" not in stored                                       # never stored with the turn (no journal)
    assert replay[0].type == "resume" and replay[-1].type == "agents"
    assert [a["name"] for a in replay[-1].data["agents"]] == ["coder #2", "researcher"]
    assert replay[-1].data["agents"][0]["state"] == "running"
    assert replay[-1].data["agents"][0]["task"] == "Fix the parser"
    agents = [e for e in received if e is not None and e.type == "agents"]
    assert [e.data["count"] for e in agents] == [1, 2, 2, 0]           # finish(): the list left behind is cleared
    assert received[-1] is None


def test_track_owns_one_entry_that_the_agent_loop_reuses():
    sent: list[StreamEvent] = []
    registry = agent_runs.AgentRegistry(sent.append, clock=lambda: 100.0)
    agent_runs.install(registry)
    try:
        with agent_runs.track("coder", "specialist", "Write the docs", agent_runs.QUEUED) as owned:
            with agent_runs.run("coder", "specialist", "Write the docs") as inner:
                assert inner == owned
                with agent_runs.run("explorer", "explorer", "Nested question") as nested:
                    assert nested != owned
            agent_runs.update(owned, agent_runs.SCORING)
    finally:
        agent_runs.install(None)
    states = [[(a["name"], a["state"]) for a in e.data["agents"]] for e in sent]
    assert states == [
        [("coder", "queued")], [("coder", "running")], [("coder", "running"), ("explorer", "running")],
        [("coder", "running")], [("coder", "scoring")], [],
    ]
    with agent_runs.run("coder", "specialist", "no turn") as nothing:   # no turn running: a no-op
        assert nothing is None
