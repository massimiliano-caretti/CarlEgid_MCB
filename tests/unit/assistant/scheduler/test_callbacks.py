"""
A callback the person asked for (engine/assistant/scheduler/callbacks.py; owner's decision PD32), found live: the
model promised "ti richiamo tra dieci minuti" twice, called no tool, and nothing could have happened anyway.

  - schedule_task kind "callback": only in the owner's own chat, once, at most 24 h ahead, one pending per chat;
  - at its time, through the real ChatRunner over several turns: one model turn in the SAME chat, its request a
    stored message with a "callback" card (never the person's words), the request a prefix-extension of the chat's
    earlier requests, the answer saved, a notification and a notice for the open tab; the memory learns nothing;
  - the person wrote first: nothing is sent;
  - the promise check: "ti richiamo tra dieci minuti" without schedule_task gets ONE note; none after a real call or
    for a network user; the keywords offer schedule_task for "richiamami" / "mi chiami tra dieci minuti".
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

from engine.agents.loop import capability_check as cc
from engine.assistant.scheduler import callbacks
from engine.assistant.scheduler.scheduler_service import RunningJob, SchedulerService
from engine.assistant.scheduler.task_store import TaskStore
from engine.tools.personal.scheduling import ScheduleTaskTool
from tests.unit.agents.chat.test_agents_turns import setup
from tests.unit.agents.chat.test_workflow_examples import MODEL
from tests.unit.domains.framework.test_framework_on_demand import _requests, _turn

PROMISE = "Va bene! Ti richiamo tra dieci minuti, intanto studio un po'."
HELLO = "Eccomi, sono passati dieci minuti: sei libero adesso?"


def _answer(text):
    return {"message": {"content": text}, "done": True}


def _scheduler(services, runner=None):
    services.scheduler = SchedulerService(services, TaskStore(services.database))
    if runner is not None:
        services.scheduler.attach_runner(runner)
    return services.scheduler


def _context(services, conversation_id, **fields):
    return SimpleNamespace(**{"services": services, "conversation_id": conversation_id, "user_id": None,
                              "restricted": False, "delegation_depth": 0, **fields})


def _runner(services, tmp_path, monkeypatch):
    """The scripted small model of the chat tests, with schedule_task among the turn's tools."""
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("read_file", "schedule_task")]

    services.tool_selector.select = select
    return runner, fake, seen


def _asked_earlier(services, task):
    """The callback was asked a minute ago (the chat's timestamps have one-second precision)."""
    earlier = (datetime.fromisoformat(task["created_at"]) - timedelta(minutes=1)).isoformat()
    with services.database.transaction() as conn:
        conn.execute("UPDATE scheduled_tasks SET created_at = ? WHERE id = ?", (earlier, task["id"]))
    return services.scheduler.tasks.get(task["id"])


