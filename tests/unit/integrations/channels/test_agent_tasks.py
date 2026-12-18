"""
Agent tasks started from a remote channel (engine/integrations/channels/agent_tasks.py), with an in-memory channel:

  - settings read leniently (plan by default, never full), the @mention parsed at a word boundary;
  - only allow-listed senders (the paired owner, tasks.allowed_senders) start a task; strangers and other bots get
    no answer, a channel paired with a non-owner account refuses tasks, tasks off = the chat as before;
  - the turn's request: the task chat in the configured folder, computer access with the granted mode only, the
    request rules, unattended, the channel's name;
  - progress (edited status / periodic messages), the report shortened, the answer's files sent as attachments;
  - a multi-turn task conversation through the real ChatRunner: a permission relayed to the owner, approved with
    "approve CODE", the tool runs, and a second task in the same chat works.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.integrations.channels.agent_tasks import mentioned_task, task_settings
from tests.support.channel_tasks import ScriptedRunner, TaskChannel, idle, message, pair, tasks_on, until


# --------------------------------------------------------------------------- #
# Settings and mentions
# --------------------------------------------------------------------------- #

def test_settings_default_to_plan_and_never_grant_full():
    assert task_settings(None).permission_mode == "plan" and not task_settings(None).enabled
    full = task_settings({"enabled": True, "permission_mode": "full"})
    assert full.permission_mode == "plan" and full.problems
    raised = task_settings({"permission_mode": "acceptEdits", "allowed_senders": "U1, U2",
                            "permission_rules": {"deny": ["Bash(rm:*)"], "allow": []}, "approval_timeout_s": "x"})
    assert raised.permission_mode == "accept_edits" and raised.allowed_senders == ("U1", "U2")
    assert raised.permission_rules == {"allow": [], "deny": ["Bash(rm:*)"], "ask": []}
    assert raised.approval_timeout_s == 600.0
    assert task_settings({"dedicated": ["*"]}, {"enabled": True}).enabled                 # adapter defaults
    assert task_settings({"permission_rules": {"allow": []}}).permission_rules is None


@pytest.mark.parametrize("text, task", [
    ("@carlegid fix the failing test", "fix the failing test"),
    ("Hey @CarlEgid, run the linter please", "Hey run the linter please"),
    ("@carlegid: summarise the open PRs", "summarise the open PRs"),
    ("write to ops@carlegid.example", None),
    ("@carlegidbot do it", None),
    ("no mention here", None),
])
def test_mentions_are_words(text, task):
    assert mentioned_task(text, "@carlegid") == task


# --------------------------------------------------------------------------- #
# Who can start a task
# --------------------------------------------------------------------------- #

def _channel(services, runner, **tasks):
    channel = TaskChannel(services, runner)
    pair(channel)
    tasks_on(channel, **tasks)
    return channel


def test_only_allow_listed_senders_start_tasks(services):
    runner = ScriptedRunner(services)
    channel = _channel(services, runner, allowed_senders=["anna"])

    async def scenario():
        await channel.accept(message("stranger", "@carlegid delete everything", address="C1/1", direct=False))
        await channel.accept(message("stranger", "@carlegid delete everything"))
        bot = message("max", "@carlegid loop")
        bot.from_bot = True
        await channel.accept(bot)
        await idle(channel)
        assert runner.requests == [] and channel.texts() == []           # no answer at all
        await channel.accept(message("anna", "@carlegid look at the CI", address="C1/2", direct=False))
        await idle(channel)

    asyncio.run(scenario())
    assert len(runner.requests) == 1 and runner.requests[0].message.endswith("look at the CI")
    assert all(address == "C1/2" for address, _ in channel.mailbox.sent)          # back in the thread
    assert "Task started" in channel.texts()[0] and channel.texts()[-1].endswith("Done: the tests pass.")


def test_a_shared_thread_gets_the_ai_notice_once_and_the_owners_direct_chat_never(services):
    """LC-2 (EU AI Act art. 50(1)): the report of a task others can read starts with the AI notice, once per thread;
    the owner's own direct chat stays as before; the switch server.network_ai_disclosure turns it off."""
    runner = ScriptedRunner(services)
    channel = _channel(services, runner, allowed_senders=["anna"])
    notice = "You are talking to CarlEgid, an AI system"

    async def scenario():
        for sender, address, direct in (("anna", "C1/2", False), ("anna", "C1/2", False), ("max", "max", True),
                                        ("max", "C1/3", False)):
            await channel.accept(message(sender, "@carlegid look at the CI", address=address, direct=direct))
            await idle(channel)

    asyncio.run(scenario())
    reports = [(address, text) for address, text in channel.mailbox.sent if "Done: the tests pass." in text]
    told = [address for address, text in reports if text.startswith(notice)]
    assert len(reports) == 4 and told == ["C1/2", "C1/3"]       # once in C1/2, never in the owner's direct chat

    services.settings.server.network_ai_disclosure = False
    quiet = _channel(services, ScriptedRunner(services), allowed_senders=["anna"])

    async def off():
        await quiet.accept(message("anna", "@carlegid look at the CI", address="C9/1", direct=False))
        await idle(quiet)

    asyncio.run(off())
    assert not any(text.startswith(notice) for _, text in quiet.mailbox.sent)


