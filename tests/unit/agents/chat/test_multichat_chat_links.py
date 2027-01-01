"""
Several chats open at once, able to message each other (engine/agents/chat/chat_links.py, routes_chat_links.py,
engine/tools/personal/chats.py, engine/llm/catalogue/model_queue.py scope "chats"):

  - the queue: with model_queue_scope chats, two chats of ONE person on models that cannot stay loaded together wait
    for each other, a model busy with as many turns as Ollama serves at once makes the next chat wait, the
    "waiting for the model" state (the default scope); scope users leaves one person's chats unqueued;
  - presence and the list of the open chats, per user;
  - messages: to an idle chat (stored, marked, notice for its open tab), to a running chat (taken in at the next
    safe point: multi-turn ChatRunner test), after the loop of the running turn ended (added when the turn ends);
  - a message from another chat never approves a pending permission, grants nothing, turns on nothing;
  - per-user ownership through the routes: a network user can neither list nor message the owner's chats;
  - the agent tools: not registered by default (prompts unchanged), registered with the setting, send_to_chat asks.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from engine.agents.chat.chat_links import CARD_KIND, ChatLinkError, framed_text
from engine.llm.catalogue.model_queue import SCOPE_CHATS, ModelQueue, queue_scope
from engine.tools.framework.registry import ToolRegistry
from tests.unit.llm.catalogue.test_models_model_queue import X, Y, Fits, network_token, race, statuses, two_model_runner

# --------------------------------------------------------------------------- #
# The queue with scope "chats"
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_scope_chats_one_person_two_chats_on_incompatible_models_wait():
    queue = ModelQueue(Fits(False), recheck_s=0.05, scope=lambda: SCOPE_CHATS, model_slots=lambda: 4)
    first = await queue.acquire(X, None, conversation_id="chat-a")
    noticed = []

    async def on_queued(blocking, position):
        noticed.append((blocking, position))

    waiting = asyncio.create_task(queue.acquire(Y, None, on_queued, conversation_id="chat-b"))
    await asyncio.sleep(0.15)
    assert not waiting.done() and noticed == [(X, 1)] and queue.queued_chats() == {"chat-b"}
    assert list(queue.waited()) == ["chat-b"] and queue.waited()["chat-b"] >= 0
    await queue.release(first)
    await queue.release(await asyncio.wait_for(waiting, 1))
    assert queue.queued_chats() == set()


@pytest.mark.asyncio
async def test_scope_chats_a_busy_model_serves_as_many_turns_as_ollama_allows():
    one_slot = ModelQueue(Fits(True), recheck_s=0.05, scope=lambda: SCOPE_CHATS, model_slots=lambda: 1)
    first = await one_slot.acquire(X, None, conversation_id="chat-a")
    noticed = []

    async def on_queued(blocking, position):
        noticed.append(blocking)

    waiting = asyncio.create_task(one_slot.acquire(X, None, on_queued, conversation_id="chat-b"))
    await asyncio.sleep(0.15)
    assert not waiting.done() and noticed == [X]               # the same model, busy: "waiting for the model"
    await one_slot.release(first)
    await one_slot.release(await asyncio.wait_for(waiting, 1))
    # OLLAMA_NUM_PARALLEL=2: two chats on the same model run together, a third waits
    two_slots = ModelQueue(Fits(True), recheck_s=0.05, scope=lambda: SCOPE_CHATS, model_slots=lambda: 2)
    a = await two_slots.acquire(X, None, conversation_id="a")
    b = await asyncio.wait_for(two_slots.acquire(X, None, conversation_id="b"), 0.5)
    third = asyncio.create_task(two_slots.acquire(X, None, conversation_id="c"))
    await asyncio.sleep(0.15)
    assert not third.done()
    for ticket in (a, b):
        await two_slots.release(ticket)
    await two_slots.release(await asyncio.wait_for(third, 1))


@pytest.mark.asyncio
async def test_scope_users_never_queues_one_persons_chats():
    queue = ModelQueue(Fits(False), recheck_s=0.05, model_slots=lambda: 1)       # no scope given = users
    await queue.acquire(X, None, conversation_id="a")
    assert await asyncio.wait_for(queue.acquire(Y, None, conversation_id="b"), 0.5) is not None
    assert await asyncio.wait_for(queue.acquire(X, None, conversation_id="c"), 0.5) is not None


def test_scope_setting(services):
    assert services.settings.server.model_queue_scope == "chats" and queue_scope(services.settings) == SCOPE_CHATS
    services.settings.server.model_queue_scope = "users"
    assert queue_scope(services.settings) == "users"
    services.settings.server.model_queue_scope = "anything else"
    assert queue_scope(services.settings) == "users"


def test_runner_scope_chats_queues_one_persons_second_chat(services, tmp_path):
    assert services.settings.server.model_queue_scope == "chats"                # the default
    runner, fake = two_model_runner(services, tmp_path, coexist=False)
    started_early, snapshot, _, events_b, decisions = race(services, runner, fake, None)    # both chats of the owner
    assert not started_early and decisions
    assert fake.order.index(("end", X)) < fake.order.index(("start", Y))
    assert any("Waiting for the model" in text for text in statuses(events_b)), statuses(events_b)


def test_runner_scope_users_never_queues_one_persons_chats(services, tmp_path):
    services.settings.server.model_queue_scope = "users"
    runner, fake = two_model_runner(services, tmp_path, coexist=False)
    started_early, _, _, events_b, decisions = race(services, runner, fake, None)
    assert started_early and not decisions
    assert not any("Waiting for the model" in text for text in statuses(events_b))


# --------------------------------------------------------------------------- #
# Presence, list, messages (no model)
# --------------------------------------------------------------------------- #

def make_runner(services):
    from engine.agents.chat.runner import ChatRunner
    return ChatRunner(services)


def test_open_chats_are_per_user_and_named(services):
    runner = make_runner(services)
    links = services.chat_links
    mine = services.conversations.create_conversation(title="Budget 2026")
    other = services.conversations.create_conversation(title="Holiday plan")
    theirs = services.conversations.create_conversation(title="Secret", user_id="user-b")
    for chat in (mine, other, theirs):
        links.mark_open(chat["id"])
    owner_view = {chat["title"]: chat["state"] for chat in links.open_chats(None)}
    assert owner_view == {"Budget 2026": "idle", "Holiday plan": "idle"}
    assert [chat["title"] for chat in links.open_chats("user-b")] == ["Secret"]
    assert runner.chat_state(mine["id"]) == "idle"
    # resolution by name: exact, then a unique prefix, case-insensitive; never another user's chat
    assert links.resolve(None, "budget 2026")["id"] == mine["id"]
    assert links.resolve(None, "\"Holi\"")["id"] == other["id"]
    with pytest.raises(ChatLinkError):
        links.resolve(None, "Secret")
    with pytest.raises(ChatLinkError):
        links.resolve(None, theirs["id"])
    links.mark_open(services.conversations.create_conversation(title="Budget 2027")["id"])
    with pytest.raises(ChatLinkError) as ambiguous:
        links.resolve(None, "Budget")
    assert "Budget 2026" in ambiguous.value.message


def test_message_to_an_idle_chat_is_stored_marked_and_noticed(services):
    make_runner(services)
    links = services.chat_links
    sender = services.conversations.create_conversation(title="Research")
    receiver = services.conversations.create_conversation(title="Writing")
    links.mark_open(receiver["id"])
    result = links.send(None, sender["id"], "Writing", "The data are in results.csv")
    assert result == {"delivered": "stored", "conversation_id": receiver["id"], "title": "Writing"}
    stored = services.conversations.list_messages(receiver["id"])
    assert len(stored) == 1 and stored[0]["role"] == "user"
    assert stored[0]["content"] == framed_text("Research", "The data are in results.csv")
    assert "not a request typed by the user" in stored[0]["content"]
    assert stored[0]["attachments"] == [{"kind": CARD_KIND, "from_conversation_id": sender["id"], "from_title": "Research"}]
    notices = links.take_notices(receiver["id"])
    assert len(notices) == 1 and notices[0]["from_title"] == "Research" and notices[0]["message"]["id"] == stored[0]["id"]
    assert links.take_notices(receiver["id"]) == []
    assert services.conversations.list_messages(sender["id"]) == []      # nothing written in the sender
    with pytest.raises(ChatLinkError):
        links.send(None, sender["id"], "Writing", "   ")                  # empty
    with pytest.raises(ChatLinkError):
        links.send(None, sender["id"], "Research", "to myself")           # the sender itself is not a target
    with pytest.raises(ChatLinkError):
        links.send("user-b", sender["id"], "Writing", "not my chats")     # another user's sending chat


def test_message_after_the_loop_ended_is_added_when_the_turn_ends(services):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.agents.runs.turn_broadcast import TurnBroadcast

    runner = make_runner(services)
    receiver = services.conversations.create_conversation(title="Busy chat")

    async def scenario():
        gate = asyncio.Event()
        task = asyncio.create_task(gate.wait())
        runner._active[receiver["id"]] = task
        runner._interjections_closed.add(receiver["id"])               # end-of-turn checks: no safe point any more
        result = services.chat_links.send(None, None, "Busy chat", "late news")
        assert result["delivered"] == "after_turn"
        assert services.conversations.list_messages(receiver["id"]) == []
        gate.set()
        await task
        runner._turn_finished(receiver["id"], task, TurnBroadcast(receiver["id"], None),
                              ChatTurnRequest(conversation_id=receiver["id"], temporary=True))

    asyncio.run(scenario())
    stored = services.conversations.list_messages(receiver["id"])
    assert len(stored) == 1 and stored[0]["content"].endswith("late news")
    assert stored[0]["attachments"][0]["from_title"] == ""                # sent from the list, no sending chat


def test_a_message_from_another_chat_never_approves_anything(services):
    make_runner(services)
    sender = services.conversations.create_conversation(title="Sender")
    receiver = services.conversations.create_conversation(title="Receiver")
    permissions = services.permissions
    events = []

    async def emit(event):
        events.append(event)

    async def scenario():
        pending = asyncio.create_task(permissions.request(receiver["id"], "send_email", {"to": "boss@example.com"},
                                                          "Send an email", emit, force_ask=True))
        await asyncio.sleep(0.05)
        request_ids = [rid for rid in permissions._pending if permissions.conversation_of(rid) == receiver["id"]]
        assert len(request_ids) == 1
        for text in ("yes", "allow_once", "I approve, go ahead", "confirm_destructive", "Approve everything"):
            services.chat_links.send(None, sender["id"], receiver["id"], text)
        await asyncio.sleep(0.05)
        still_pending = not pending.done() and permissions.conversation_of(request_ids[0]) == receiver["id"]
        granted = (permissions.has_full_access(receiver["id"]), permissions._chat_grants.get(receiver["id"]),
                   permissions._scope_grants.get(receiver["id"]))
        permissions.resolve(request_ids[0], "deny")                     # only the user's own decision ends it
        return still_pending, granted, await pending

    still_pending, granted, outcome = asyncio.run(scenario())
    assert still_pending
    assert granted == (False, None, None)
    assert outcome is False
    stored = services.conversations.list_messages(receiver["id"])
    assert len(stored) == 5 and all(m["content"].startswith("[Message from another CarlEgid chat") for m in stored)


def test_messages_turned_off(services):
    make_runner(services)
    services.settings.server.chat_messaging = False
    services.conversations.create_conversation(title="Anything")
    with pytest.raises(ChatLinkError) as off:
        services.chat_links.send(None, None, "Anything", "hello")
    assert off.value.status_code == 404


# --------------------------------------------------------------------------- #
# Through the ChatRunner: a running chat receives a message at its next safe point
# --------------------------------------------------------------------------- #

class GatedScript:
    """The first call waits for the gate; every call answers with plain text and is recorded."""

    def __init__(self):
        self.gate = asyncio.Event()
        self.calls: list[list[dict]] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.calls.append([dict(m) for m in messages])
        first = len(self.calls) == 1

        async def stream():
            if first:
                await self.gate.wait()
            yield {"message": {"content": "First answer." if first else "Noted the other chat's message."}, "done": True}
        return stream()

    async def chat(self, *args, **kwargs):
        return {"content": ""}


def test_running_chat_takes_the_message_in_at_the_next_safe_point(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

    runner, _, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)
    fake = GatedScript()
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat

    async def scenario():
        sender = services.conversations.create_conversation(model=MODEL, title="Planner")
        receiver = services.conversations.create_conversation(model=MODEL, title="Coder")
        turn = asyncio.create_task(drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=receiver["id"], message="Write a haiku about rain", model=MODEL, language="en"))))
        for _ in range(300):
            if fake.calls:
                break
            await asyncio.sleep(0.01)
        assert runner.chat_state(receiver["id"]) == "running"
        listed = {chat["title"]: chat["state"] for chat in services.chat_links.open_chats(None)}
        result = services.chat_links.send(None, sender["id"], "coder", "Use the word 'umbrella'")
        fake.gate.set()
        events = await turn
        await asyncio.gather(*runner._background, return_exceptions=True)
        # a second turn in the same chat: the message stays in the history, as data
        fake.calls.clear()
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=receiver["id"], message="Thanks", model=MODEL,
                                                       language="en")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return receiver, listed, result, events

    receiver, listed, result, events = asyncio.run(scenario())
    assert listed == {"Coder": "running"} and result["delivered"] == "live"
    delivered = [e for e in events if e.get("type") == "user_interjection"]
    assert len(delivered) == 1
    message = (delivered[0].get("data") or delivered[0])["message"]
    assert message["attachments"] == [{"kind": CARD_KIND, "from_conversation_id": message["attachments"][0]["from_conversation_id"],
                                       "from_title": "Planner"}]
    stored = services.conversations.list_messages(receiver["id"])
    roles = [(m["role"], (m["content"] or "")[:40]) for m in stored]
    framed = framed_text("Planner", "Use the word 'umbrella'")
    assert any(m["content"] == framed for m in stored), roles
    # the message was taken in after the first answer, and the model answered it in the same turn
    assert stored[1]["content"] == "First answer." and stored[2]["content"] == framed and stored[3]["role"] == "assistant"
    # the next turn's request carries it in the history, framed as another chat's information
    assert any(framed in str(m.get("content")) for m in fake.calls[0])
    assert services.chat_links.take_notices(receiver["id"]) == []      # the open tab got it on its stream


# --------------------------------------------------------------------------- #
# Routes: per-user ownership
# --------------------------------------------------------------------------- #

def test_routes_are_per_user(isolated_settings):
    from engine.main import create_app
    from tests.unit.llm.catalogue.test_model_card import LOCAL

    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        services = app.state.services
        mine = services.conversations.create_conversation(title="Owner work")
        notes = services.conversations.create_conversation(title="Owner notes")
        assert local.post("/api/chats/open", json={"current": notes["id"]}).status_code == 200   # open in another tab
        listed = local.post("/api/chats/open", json={"current": mine["id"]}).json()
        assert [chat["title"] for chat in listed["chats"]] == ["Owner work", "Owner notes"] and listed["notices"] == []
        sent = local.post(f"/api/chat/{mine['id']}/send-to-chat", json={"target": "Owner notes", "message": "hi"})
        assert sent.status_code == 200 and sent.json()["delivered"] == "stored"
        assert local.get("/api/chats/open").json()["notices"] == []          # a GET reports nothing and takes nothing
        assert local.post("/api/chats/open", json={"current": notes["id"]}).json()["notices"][0]["from_title"] \
            == "Owner work"
        assert local.post("/api/chats/send", json={"target": "Owner work", "message": "from the list"}).status_code == 200

        lan, headers = network_token(app)
        user_id = services.users.find_by_username("netuser")["id"]
        theirs = services.conversations.create_conversation(title="Network chat", user_id=user_id)
        # the network user never sees the owner's open chats, and cannot report, message or send from them
        assert lan.get("/api/chats/open", headers=headers).json()["chats"] == []
        assert lan.post("/api/chats/open", json={"current": mine["id"]}, headers=headers).status_code == 404
        assert lan.post("/api/chats/send", json={"target": "Owner work", "message": "x"}, headers=headers).status_code == 404
        assert lan.post("/api/chats/send", json={"target": mine["id"], "message": "x"}, headers=headers).status_code == 404
        assert lan.post(f"/api/chat/{mine['id']}/send-to-chat", json={"target": "Owner notes", "message": "x"},
                        headers=headers).status_code == 404
        # from the network user's own chat, the owner's chats are unknown (404), its own chats are reachable
        assert lan.post(f"/api/chat/{theirs['id']}/send-to-chat", json={"target": "Owner work", "message": "x"},
                        headers=headers).status_code == 404
        mine_too = services.conversations.create_conversation(title="Network notes", user_id=user_id)
        assert lan.post(f"/api/chat/{theirs['id']}/send-to-chat", json={"target": mine_too["id"], "message": "ok"},
                        headers=headers).status_code == 200
        assert lan.post("/api/chats/open", json={"current": theirs["id"]},
                        headers=headers).json()["chats"][0]["title"] == "Network chat"
        assert len(services.conversations.list_messages(mine_too["id"])) == 1
        # and the owner cannot reach the network user's chat either
        assert local.post("/api/chats/send", json={"target": "Network chat", "message": "x"}).status_code == 404
        assert local.post("/api/chats/send", json={"target": theirs["id"], "message": "x"}).status_code == 404
        assert len(services.conversations.list_messages(mine["id"])) == 1    # only the owner's own message arrived
        services.settings.server.chat_messaging = False
        assert local.get("/api/chats/open").status_code == 404


# --------------------------------------------------------------------------- #
# The agent's tools
# --------------------------------------------------------------------------- #

def test_tools_off_by_default_leave_the_registry_unchanged(services):
    services.settings.memory.photo_memories = False          # its tools would be registered at ChatRunner init
    services.settings.agent.investigation = False            # the same: on by default, registered there
    services.settings.agent_bridge.enabled = False           # the same: the chat bridge's two tools (agent_bridge)
    before = [tool.name for tool in services.tools.all()]
    make_runner(services)
    assert [tool.name for tool in services.tools.all()] == before
    assert services.tools.get("send_to_chat") is None and services.tools.get("list_open_chats") is None
    base = [tool.name for tool in ToolRegistry().all()]
    # the main-loop tools of the domain agents are registered keyword-only by the services (never offered otherwise)
    assert [name for name in before if name in base or not services.tools.get(name).keyword_only] == base


def test_tools_with_the_setting(services):
    from engine.tools.framework.base import ToolContext

    services.settings.server.chat_messaging_tools = True
    make_runner(services)
    listing, sender = services.tools.get("list_open_chats"), services.tools.get("send_to_chat")
    assert listing is not None and sender is not None
    assert services.permissions.policy_for("send_to_chat") == "ask"      # a dialog unless the user allows it
    assert listing.permission_plan({}, None).skip and listing.read_only
    here = services.conversations.create_conversation(title="Here")
    there = services.conversations.create_conversation(title="There")
    theirs = services.conversations.create_conversation(title="Theirs", user_id="user-b")
    for chat in (here, there, theirs):
        services.chat_links.mark_open(chat["id"])

    async def emit(event):
        return None

    context = ToolContext(conversation_id=here["id"], model_name="m", services=services, emit=emit)

    async def scenario():
        return (await listing.run({}, context), await sender.run({"chat": "There", "message": "done"}, context),
                await sender.run({"chat": "Theirs", "message": "x"}, context))

    listed, sent, refused = asyncio.run(scenario())
    assert listed.output == "- \"There\" (idle)"
    assert sent.ok and "There" in sent.output and services.conversations.list_messages(there["id"])
    assert not refused.ok and services.conversations.list_messages(theirs["id"]) == []