def _at(minutes):
    return (datetime.now() + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M")


def _schedule(services, conversation_id, minutes=10, **fields):
    arguments = {"title": "Richiamata", "kind": "callback", "prompt": "richiamami tra dieci minuti",
                 "schedule_type": "once", "schedule": {"at": _at(minutes)}, **fields}
    return asyncio.run(ScheduleTaskTool().run(arguments, _context(services, conversation_id)))


def test_a_callback_is_scheduled_only_in_the_owners_chat_once_and_soon(services):
    _scheduler(services)
    chat = services.conversations.create_conversation(model=MODEL)
    assert _schedule(services, chat["id"]).ok
    assert _schedule(services, chat["id"], minutes=20).ok                       # asked again: it replaces the first
    pending = [task for task in services.scheduler.tasks.list(None) if task["kind"] == "callback" and task["enabled"]]
    assert len(pending) == 1 and pending[0]["conversation_id"] == chat["id"]
    assert not _schedule(services, chat["id"], minutes=26 * 60).ok             # not a calendar
    assert not _schedule(services, chat["id"], schedule_type="daily", schedule={"time": "08:30"}).ok
    network = asyncio.run(ScheduleTaskTool().run(
        {"title": "x", "kind": "callback", "prompt": "x", "schedule_type": "once", "schedule": {"at": _at(10)}},
        _context(services, chat["id"], restricted=True)))
    assert not network.ok


def test_at_its_time_carlegid_writes_first_in_the_same_chat(services, tmp_path, monkeypatch):
    runner, fake, seen = _runner(services, tmp_path, monkeypatch)
    scheduler = _scheduler(services, runner)
    chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, chat, "torno al lavoro, tra dieci minuti mi chiami?",
          scripts=[{"message": {"content": "", "tool_calls": [{"function": {"name": "schedule_task", "arguments": {
              "title": "Richiamata", "kind": "callback", "prompt": "tra dieci minuti mi chiami",
              "schedule_type": "once", "schedule": {"at": _at(10)}}}}]}, "done": True},
                   _answer("Va bene, ti scrivo io alle " + _at(10)[-5:] + ".")])
    task = next(task for task in scheduler.tasks.list(None) if task["kind"] == "callback")
    assert task["conversation_id"] == chat["id"]
    before = len(services.conversations.list_messages(chat["id"]))
    start = len(seen)
    fake.scripts = [_answer(HELLO)]
    conversation_id, status = asyncio.run(callbacks.run(scheduler, task, RunningJob("j", "Richiamata", "callback", None)))
    assert (conversation_id, status) == (chat["id"], "sent")
    requests = _requests(seen, start)
    assert len(requests) == 1
    sent = json.dumps(requests[0]["messages"], ensure_ascii=False)
    assert "[Callback the person asked for" in sent and "tra dieci minuti mi chiami" in sent
    earlier = json.dumps(seen[start - 1]["messages"][:-1], ensure_ascii=False)[:-1]
    assert json.dumps(requests[0]["messages"], ensure_ascii=False).startswith(earlier)   # the cached prefix is reused
    messages = services.conversations.list_messages(chat["id"])[before:]
    assert [item["role"] for item in messages if item["role"] in ("user", "assistant")] == ["user", "assistant"]
    marker = messages[0]
    assert [card["kind"] for card in marker["attachments"]] == ["callback"]          # a marker, not the person's words
    assert messages[-1]["content"] == HELLO
    notes = services.database.query("SELECT title FROM notifications")
    assert any(" wrote to you" in row["title"] for row in notes)
    assert [notice["kind"] for notice in services.chat_links.take_notices(chat["id"])] == ["callback"]


def test_nothing_is_sent_when_the_person_wrote_first(services, tmp_path, monkeypatch):
    runner, fake, seen = _runner(services, tmp_path, monkeypatch)
    scheduler = _scheduler(services, runner)
    chat = services.conversations.create_conversation(model=MODEL)
    assert _schedule(services, chat["id"]).ok
    task = _asked_earlier(services, next(task for task in scheduler.tasks.list(None) if task["kind"] == "callback"))
    _turn(runner, fake, chat, "eccomi, sono tornato", scripts=[_answer("Bentornato!")])
    start = len(seen)
    assert asyncio.run(callbacks.run(scheduler, task, RunningJob("j", "x", "callback", None)))[1].startswith("not needed")
    assert len(seen) == start


def test_a_promise_without_a_schedule_gets_one_note(services, tmp_path, monkeypatch):
    runner, fake, seen = _runner(services, tmp_path, monkeypatch)
    _scheduler(services, runner)
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    # no time in the request (asked_callback cannot schedule it): the answer's promise gets the note
    _turn(runner, fake, chat, "richiamami più tardi", scripts=[_answer(PROMISE), _answer(PROMISE)])
    requests = _requests(seen, start)
    assert "schedule_task" in requests[0]["tools"]
    assert len(requests) == 2                                                    # one note, the second answer closes
    first, second = (json.dumps(item["messages"], ensure_ascii=False) for item in requests)
    assert "promises to write to the person again later" in second and "promises to write" not in first
    assert second.startswith(first[:-1])                                         # a prefix-extension
    start = len(seen)
    _turn(runner, fake, chat, "grazie", scripts=[_answer("Di nulla!")])
    assert len(_requests(seen, start)) == 1                                      # the next turn: no note


def test_the_keywords_offer_schedule_task():
    from engine.agents.tool_choice.tool_selector import keyword_tool_names

    for text in ("torno al lavoro, magari tra una decina di minuti mi chiami qui", "richiamami tra due minuti",
                 "call me back in an hour"):
        assert "schedule_task" in keyword_tool_names(text.lower()), text
    assert "schedule_task" not in keyword_tool_names("come ti chiami?")


def test_promises_are_found():
    assert cc.promises_contact("entro una decina di minuti (intorno alle 17:15) riprenderò questa chat con te")
    assert cc.promises_contact("Sento la tua richiesta e l'ho già registrata nel mio sistema di \"promesse future\"")
    assert cc.promises_contact("I'll get back to you in an hour")
    for text in ("Ti scrivo il codice qui sotto", "Ti avviso che il file è grande", "l'ho registrato nella memoria",
                 "Il calcolo richiede 10 minuti di CPU"):
        assert not cc.promises_contact(text), text