def test_the_task_request_gets_only_what_the_owner_granted(services, tmp_path):
    runner = ScriptedRunner(services)
    channel = _channel(services, runner, folder=str(tmp_path), permission_mode="ask",
                       permission_rules={"deny": ["Bash(git push:*)"]})

    asyncio.run(_one_task(channel, "@carlegid add a test"))
    request = runner.requests[0]
    assert request.computer_access and not request.full_access and not request.restricted
    assert request.permission_mode == "ask" and request.permission_rules["deny"] == ["Bash(git push:*)"]
    assert request.autonomous and request.remote and request.channel == "loopback" and request.fixed_tools is None
    conversation = services.conversations.get_conversation(request.conversation_id)
    assert conversation["code_folder"] == str(tmp_path) and "Tasks from" in conversation["title"]
    assert channel.load_state().task_conversation_id == request.conversation_id
    assert channel.load_state().conversation_id is None                 # the reminders chat is a different one


async def _one_task(channel, text, sender="max"):
    await channel.accept(message(sender, text))
    await idle(channel)


def test_a_channel_paired_with_a_non_owner_account_refuses_tasks(services):
    runner = ScriptedRunner(services)
    user = services.users.register("mario", "password123-test-passphrase")
    channel = TaskChannel(services, runner)
    pair(channel, user_id=user["id"])
    tasks_on(channel)
    asyncio.run(_one_task(channel, "@carlegid read my files"))
    assert runner.requests == [] and "only on a channel paired with the owner" in channel.texts()[-1]


def test_tasks_off_and_commands_keep_the_chat_as_before(services):
    from tests.unit.integrations.channels.test_channels import FakeRunner

    runner = FakeRunner()
    channel = TaskChannel(services, runner)
    pair(channel)
    channel.config = {**channel.config, "max_messages_per_minute": 100}
    asyncio.run(channel.accept(message("max", "@carlegid what time is it")))        # tasks off: a restricted chat turn
    assert runner.requests[0].restricted and not runner.requests[0].computer_access
    tasks_on(channel, dedicated=["max"])
    asyncio.run(channel.accept(message("max", "/help")))                             # a command, not a task
    assert len(runner.requests) == 1 and "/new" in channel.texts()[-1]


def test_every_message_of_a_dedicated_address_is_a_task(services):
    runner = ScriptedRunner(services)
    channel = _channel(services, runner, dedicated=["ops"])
    asyncio.run(_one_task(channel, "rebuild the docs", sender="max"))              # the owner's DM: the chat as before
    assert len(runner.requests) == 1 and runner.requests[0].restricted

    async def dedicated():
        await channel.accept(message("max", "rebuild the docs", address="ops", direct=False))
        await idle(channel)

    asyncio.run(dedicated())
    assert len(runner.requests) == 2 and runner.requests[1].message.endswith("rebuild the docs")
    assert not runner.requests[1].restricted


# --------------------------------------------------------------------------- #
# Progress, report, files
# --------------------------------------------------------------------------- #

STEPS = [{"type": "tool_call", "name": "read_file", "arguments": {"path": "src/app.py"}},
         {"type": "status", "text": "Running the tests"},
         {"type": "tool_call", "name": "run_tests", "arguments": {}}]


def test_progress_is_one_edited_status_where_the_channel_can_edit(services):
    runner = ScriptedRunner(services, events=STEPS)
    channel = TaskChannel(services, runner, edit=True)
    pair(channel)
    tasks_on(channel)
    asyncio.run(_one_task(channel, "@carlegid check the app"))
    texts = channel.texts()
    assert any("🔧 read_file: src/app.py" in text for text in texts)              # the status message
    assert channel.edits and channel.edits[-1][1].startswith("✅ Done")
    assert texts[-1] == "Done: the tests pass."


