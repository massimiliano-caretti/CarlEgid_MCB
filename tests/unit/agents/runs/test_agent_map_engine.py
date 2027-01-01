"""
AGM-1, the agents map (engine/agents/runs/agent_board.py, agent_runs.py):

  - the registry's records carry the parent, title, model, tokens and tool count; the "agents" event too, and the end
    of an agent sends it once more under "done" with its result; "kept" counts the map's agents
  - a sub-agent's loop is followed: model calls give model and tokens, its words / reasoning and each tool call with
    its input and (cut) output become the steps of the transcript, the arguments as emitted (secrets masked)
  - stop: the agent and its children end at their next safe point (AgentStopped), recorded "stopped" even when the
    caller catches it; stop_all; nothing runs: nothing asked
  - messages: a running specialist's inbox (read by its safe point), the answer to a waiting run, a refusal with the
    reason otherwise; dismiss only finished agents; the limits (records, steps)
  - the map's stream: board, detail, batched updates, steps only of the followed agent, a dismissed agent gone
  - a delegate_parallel turn through ChatRunner leaves both explorers on the chat's map, finished, with model and result
"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from engine.agents.runs import agent_board, agent_runs
from engine.agents.runs.transcripts import EphemeralTranscript
from engine.agents.runs.turn_trace import TurnTrace
from engine.core.stream_events import StreamEvent


@pytest.fixture(autouse=True)
def fresh_boards():
    agent_board._BOARDS.clear()
    yield
    agent_runs.install(None)
    agent_board._BOARDS.clear()


def fake_loop(model: str = "qwen-test"):
    emitted: list[StreamEvent] = []

    async def emit(event):
        emitted.append(event)

    loop = SimpleNamespace(_config=SimpleNamespace(model=SimpleNamespace(name=model)), trace=TurnTrace(None, "c1"),
                           _ctx=SimpleNamespace(emit=emit), _transcript=EphemeralTranscript("task", 8192),
                           _end_turn_text="", _last_answer_text="")
    return loop, emitted


async def one_step(loop, call_id="k1", output="x" * 9000, arguments=None):
    loop.trace.record_call(model=loop._config.model.name, options={}, messages=[], tools=None,
                           final={"prompt_eval_count": 1000, "eval_count": 50})
    arguments = arguments or {"path": "engine/main.py", "token": "••••••"}
    loop._transcript.add_assistant("I read the entry point.", "Where does it start?",
                                   [{"id": call_id, "name": "read_file", "arguments": arguments}], "m", "id1")
    await loop._ctx.emit(StreamEvent("tool_call", {"call_id": call_id, "name": "read_file", "arguments": arguments,
                                                   "agent": "coder"}))
    await loop._ctx.emit(StreamEvent("tool_result", {"call_id": call_id, "name": "read_file", "output": output,
                                                     "ok": True, "agent": "coder"}))


def test_records_events_and_the_followed_loop():
    sent: list[StreamEvent] = []
    registry = agent_runs.AgentRegistry(sent.append, conversation_id="c1", user_id="u1")
    agent_runs.install(registry)
    loop, emitted = fake_loop()
    child_loop, _ = fake_loop("small-model")
    original = loop._ctx.emit

    async def scenario():
        with agent_runs.run("coder", "specialist", "Fix the parser of the dates\nlong details", loop=loop) as outer:
            await one_step(loop)
            with agent_runs.run("explorer", "explorer", "Who calls parse_date?", loop=child_loop) as inner:
                await one_step(child_loop, "k2", "short")
                await one_step(loop, "k9", "not the child's")      # the parent's own call in the child's block
                child_loop._last_answer_text = "In dates.py"
            loop._last_answer_text = "Fixed."
        agent_runs.settle(outer, "Fixed the parser.", run="coder-1")
        return outer, inner

    outer, inner = asyncio.run(scenario())
    board = agent_board.existing("c1")
    first, second = board.get(outer), board.get(inner)
    assert second["parent"] == outer and first["parent"] == ""
    assert first["title"] == "Fix the parser of the dates" and first["prompt"].endswith("long details")
    assert (first["model"], first["tokens"], first["tools"]) == ("qwen-test", 2100, 1)   # its own loop's calls only
    assert (second["model"], second["tokens"], second["tools"]) == ("small-model", 1050, 1)
    assert first["state"] == second["state"] == "finished" and first["result"] == "Fixed the parser."
    assert second["result"] == "In dates.py" and first["run"] == "coder-1"
    kinds = [(s["kind"], s.get("name")) for s in first["steps"]]
    assert kinds == [("thinking", None), ("tool", "read_file")]
    thinking, tool = first["steps"]
    assert thinking["thinking"] == "Where does it start?" and thinking["text"] == "I read the entry point."
    assert tool["description"] == "engine/main.py" and '"token": "••••••"' in tool["input"]
    assert len(tool["output"]) == agent_board.OUTPUT_CHARS and tool["output_chars"] == 9000 and tool["ok"] is True
    assert len(emitted) == 4 and loop._ctx.emit is original  # every event still reaches the turn; emit restored

    events = [e.data for e in sent]
    assert events[0]["agents"][0]["title"] == "Fix the parser of the dates" and events[0]["kept"] == 1
    assert set(agent_runs.EVENT_FIELDS) == set(events[0]["agents"][0])
    done = [e for e in events if e.get("done")]
    assert [d["done"][0]["id"] for d in done] == [inner, outer]
    assert done[0]["done"][0]["result"] == "In dates.py" and done[0]["done"][0]["state"] == "finished"
    assert done[-1]["count"] == 0 and done[-1]["kept"] == 2
    assert "done" not in registry.last_event.data             # a reconnecting client never gets a stale "done"


def test_stop_ends_the_agent_and_its_children_at_their_safe_point():
    registry = agent_runs.AgentRegistry(None, conversation_id="c2")
    agent_runs.install(registry)
    with pytest.raises(agent_runs.AgentStopped):
        with agent_runs.track("coder #1", "arena", "Attempt one", agent_runs.STARTING) as parent:
            with agent_runs.run("coder #1", "arena", "Attempt one"):
                with agent_runs.run("explorer", "explorer", "Look") as child:
                    board = registry.board
                    assert board.stop(parent) == [parent, child] and board.stop(parent) == []
                    try:
                        agent_runs.check_stop()                 # the child's safe point; its caller catches it
                    except agent_runs.AgentStopped:
                        pass
                agent_runs.check_stop()                         # the parent's safe point
    assert board.get(parent)["state"] == board.get(child)["state"] == "stopped"
    assert board.stop_all() == []
    agent_runs.check_stop()                                     # outside any agent: nothing


def test_messages_dismiss_and_limits(monkeypatch):
    registry = agent_runs.AgentRegistry(None, conversation_id="c3")
    agent_runs.install(registry)
    loop, _ = fake_loop()
    with agent_runs.run("researcher", "specialist", "Find the docs", loop=loop, inbox=True) as rid:
        board = registry.board
        assert board.messaging(board.get(rid)) == ("inbox", "")
        assert board.message(rid, "  look in docs/ first ") == {"via": "inbox"}
        assert agent_runs.take_inbox() == ["look in docs/ first"] and agent_runs.take_inbox() == []
        assert board.dismiss(rid) is None                       # still working
    with agent_runs.run("explorer", "explorer", "Where?") as plain:
        with pytest.raises(agent_board.MessageRefused):
            board.message(plain, "hello")                       # it reads no message while it works
    agent_runs.settle(rid, "Asked which docs", waiting=True, run="researcher-1")
    assert board.get(rid)["state"] == "waiting"
    monkeypatch.setattr(agent_board.AgentBoard, "_waiting_run", lambda self: "researcher-1")
    assert board.message(rid, "the API docs") == {"via": "chat", "text": "the API docs"}
    monkeypatch.setattr(agent_board.AgentBoard, "_waiting_run", lambda self: "")
    with pytest.raises(agent_board.MessageRefused):
        board.message(rid, "again")                             # no kept run, no services: cannot continue
    with pytest.raises(agent_board.MessageRefused):
        board.message(rid, "   ")
    assert board.dismiss(rid) == 1 and board.get(rid) is None and board.dismiss_ended() == 1

    monkeypatch.setattr(agent_board, "MAX_RECORDS", 3)
    monkeypatch.setattr(agent_board, "MAX_STEPS", 2)
    ids = []
    for n in range(5):
        with agent_runs.run("explorer", "explorer", f"Question {n}") as one:
            ids.append(one)
    assert [s["id"] for s in board.summaries()] == ids[-3:]     # the oldest finished went first
    entry = board.get(ids[-1])
    for n in range(4):
        board.add_step(entry, {"kind": "thinking", "text": f"t{n}"})
    assert [s["n"] for s in entry["steps"]] == [3, 4] and entry["steps_dropped"] == 2
    assert board.summary(entry)["steps"] == 4


def test_the_stream_batches_and_follows_one_agent():
    registry = agent_runs.AgentRegistry(None, conversation_id="c4")
    agent_runs.install(registry)

    async def scenario():
        with agent_runs.run("explorer", "explorer", "Old one") as old:
            pass
        board = registry.board
        received: list[StreamEvent] = []

        async def never():
            return False

        async def read(agent):
            async for event in board.follow(agent, never):
                received.append(event)

        reader = asyncio.create_task(read(old))
        await asyncio.sleep(0.01)
        with agent_runs.run("coder", "specialist", "New one") as new:
            entry = board.get(new)
            board.add_step(entry, {"kind": "thinking", "text": "not followed"})
            board.add_step(board.get(old), {"kind": "thinking", "text": "followed"})
            await asyncio.sleep(agent_board.THROTTLE_S + 0.1)
        board.dismiss(old)
        await asyncio.sleep(agent_board.THROTTLE_S + 0.1)
        reader.cancel()
        return old, new, received

    old, new, received = asyncio.run(scenario())
    types = [e.type for e in received]
    assert types[:2] == ["agent_board", "agent_detail"] and received[1].data["agent"]["id"] == old
    steps = [e.data for e in received if e.type == "agent_step"]
    assert steps == [{"id": old, "step": {"kind": "thinking", "text": "followed", "n": 1}}]
    updates = [a["id"] for e in received if e.type == "agent_update" for a in e.data["agents"]]
    assert new in updates and len(updates) <= 3                 # batched: never one event per change
    assert {"type": "agent_gone", "id": old} in [{"type": e.type, **e.data} for e in received]


def test_the_extra_fields_cost_little():
    """The event of 4 running agents before (6 fields) and now (11 fields): bytes and build time."""
    registry = agent_runs.AgentRegistry(lambda event: None, conversation_id="c5")
    for n in range(4):
        registry.start(f"coder #{n}", "arena", f"Attempt {n} on the parser of the dates in engine/text/dates.py")
    event = registry.event()
    old = {"agents": [{k: a[k] for k in ("id", "name", "kind", "task", "started_at", "state")}
                      for a in event.data["agents"]], "count": 4, "now": event.data["now"]}
    new_bytes, old_bytes = len(json.dumps(event.data)), len(json.dumps(old))
    started = time.perf_counter()
    for _ in range(2000):
        registry.event()
    per_event_us = (time.perf_counter() - started) / 2000 * 1e6
    print(f"agents event: {old_bytes} -> {new_bytes} bytes, {per_event_us:.1f} us to build")
    assert new_bytes < old_bytes * 2 and per_event_us < 500


# --------------------------------------------------------------------------- #
# Through the chat runner (the scripted explorers of test_agents_badge_engine.py)
# --------------------------------------------------------------------------- #

def test_a_parallel_delegation_leaves_its_agents_on_the_chat_map(services):
    from tests.unit.agents.runs.test_agents_badge_engine import ANSWER, MODEL, run_turns

    cid, _, turns = run_turns(services, ["Where is greet defined and who calls it?"])
    agents = [e for e in turns[0] if e["type"] == "agents"]
    assert agents[-1]["kept"] == 2 and len([e for e in agents if e.get("done")]) == 2
    board = agent_board.existing(cid)
    records = board.summaries()
    assert [r["title"] for r in records] == ["Where is greet defined?", "Who calls greet?"]
    assert {r["state"] for r in records} == {"finished"} and {r["model"] for r in records} == {MODEL}
    detail = board.detail(board.get(records[0]["id"]))
    assert ANSWER.splitlines()[1] in detail["result"] and detail["prompt"] == "Where is greet defined?"
    assert detail["message"] == "" and detail["message_note"]
