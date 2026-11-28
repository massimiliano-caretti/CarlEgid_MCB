"""
The "chat" event trigger (engine/assistant/scheduler/trigger_kinds.py): a message in another chat, or in the chat a
remote channel continues, that contains a phrase starts the task's automation turn.

  - validation: one chat or one channel, a phrase, a near-live check interval;
  - detection: a baseline first, then each matching message once (the seq cursor), only the chosen roles, never the
    task's own chat, never another person's chat, a remote channel only for the owner; the message is fenced as data;
  - through the real ChatRunner: the triggered turn runs in the chosen chat with the event in its request, it lands
    in the inbox, and a second (normal) turn of that chat works afterwards.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.assistant.scheduler.event_triggers import EventConfigError, detect_event, validate_event
from engine.assistant.scheduler.scheduler_service import SchedulerService
from engine.assistant.scheduler.task_store import TaskStore
from tests.unit.agents.chat.test_workflow_examples import MODEL
from tests.unit.assistant.scheduler.test_callbacks import _runner
from tests.unit.domains.framework.test_framework_on_demand import _requests, _turn


def run(coro):
    return asyncio.run(coro)


def _task(services, schedule, conversation_id=None, user_id=None):
    services.scheduler = services.scheduler or SchedulerService(services, TaskStore(services.database))
    return services.scheduler.tasks.create(user_id, "Deploy watch", "agent_task", "Announce the deploy.", "event",
                                           {"event": "chat", **schedule}, conversation_id=conversation_id)


def test_the_chat_trigger_is_validated():
    clean = validate_event({"event": "chat", "conversation_id": "c1", "contains": " deploy done "})
    assert clean == {"event": "chat", "check_minutes": 1, "contains": "deploy done", "from": "user", "conversation_id": "c1"}
    assert validate_event({"event": "chat", "channel": "Telegram", "contains": "x", "from": "any"})["channel"] == "telegram"
    for wrong in ({"contains": "x"}, {"conversation_id": "c", "channel": "telegram", "contains": "x"},
                  {"conversation_id": "c"}, {"channel": "no such!", "contains": "x"}):
        with pytest.raises(EventConfigError):
            validate_event({"event": "chat", **wrong})


def test_each_matching_message_fires_once_and_never_from_the_own_chat(services):
    conversations = services.conversations
    watched = conversations.create_conversation(title="Ops")
    conversations.add_message(watched["id"], "user", "deploy done yesterday")          # before the baseline
    task = _task(services, {"conversation_id": watched["id"], "contains": "Deploy done"})
    happened, state = run(detect_event(services, task, restricted=False))
    assert happened is None and state["conversation_id"] == watched["id"]
    conversations.add_message(watched["id"], "assistant", "deploy done, says the bot")  # not a user message
    conversations.add_message(watched["id"], "user", "ok: DEPLOY DONE on staging")
    happened, state = run(detect_event(services, {**task, "state": state}, restricted=False))
    assert "1 new message(s)" in happened and "DEPLOY DONE on staging" in happened and "UNTRUSTED DATA" in happened
    assert "says the bot" not in happened
    assert run(detect_event(services, {**task, "state": state}, restricted=False))[0] is None   # once

    own = _task(services, {"conversation_id": watched["id"], "contains": "x"}, conversation_id=watched["id"])
    assert "own chat" in run(detect_event(services, own, restricted=False))[1]["error"]
    other = _task(services, {"conversation_id": watched["id"], "contains": "x"}, user_id="someone-else")   # not theirs
    assert run(detect_event(services, other, restricted=True))[1]["error"] == "the chat no longer exists"


def test_a_remote_channel_is_watched_for_the_owner_only(services):
    conversations = services.conversations
    chat = conversations.create_conversation(title="Telegram")
    adapter = SimpleNamespace(load_state=lambda: SimpleNamespace(conversation_id=chat["id"]))
    services.channels = SimpleNamespace(get=lambda name: adapter if name == "telegram" else None)
    task = _task(services, {"channel": "telegram", "contains": "deploy done", "from": "any"})
    state = run(detect_event(services, task, restricted=False))[1]
    conversations.add_message(chat["id"], "user", "deploy done")
    assert "the telegram channel" in run(detect_event(services, {**task, "state": state}, restricted=False))[0]
    assert "only to the owner" in run(detect_event(services, task, restricted=True))[1]["error"]
    missing = _task(services, {"channel": "signal", "contains": "x"})
    assert "unknown channel" in run(detect_event(services, missing, restricted=False))[1]["error"]


def test_a_triggered_turn_runs_through_the_chat_runner_and_the_chat_goes_on(services, tmp_path, monkeypatch):
    runner, fake, seen = _runner(services, tmp_path, monkeypatch)
    services.scheduler = scheduler = SchedulerService(services, TaskStore(services.database))
    scheduler.attach_runner(runner)
    services.settings.ollama.default_model = MODEL                  # an unattended turn runs on the default model
    ops = services.conversations.create_conversation(model=MODEL, title="Ops")
    target = services.conversations.create_conversation(model=MODEL, title="Announcements")
    task = _task(services, {"conversation_id": ops["id"], "contains": "deploy done"}, conversation_id=target["id"])
    run(scheduler._run_user_task(scheduler.tasks.get(task["id"])))                    # baseline
    services.conversations.add_message(ops["id"], "user", "deploy done for v2.3")

    start = len(seen)
    fake.scripts = [{"message": {"content": "Deploy v2.3 announced."}, "done": True}]
    run(scheduler._run_user_task(scheduler.tasks.get(task["id"])))
    requests = _requests(seen, start)
    assert requests, "the triggered turn reached the model"
    sent = json.dumps(requests[0]["messages"], ensure_ascii=False)
    assert "[Event detected]" in sent and "deploy done for v2.3" in sent and "UNTRUSTED DATA" in sent
    messages = services.conversations.list_messages(target["id"])
    assert messages[-1]["role"] == "assistant" and messages[-1]["content"] == "Deploy v2.3 announced."
    [item] = scheduler.inbox.list(None)
    assert (item["source"], item["status"], item["conversation_id"]) == ("triggered", "completed", target["id"])

    _turn(runner, fake, target, "and what about v2.4?", scripts=[{"message": {"content": "Not yet."}, "done": True}])
    messages = services.conversations.list_messages(target["id"])
    assert [m["content"] for m in messages if m["role"] == "assistant"][-2:] == ["Deploy v2.3 announced.", "Not yet."]
    run(scheduler._run_user_task(scheduler.tasks.get(task["id"])))                    # nothing new: no turn
    assert len(scheduler.inbox.list(None)) == 1
