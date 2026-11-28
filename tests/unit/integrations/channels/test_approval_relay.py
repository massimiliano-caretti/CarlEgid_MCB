"""
The permission requests of remote agent tasks relayed to the owner (engine/integrations/channels/approval_relay.py):
Approve / Deny reply keywords with the request's code, only from the paired owner in its direct chat; no answer in
time = denied; package installs refused at once; destructive actions only on the PC; the owner's other channel asked
when the task came from elsewhere; the inbox notified; an answer given on the PC ends the wait. Never auto-approved.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.integrations.channels.approval_relay import ApprovalRelay, parse_answer
from engine.integrations.channels.manager import ChannelManager
from tests.support.channel_tasks import ScriptedRunner, TaskChannel, idle, message, pair, tasks_on, until

ASK = {"type": "permission_request", "request_id": "r1", "tool": "run_shell", "summary": "Run: make deploy",
       "arguments": {"command": "make deploy"}}


def test_reply_keywords():
    assert parse_answer("approve AB3D") == ("allow", "AB3D") and parse_answer("Yes") == ("allow", "")
    assert parse_answer("deny: xy7z") == ("deny", "XY7Z") and parse_answer("no") == ("deny", "")
    assert parse_answer("approve the deploy now") is None and parse_answer("maybe") is None and parse_answer("") is None


def _setup(services, events=(ASK,), **tasks):
    runner = ScriptedRunner(services, events=list(events), wait=True)
    channel = TaskChannel(services, runner)
    pair(channel)
    tasks_on(channel, **tasks)
    return runner, channel


def test_deny_wrong_codes_and_strangers(services):
    runner, channel = _setup(services)

    async def scenario():
        await channel.accept(message("max", "@carlegid deploy"))
        relay = channel.approval_relay()
        await until(relay.waiting)
        code = relay.waiting()[0].code
        await channel.accept(message("max", "approve ZZZZ"))
        assert "No request waits with the code ZZZZ." in channel.texts()[-1]
        await channel.accept(message("eve", f"approve {code}"))                 # not the owner
        await channel.accept(message("max", f"approve {code}", address="group", direct=False))   # not the direct chat
        assert runner.decisions == [] and relay.waiting()
        await channel.accept(message("max", f"deny {code}"))
        await idle(channel)

    asyncio.run(scenario())
    assert runner.decisions == [("r1", "deny")]
    assert any(text.startswith("✖ Denied: Run: make deploy") for text in channel.texts())


def test_no_answer_in_time_is_a_denial(services):
    runner, channel = _setup(services, approval_timeout_s=0.05)

    async def scenario():
        await channel.accept(message("max", "@carlegid deploy"))
        await idle(channel)

    asyncio.run(scenario())
    assert runner.decisions == [("r1", "deny")]
    assert any("No answer in time: denied" in text for text in channel.texts())


def test_installs_are_refused_and_destructive_actions_stay_on_the_pc(services):
    install = dict(ASK, request_id="r2", package_install={"pip": ["requests"]})
    runner, channel = _setup(services, events=[install])
    asyncio.run(_run(channel, "@carlegid install requests"))
    assert runner.decisions == [("r2", "deny")] and any("never approved from a remote task" in t for t in channel.texts())

    destructive = dict(ASK, request_id="r3", tool="delete_file", destructive={"paths": ["a.txt"]})
    runner, channel = _setup(services, events=[destructive])

    async def scenario():
        await channel.accept(message("max", "@carlegid clean up"))
        relay = channel.approval_relay()
        await until(relay.waiting)
        assert "confirmed only in CarlEgid" in [t for t in channel.texts() if "DESTRUCTIVE" in t][0]
        await channel.accept(message("max", "approve"))
        assert "can be confirmed only in CarlEgid" in channel.texts()[-1] and runner.decisions == []
        await channel.accept(message("max", "deny"))
        await idle(channel)

    asyncio.run(scenario())
    assert runner.decisions == [("r3", "deny")]


async def _run(channel, text):
    await channel.accept(message("max", text))
    await idle(channel)


def test_the_owner_channel_is_asked_and_the_inbox_notified(services):
    runner = ScriptedRunner(services, events=[ASK], wait=True)
    work = TaskChannel(services, runner, name="workspace")
    work.relays_approvals = False                                            # like Linear: no place to approve
    pair(work, owner="U1")
    tasks_on(work)
    phone = TaskChannel(services, None, name="telegram")
    pair(phone, owner="max")
    notes = []
    services.scheduler = SimpleNamespace(tasks=SimpleNamespace(notify=lambda *args, **kwargs: notes.append(args)))
    manager = ChannelManager(services, None, adapters=[work, phone])

    async def scenario():
        await work.accept(message("U1", "@carlegid triage the bug", address="ISSUE-1"))
        await until(manager.relay.waiting)
        code = manager.relay.waiting()[0].code
        assert any(f"approve {code}" in text for text in phone.texts())
        assert any("Waiting for the owner's approval" in text for _, text in work.mailbox.sent)
        await work.accept(message("U1", f"approve {code}", address="ISSUE-1"))   # not the approval channel
        assert manager.relay.waiting()
        await phone.accept(message("max", f"approve {code}"))
        await idle(work)

    asyncio.run(scenario())
    assert runner.decisions == [("r1", "allow_once")]
    assert notes and "Approval needed" in notes[0][1]
    assert any(text.startswith("✔ Approved") for _, text in work.mailbox.sent)


def test_a_decision_on_the_pc_ends_the_wait_and_several_need_their_codes(services):
    relay = ApprovalRelay(services, lambda: [])
    origin = TaskChannel(services, None)
    pair(origin)
    resolved = []
    services.permissions.resolve = lambda request_id, decision: resolved.append((request_id, decision)) or True
    settings = SimpleNamespace(approval_channel="", approval_timeout_s=60)

    async def scenario():
        relay._adapters = lambda: [origin]
        await relay.ask(origin, "max", "c1", ASK, "Max", settings)
        await relay.ask(origin, "max", "c1", dict(ASK, request_id="r2"), "Max", settings)
        assert len(relay.waiting()) == 2
        assert await relay.answer(origin, message("max", "yes"), origin.load_state())
        assert "Several requests wait" in origin.texts()[-1] and resolved == []
        relay.resolved("r1")                                                   # answered in the PC dialog
        timers = [p.timer for p in relay.waiting()]
        assert [p.request_id for p in relay.waiting()] == ["r2"]
        relay.end_conversation("c1")                                           # the turn ended
        await asyncio.sleep(0)
        assert relay.waiting() == [] and all(t.cancelled() or t.done() for t in timers)
        assert not await relay.answer(origin, message("max", "no"), origin.load_state())   # a plain "no" of the chat

    asyncio.run(scenario())
    assert resolved == []                                                      # never approved by itself
