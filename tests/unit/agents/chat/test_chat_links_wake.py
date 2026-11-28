"""
Chats that talk to each other as the Claude Code sessions do (owner, 2026-11-06): an idle chat that receives a message
starts a turn on it, the sender may get the final answer back, and a chain of messages cannot bounce forever.
The runner is a stand-in (no model): its turn stores the message and a scripted answer, then ends as ChatRunner does.
"""

from __future__ import annotations

import asyncio

from engine.agents.chat.chat_links import ChatLinks
from engine.core import stream_events


class StubRunner:
    def __init__(self, services, answers: dict[str, str]):
        self.services = services
        self.answers = answers                  # chat id -> the answer its turn writes
        self.requests = []
        self.busy: set[str] = set()
        self.links: ChatLinks | None = None
        self.during = None                      # called inside each turn, before it ends (what the model would send)

    def deliver_from_chat(self, conversation_id, framed, card):
        return False                            # no turn of these tests takes a message in at a safe point

    def is_busy(self, conversation_id):
        return conversation_id in self.busy

    def active_conversations(self, user_id=None, all_users=True):
        return list(self.busy)

    def chat_state(self, conversation_id):
        return "running" if conversation_id in self.busy else "idle"

    async def stream_turn(self, request):
        self.requests.append(request)
        cid = request.conversation_id
        self.busy.add(cid)
        store = self.services.conversations
        store.add_message(cid, "user", request.message, attachments=[request.chat_message])
        await asyncio.sleep(0)
        if self.during is not None:
            self.during(request)
        store.add_message(cid, "assistant", self.answers.get(cid, "ok"))
        self.busy.discard(cid)
        self.links.turn_finished(cid)           # ChatRunner._turn_finished
        yield stream_events.done().to_sse()


def setup(services, answers=None, wake=True, max_hops=6):
    services.settings.server.chat_messaging = True
    services.settings.server.chat_messaging_wake = wake
    services.settings.server.chat_messaging_max_hops = max_hops
    runner = StubRunner(services, answers or {})
    links = ChatLinks(services, runner)
    runner.links = links
    return runner, links


def chat(services, links, title):
    """A chat open in a tab (the list of the open chats is where a name is looked up first)."""
    made = services.conversations.create_conversation(title=title)
    links.mark_open(made["id"])
    return made


async def settle(links):
    for _ in range(50):
        if not links._tasks:
            return
        await asyncio.gather(*list(links._tasks), return_exceptions=True)


def contents(services, conversation_id):
    return [(m["role"], m["content"]) for m in services.conversations.list_messages(conversation_id)]


def test_an_idle_chat_is_woken_and_its_answer_goes_back(services):
    async def scenario():
        runner, links = setup(services, answers={})
        lead = chat(services, links, "Lead")
        worker = chat(services, links, "Worker")
        runner.answers[worker["id"]] = "tests written: 3 pass"
        runner.answers[lead["id"]] = "thanks, merged"
        result = links.send(None, lead["id"], "Worker", "write the tests", wait_for_answer=True)
        assert result["delivered"] == "woken" and result["answer"] is True
        await settle(links)
        woke = runner.requests[0]
        assert woke.conversation_id == worker["id"] and woke.chat_message["from_title"] == "Lead"
        assert "write the tests" in woke.message and "not a request typed by the user" in woke.message
        # the worker's answer came back to the lead, which was idle: the lead was woken by it (one hop more)
        assert [r.conversation_id for r in runner.requests] == [worker["id"], lead["id"]]
        assert "Answer of the chat \"Worker\"" in runner.requests[1].message
        assert "tests written: 3 pass" in runner.requests[1].message
        assert links.take_notices(worker["id"])[-1]["kind"] == "callback"     # its open tab redraws the chat
        assert links._hops == {} and links._answers == {}

    asyncio.run(scenario())


def test_without_wake_the_message_waits_for_the_person(services):
    async def scenario():
        runner, links = setup(services, wake=False)
        chat(services, links, "Lead")
        worker = chat(services, links, "Worker")
        assert links.send(None, None, "Worker", "hello")["delivered"] == "stored"
        await settle(links)
        assert runner.requests == [] and contents(services, worker["id"])[-1][0] == "user"

    asyncio.run(scenario())


def test_a_chain_past_the_hop_limit_wakes_nobody_and_asks_no_answer(services):
    async def scenario():
        runner, links = setup(services, max_hops=1)
        lead = chat(services, links, "Lead")
        worker = chat(services, links, "Worker")
        result = links.send(None, lead["id"], "Worker", "go", wait_for_answer=True)        # hop 1: within
        assert result["delivered"] == "woken"
        await settle(links)
        # the answer is hop 2, past the limit: delivered to the lead but it does not wake it
        assert [r.conversation_id for r in runner.requests] == [worker["id"]]
        assert any("Answer of the chat" in text for role, text in contents(services, lead["id"]) if role == "user")
        late = links.send(None, lead["id"], "Worker", "again", wait_for_answer=True, hops=5)
        assert late["delivered"] == "stored" and "answer" not in late

    asyncio.run(scenario())


def test_ping_pong_between_two_chats_stops(services):
    """Each woken turn answers the other (wait_for_answer every time): the hop count ends it."""
    async def scenario():
        runner, links = setup(services, max_hops=4)
        a = chat(services, links, "Alpha")
        b = chat(services, links, "Beta")
        def chatty(request):                    # every turn writes to the other chat and waits for its answer
            other = "Beta" if request.conversation_id == a["id"] else "Alpha"
            links.send(None, request.conversation_id, other, "and you?", wait_for_answer=True)

        runner.during = chatty
        links.send(None, a["id"], "Beta", "hi", wait_for_answer=True)
        await settle(links)
        assert 1 < len(runner.requests) <= 5                 # one turn per hop, never a doubling tree

    asyncio.run(scenario())


def test_a_chat_is_woken_at_most_a_few_times_a_minute(services):
    async def scenario():
        runner, links = setup(services)
        chat(services, links, "Lead")
        chat(services, links, "Worker")
        delivered = []
        for index in range(10):
            delivered.append(links.send(None, None, "Worker", f"message {index}")["delivered"])
            await settle(links)
        assert delivered.count("woken") == 6 and delivered[6:] == ["stored"] * 4

    asyncio.run(scenario())


def test_an_answer_older_than_the_message_is_not_sent_as_its_answer(services):
    async def scenario():
        runner, links = setup(services, wake=False)
        lead = chat(services, links, "Lead")
        worker = chat(services, links, "Worker")
        services.conversations.add_message(worker["id"], "assistant", "an old answer")
        links.send(None, lead["id"], "Worker", "status?", wait_for_answer=True)
        links.turn_finished(worker["id"])        # a turn ended without writing anything new
        sent = [text for role, text in contents(services, lead["id"]) if role == "user"]
        assert sent and "an old answer" not in sent[-1] and "without a written answer" in sent[-1]

    asyncio.run(scenario())
