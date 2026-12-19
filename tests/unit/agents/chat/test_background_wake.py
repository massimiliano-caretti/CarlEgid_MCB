"""
A finished background task wakes its idle chat (engine/agents/chat/background_wake.py, T17): through the same path as a
message from another chat (ChatLinks.start_woken_turn), one wake for tasks finishing together, never during a turn of
the chat (the step note tells it; what no step note took wakes it when that turn ends), at most
agent.background_wake_per_hour wakes an hour and MAX_HOPS in a chain, never a temporary or deleted chat, a stopped task
or a network user's chat (unless agent.background_wake_network_users); off = no wake, the task left for the step note.
The runner is a stand-in (no model): its turn stores the message and an answer, then ends as ChatRunner does.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.agents.chat import background_wake as bw
from engine.agents.chat.background_wake import BackgroundWake
from engine.agents.chat.chat_links import ChatLinks
from engine.agents.runs import background_registry as br
from engine.core import stream_events


class StubRunner:
    def __init__(self, services):
        self.services = services
        self.requests = []
        self.busy: set[str] = set()
        self.links: ChatLinks | None = None
        self.wake: BackgroundWake | None = None

    def deliver_from_chat(self, conversation_id, framed, card):
        return False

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
        store.add_message(cid, "user", request.message, attachments=[request.background_task])
        await asyncio.sleep(0)
        store.add_message(cid, "assistant", "the build failed: a missing header")
        self.busy.discard(cid)
        self.links.turn_finished(cid)               # ChatRunner._turn_finished
        self.wake.turn_finished(cid)
        yield stream_events.done().to_sse()


@pytest.fixture()
def woken(services, monkeypatch):
    monkeypatch.setattr(bw, "DEBOUNCE_S", 0.02)
    services.settings.agent.background_wake = True
    services.settings.agent.background_wake_per_hour = 6
    services.settings.agent.background_wake_network_users = False
    runner = StubRunner(services)
    runner.links = ChatLinks(services, runner)
    runner.wake = BackgroundWake(services, runner)
    return services, runner


def finished(services, conversation_id, label="build", code=1, tmp_path=None, **fields):
    output = ""
    if tmp_path is not None:
        output = tmp_path / f"{label}.log"
        output.write_text("compiling\nerror: missing header foo.h\n")
    task = services.background_tasks.register(conversation_id, br.KIND_SHELL, label, command=f"make {label}",
                                              output_path=output, **fields)
    services.background_tasks.finish(task, code)
    return task


async def settle(runner, rounds=4):
    for _ in range(rounds):
        await asyncio.sleep(bw.DEBOUNCE_S * 2)
        while runner.links._tasks:
            await asyncio.gather(*list(runner.links._tasks), return_exceptions=True)
            await asyncio.sleep(0)   # gather over finished tasks does not yield: let their discard callbacks run


def test_an_idle_chat_is_woken_with_the_note(woken, tmp_path):
    services, runner = woken

    async def scenario():
        chat = services.conversations.create_conversation(title="Builds")
        task = finished(services, chat["id"], tmp_path=tmp_path)
        await settle(runner)
        return chat, task

    chat, task = asyncio.run(scenario())
    assert len(runner.requests) == 1
    request = runner.requests[0]
    assert request.conversation_id == chat["id"] and not request.autonomous    # permissions still asked
    first = request.message.splitlines()[0]
    assert first == (f"[Background task finished] 'build' (make build): exit 1; last lines: compiling | error: missing "
                     f"header foo.h; full output: {tmp_path / 'build.log'} (shell_session action='logs', name='build')")
    assert request.message.endswith(bw.TRAILER)
    assert request.background_task == {"kind": "background_task", "tasks": [
        {"id": task.id, "kind": "shell", "label": "build", "status": "failed", "exit_code": 1}]}
    assert task.noticed and services.background_tasks.unnoticed(chat["id"]) == []
    assert runner.links.take_notices(chat["id"])[-1]["kind"] == "callback"     # its open tab redraws the chat


def test_no_wake_during_a_turn_the_step_note_tells_it(woken):
    services, runner = woken

    async def scenario():
        chat = services.conversations.create_conversation(title="Busy")
        runner.busy.add(chat["id"])
        finished(services, chat["id"])
        await settle(runner)
        during = list(runner.requests)
        services.background_tasks.take_unnoticed(chat["id"])     # the step note took it (shared noticed flag)
        runner.busy.discard(chat["id"])
        runner.wake.turn_finished(chat["id"])
        await settle(runner)
        return during

    during = asyncio.run(scenario())
    assert during == [] and runner.requests == []


def test_what_no_step_note_took_wakes_the_chat_when_its_turn_ends(woken):
    services, runner = woken

    async def scenario():
        chat = services.conversations.create_conversation(title="Busy")
        runner.busy.add(chat["id"])
        finished(services, chat["id"])
        await settle(runner)
        runner.busy.discard(chat["id"])
        runner.wake.turn_finished(chat["id"])
        await settle(runner)

    asyncio.run(scenario())
    assert len(runner.requests) == 1


def test_tasks_finishing_together_share_one_wake(woken):
    services, runner = woken

    async def scenario():
        chat = services.conversations.create_conversation(title="Many")
        finished(services, chat["id"], "lint", 0)
        finished(services, chat["id"], "tests", 2)
        await settle(runner)

    asyncio.run(scenario())
    assert len(runner.requests) == 1
    lines = runner.requests[0].message.splitlines()
    assert lines[0].startswith("[Background task finished] 'lint' (make lint): exit 0")
    assert lines[1].startswith("[Background task finished] 'tests' (make tests): exit 2")
    assert [t["label"] for t in runner.requests[0].background_task["tasks"]] == ["lint", "tests"]


def test_the_hourly_cap_and_the_chain_cap(woken):
    services, runner = woken
    services.settings.agent.background_wake_per_hour = 2

    async def scenario():
        chat = services.conversations.create_conversation(title="Capped")
        for index in range(3):
            finished(services, chat["id"], f"job{index}")
            await settle(runner)
        left = [task.label for task in services.background_tasks.unnoticed(chat["id"])]
        other = services.conversations.create_conversation(title="Chain")
        services.background_tasks.set_turn_hops(other["id"], bw.MAX_HOPS)    # a task of the last woken turn allowed
        finished(services, other["id"], "deep")
        services.background_tasks.set_turn_hops(other["id"], None)
        await settle(runner)
        return left, other

    left, other = asyncio.run(scenario())
    assert [r.conversation_id for r in runner.requests].count(other["id"]) == 0
    assert len(runner.requests) == 2 and left == ["job2"]                     # the next turn's step note tells it


def test_off_wakes_nothing_and_leaves_the_task_for_the_step_note(woken):
    services, runner = woken
    services.settings.agent.background_wake = False

    async def scenario():
        chat = services.conversations.create_conversation(title="Off")
        finished(services, chat["id"])
        await settle(runner)
        runner.wake.turn_finished(chat["id"])
        await settle(runner)
        return chat

    chat = asyncio.run(scenario())
    assert runner.requests == [] and len(services.background_tasks.unnoticed(chat["id"])) == 1


def test_never_a_temporary_or_deleted_chat_a_stopped_task_or_a_network_user(woken):
    services, runner = woken

    async def scenario():
        temporary = services.conversations.create_conversation(title="Temp", temporary=True)
        finished(services, temporary["id"])
        gone = services.conversations.create_conversation(title="Gone")
        finished(services, gone["id"])
        services.conversations.delete_conversation(gone["id"])
        kept = services.conversations.create_conversation(title="Stopped")
        task = services.background_tasks.register(kept["id"], br.KIND_SHELL, "server")
        task.mark_stopped()
        services.background_tasks.finish(task, -15)
        network = services.conversations.create_conversation(title="Network")
        finished(services, network["id"], restricted=True)
        await settle(runner)
        before = list(runner.requests)
        services.settings.agent.background_wake_network_users = True
        runner.wake.turn_finished(network["id"])                # a later chance: the policy now allows it
        await settle(runner)
        return before, network, gone

    before, network, gone = asyncio.run(scenario())
    assert before == []
    assert [r.conversation_id for r in runner.requests] == [network["id"]]
    assert services.background_tasks.tasks(gone["id"]) == []            # forgotten with the chat