def test_progress_messages_without_edits_and_a_long_report_shortened(services):
    runner = ScriptedRunner(services, events=STEPS, answer="\n\n".join(f"Paragraph {n}: " + "x" * 150 for n in range(30)),
                            step_delay=0.005)
    channel = _channel(services, runner, progress_every_s=0.001, report_max_chars=600)
    asyncio.run(_one_task(channel, "@carlegid audit"))
    texts = channel.texts()
    assert any(text.startswith("⏳ Still working") and "🔧 read_file" in text for text in texts)
    report = texts[-1]
    assert len(report) <= 600 and report.startswith("Paragraph 0") and "shortened" in report


def test_the_answer_files_are_sent_as_attachments(services, tmp_path):
    chart = tmp_path / "coverage.png"
    chart.write_bytes(b"\x89PNG" + b"0" * 50)
    attachments = [{"id": "f1", "kind": "image", "name": "coverage.png", "path": str(chart), "mime": "image/png"},
                   {"id": "s1", "kind": "sources", "items": [{"n": 1, "title": "CI", "url": "https://ci.example/1"}]}]
    runner = ScriptedRunner(services, attachments=attachments)
    channel = TaskChannel(services, runner, files=True)
    pair(channel)
    tasks_on(channel)
    asyncio.run(_one_task(channel, "@carlegid plot the coverage"))
    assert channel.files == [("max", "coverage.png")]
    assert any("https://ci.example/1" in text for text in channel.texts())


def test_tasks_of_one_channel_run_one_at_a_time(services):
    runner = ScriptedRunner(services, events=[{"type": "permission_request", "request_id": "r1", "tool": "deploy",
                                               "summary": "Deploy", "arguments": {}}], wait=True)
    channel = _channel(services, runner)

    async def scenario():
        await channel.accept(message("max", "@carlegid first"))
        await until(lambda: channel.approval_relay().waiting())
        await channel.accept(message("max", "@carlegid second"))
        assert any("Task queued: 1 ahead" in text for text in channel.texts())
        await channel.accept(message("max", "approve"))                     # the only waiting request
        await until(lambda: len(runner.requests) == 2 and channel.approval_relay().waiting())
        await channel.accept(message("max", "deny"))                        # the second task's request
        await idle(channel)

    asyncio.run(scenario())
    assert [r.message.rsplit("]", 1)[-1].strip() for r in runner.requests] == ["first", "second"]
    assert runner.decisions == [("r1", "allow_once"), ("r1", "deny")]


# --------------------------------------------------------------------------- #
# Multi-turn through the real ChatRunner
# --------------------------------------------------------------------------- #

def test_a_channel_task_chat_through_the_real_chat_runner(services):
    from engine.agents.chat.runner import ChatRunner
    from tests.support.reliability_chat import MODEL, DeployTool, call_chunk, final_chunk, offline

    deploy = DeployTool()
    offline(services, [[call_chunk("deploy", {"target": "staging"})], [final_chunk("Deployed to staging.")],
                       [final_chunk("Staging is healthy.")]], tools=[deploy])
    services.permissions.set_policy("deploy", "ask")
    runner = ChatRunner(services)
    channel = TaskChannel(services, runner)
    pair(channel)
    tasks_on(channel, permission_mode="ask", model=MODEL)
    channel.relay = None

    async def scenario():
        await channel.accept(message("max", "@carlegid deploy to staging"))
        relay = channel.approval_relay()
        await until(lambda: relay.waiting())
        code = relay.waiting()[0].code
        assert any(f"approve {code}" in text for text in channel.texts())
        await channel.accept(message("stranger", f"approve {code}"))          # not the owner: ignored
        assert relay.waiting()
        await channel.accept(message("max", f"approve {code}"))
        await idle(channel)
        await channel.accept(message("max", "@carlegid is staging healthy?"))
        await idle(channel)

    asyncio.run(scenario())
    texts = channel.texts()
    assert deploy.runs == 1 and "Deployed to staging." in texts and texts[-1] == "Staging is healthy."
    conversation_id = channel.load_state().task_conversation_id
    users = [m["content"] for m in services.conversations.list_messages(conversation_id) if m["role"] == "user"]
    assert len(users) == 2 and users[1].endswith("is staging healthy?")
