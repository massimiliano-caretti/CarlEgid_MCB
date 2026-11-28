"""
Tests of the agent logic without models: permissions, router (fast rules),
context building, heuristic of the truncated answers, objective verifier.
"""

import asyncio

import pytest

from engine.agents.loop.agent_loop import looks_truncated
from engine.agents.specialists.result_verifier import objective_problems
from engine.security.permissions.permission_manager import ALLOW_ALWAYS, DENY, PermissionManager


# --------------------------------------------------------------------------- #
# Permissions
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_permission_flow():
    manager = PermissionManager({"read_file": "auto", "run_shell": "ask"})
    events = []

    async def emit(event):
        events.append(event)
        if event.type == "permission_request":
            manager.resolve(event.data["request_id"], ALLOW_ALWAYS)

    assert await manager.request("chat", "read_file", {}, "", emit) is True and not events
    assert await manager.request("chat", "run_shell", {}, "ls", emit) is True
    events.clear()
    assert await manager.request("chat", "run_shell", {}, "ls", emit) is True and not events   # "always in this chat"
    assert await manager.request("other-chat", "run_shell", {}, "ls", emit) is True and events  # in another chat it asks


@pytest.mark.asyncio
async def test_forced_confirmation_and_denial():
    manager = PermissionManager({"read_file": "auto"})

    async def deny(event):
        if event.type == "permission_request":
            manager.resolve(event.data["request_id"], DENY)

    assert await manager.request("chat", "read_file", {}, "~/.ssh/id_rsa", deny, force_ask=True) is False


# --------------------------------------------------------------------------- #
# Router (fast rules only: no call to the model)
# --------------------------------------------------------------------------- #

# Italian sample messages on purpose: they simulate what an Italian user types
@pytest.mark.asyncio
@pytest.mark.parametrize("message, previous, expected", [
    ("Ciao, come stai?", None, "fast"),
    ("Che ore sono?", None, "fast"),
    ("Crea una presentazione di 5 slide sul machine learning", None, "agent"),
    ("Scrivimi uno script Python che rinomina i file", None, "agent"),
    ("sì continua", "agent", "agent"),
])
async def test_router_rules(message, previous, expected):
    from engine.llm.catalogue.model_router import ModelRouter

    router = ModelRouter(client=None, fast_model="fast", agent_model="agent")
    decision = await router.choose(message, [], previous, {"fast", "agent"})
    assert decision.model == expected


@pytest.mark.asyncio
async def test_router_sends_files_to_agent_and_falls_back():
    from engine.llm.catalogue.model_router import ModelRouter

    router = ModelRouter(client=None, fast_model="fast", agent_model="agent")
    assert (await router.choose("guarda", [{"kind": "file"}], None, {"fast", "agent"})).model == "agent"
    assert (await router.choose("scrivi codice", [], None, {"fast"})).model == "fast"


# --------------------------------------------------------------------------- #
# Heuristics and verifier
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, truncated", [
    ("Here are the", True), ("Here are the results:", True), ("Done.", False), ("See https://x.it/a", False),
    ("| a | b", False), ("Price 120", False), ("```\ncode\n```", False),
])
def test_truncation_heuristic(text, truncated):
    assert looks_truncated(text) is truncated


def test_objective_verifier_finds_missing_files(tmp_path):
    existing = tmp_path / "ok.pdf"
    existing.write_bytes(b"%PDF")
    empty = tmp_path / "empty.docx"
    empty.write_bytes(b"")
    problems = objective_problems([("run_python", False), ("run_python", True), ("create_document", False)],
                                  [{"path": str(existing)}, {"path": str(empty)}, {"path": str(tmp_path / "missing.png")}])
    text = " ".join(problems)
    assert "empty.docx" in text and "missing.png" in text and "create_document" in text and "run_python" not in text


# --------------------------------------------------------------------------- #
# Context
# --------------------------------------------------------------------------- #

def test_context_split_never_starts_with_orphan_tool_message():
    from engine.llm.context.context_builder import ContextBuilder
    from engine.llm.catalogue.model_registry import ModelInfo

    history = [{"seq": 1, "role": "user", "content": "x" * 4000, "attachments": [], "created_at": None}]
    history += [{"seq": 2, "role": "assistant", "content": "", "tool_calls": [{"id": "1", "name": "t", "arguments": {}}], "attachments": []},
                {"seq": 3, "role": "tool", "content": "result", "tool_name": "t", "attachments": []},
                {"seq": 4, "role": "assistant", "content": "end", "tool_calls": [], "attachments": []}]
    model = ModelInfo(name="m", capabilities=["tools"], context_length=8000)
    split = asyncio.run(ContextBuilder(8000).convert_and_split(history, model, budget_tokens=30))
    assert split.kept and split.kept[0]["role"] != "tool"
    assert split.dropped_stored


# --------------------------------------------------------------------------- #
# Turns that continue without listeners (page closed) and reconnection
# --------------------------------------------------------------------------- #

def test_turn_broadcast_replay_is_compact():
    import asyncio

    from engine.agents.runs.turn_broadcast import TurnBroadcast
    from engine.core import stream_events as ev

    async def scenario():
        broadcast = TurnBroadcast("c1", None)
        broadcast.start_seq = 7
        for event in [ev.status("one"), ev.token("Hel"), ev.token("lo"), ev.permission_request("r1", "run_shell", {}, "x"),
                      ev.permission_resolved("r1", "allow_once"), ev.permission_request("r2", "run_shell", {}, "y"),
                      ev.status("two")]:
            await broadcast.emit(event)
        queue = broadcast.subscribe(replay=True)
        replayed = [queue.get_nowait() for _ in range(queue.qsize())]
        await broadcast.emit(ev.token("!"))
        live = queue.get_nowait()
        broadcast.finish()
        return replayed, live, queue.get_nowait()

    replayed, live, closing = asyncio.run(scenario())
    assert [e.type for e in replayed] == ["resume", "token", "permission_request", "status"]
    assert replayed[0].data["after_seq"] == 7 and replayed[1].data["text"] == "Hello"
    assert replayed[2].data["request_id"] == "r2" and replayed[3].data["text"] == "two"
    assert live.data["text"] == "!" and closing is None


def test_turn_survives_disconnect_and_can_be_resumed(services):
    import asyncio
    import json

    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.core import stream_events as ev

    runner = ChatRunner(services)

    async def scenario():
        gate = asyncio.Event()

        async def fake_turn(request, conversation, emit):
            await emit(ev.token("first part"))
            await gate.wait()
            await emit(ev.token(" and second"))
            await emit(ev.done())

        runner._run_turn = fake_turn
        stream = runner.stream_turn(ChatTurnRequest(conversation_id=None, message="ciao"))
        first = json.loads((await stream.__anext__())[6:])
        conversation_id = first["conversation"]["id"]
        await stream.__anext__()                      # "first part"
        await stream.aclose()                         # the page closes
        await asyncio.sleep(0)
        still_busy = runner.is_busy(conversation_id)

        resumed = runner.resume_stream(conversation_id)
        events = [json.loads((await resumed.__anext__())[6:]) for _ in range(2)]
        gate.set()
        async for sse in resumed:
            events.append(json.loads(sse[6:]))
        await asyncio.sleep(0)
        return still_busy, events, runner.is_busy(conversation_id)

    still_busy, events, busy_after = asyncio.run(scenario())
    assert still_busy is True and busy_after is False
    assert [e["type"] for e in events] == ["resume", "token", "token", "done"]
    assert events[1]["text"] == "first part" and events[2]["text"] == " and second"
