"""
Notices that respect attention on Telegram (integrations.telegram.attentive_notices, telegram_notices.py): an agent
task starts without a sound, posts no progress, still asks its approvals at once, and ends with ONE message (the time,
the report, the topic's link with topics on, a Continue button that starts the next task once); quiet hours hold the
end messages for one digest when they are over; the switch off identical to today. A fake Bot API and a fake clock:
nothing reaches Telegram.
"""

from __future__ import annotations

import time

from engine.integrations.channels.agent_tasks import TaskJob
from engine.integrations.channels.telegram_notices import in_window, quiet_window
from tests.support.telegram_fake import BOT, BotApi, buttons, paired_bridge, run, tap
from tests.unit.integrations.test_sharing_bridge_batch import OWNER_CHAT, OWNER_TG, FakeRunner, _update

EVENTS = [{"type": "tool_call", "name": "read_file", "arguments": {"path": "beds.md"}},
          {"type": "status", "text": "Reading the plan"},
          {"type": "tool_call", "name": "write_file", "arguments": {"path": "beds.md"}},
          {"type": "message_start"}, {"type": "token", "text": "Report: the plan of the raised beds is ready."}]
TASKS = {"enabled": True}


class Clock:
    def __init__(self, hour: int, minute: int = 0):
        self.at(hour, minute)

    def at(self, hour: int, minute: int = 0) -> None:
        self.now = time.mktime((2026, 12, 14, hour, minute, 0, 0, 0, -1))   # local time, as quiet_hours reads it

    def __call__(self) -> float:
        return self.now


def _plain(text: str) -> str:
    return text.replace("\\", "")


async def _task(bridge, text: str = "plan the raised beds", update_id: int = 3) -> None:
    inbound = bridge.inbound(_update(update_id, OWNER_TG, f"@carlegid {text}")["message"])
    await bridge.run_task(TaskJob(inbound, text))


# --------------------------------------------------------------------------- #
# Quiet hours
# --------------------------------------------------------------------------- #

def test_quiet_hours_are_read_leniently_and_cross_midnight():
    assert quiet_window("22:00-07:00") == (1320, 420) and quiet_window(" 7:00 - 9:30 ") == (420, 570)
    assert quiet_window("") is None and quiet_window("25:00-01:00") is None and quiet_window("08:00-08:00") is None
    assert quiet_window("evenings") is None and quiet_window(None) is None
    night = quiet_window("22:00-07:00")
    assert in_window(night, Clock(23, 30)()) and in_window(night, Clock(6, 59)()) and not in_window(night, Clock(7, 0)())
    assert not in_window(night, Clock(12)()) and not in_window(None, Clock(23)())
    assert in_window(quiet_window("13:00-14:00"), Clock(13, 30)()) and not in_window(quiet_window("13:00-14:00"), Clock(14)())


# --------------------------------------------------------------------------- #
# One message at the end
# --------------------------------------------------------------------------- #

def test_a_task_starts_silently_posts_no_progress_and_ends_with_one_message(services):
    fake = BotApi()

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(EVENTS), attentive_notices=True, tasks=TASKS)
        await _task(bridge)
        return bridge

    bridge = run(scenario())
    sent = fake.of("sendMessage")
    assert len(sent) == 2                                                   # the start and the end, nothing between
    start, end = sent
    assert start["text"].startswith("🛠 Task started") and start["disable_notification"] is True
    assert "disable_notification" not in end
    assert _plain(end["text"]).startswith("✅ Done in 0 s\n\nReport: the plan of the raised beds is ready.")
    assert "editMessageText" not in fake.methods()                         # no status message edited either
    assert [b["text"] for b in buttons(fake)] == ["▶ Continue"]
    assert fake.of("editMessageReplyMarkup")[-1]["message_id"] == len(fake.sent)   # under the end message
    assert "callback_query" in bridge.update_kinds()


def test_continue_starts_the_next_task_once(services):
    fake = BotApi()
    started: list[str] = []

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(EVENTS), attentive_notices=True, tasks=TASKS)

        async def submit(inbound, text):
            started.append((inbound.sender_id, inbound.address, text))
        bridge.submit_task = submit
        await _task(bridge)
        data, message_id = buttons(fake)[0]["callback_data"], fake.of("editMessageReplyMarkup")[-1]["message_id"]
        await bridge.process_update(tap(data, message_id, OWNER_TG, OWNER_CHAT, update_id=60))
        await bridge.process_update(tap(data, message_id, OWNER_TG, OWNER_CHAT, update_id=61))

    run(scenario())
    assert started == [(OWNER_TG, OWNER_CHAT, "Continue")]
    assert fake.of("answerCallbackQuery")[-1]["text"] == "That suggestion is no longer available."


def test_without_tasks_on_there_is_no_continue_button(services):
    fake = BotApi()

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(EVENTS), attentive_notices=True)
        await _task(bridge)

    run(scenario())
    assert len(fake.of("sendMessage")) == 2 and "editMessageReplyMarkup" not in fake.methods()


def test_with_topics_the_end_message_links_its_topic_and_the_pointer_is_silent(services):
    fake = BotApi(topics_enabled=True, sidebar=True)

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(EVENTS), attentive_notices=True, topics=True,
                                     tasks=TASKS)
        await _task(bridge)
        return bridge

    bridge = run(scenario())
    state = bridge.load_state()
    thread = state.topics[state.task_conversation_id]["thread"]
    pointer, start, end = fake.of("sendMessage")
    assert pointer["text"].startswith("The task runs in its own topic") and pointer["disable_notification"] is True
    assert start["message_thread_id"] == thread and start["disable_notification"] is True
    assert end["message_thread_id"] == thread and "disable_notification" not in end
    assert _plain(end["text"]).endswith(f"Its topic: https://t.me/{BOT}/{thread}")


def test_an_approval_in_the_middle_of_a_task_still_arrives_with_sound(services):
    fake = BotApi()
    events = EVENTS[:1] + [{"type": "permission_request", "request_id": "r1", "tool": "run_shell",
                            "summary": "Run: make beds"}] + EVENTS[1:]

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(events), attentive_notices=True, tasks=TASKS)
        await _task(bridge)

    run(scenario())
    asked = [body for body in fake.of("sendMessage") if "make beds" in body["text"]]
    assert asked and "disable_notification" not in asked[0]


# --------------------------------------------------------------------------- #
# Quiet hours: held, then one digest
# --------------------------------------------------------------------------- #

def test_during_quiet_hours_the_end_waits_for_one_digest(services):
    fake, clock = BotApi(), Clock(23, 30)

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(EVENTS), attentive_notices=True, tasks=TASKS,
                                     quiet_hours="22:00-07:00")
        bridge._clock = clock
        await _task(bridge, "plan the raised beds", 3)
        await _task(bridge, "list the seeds to buy", 4)
        held = len(bridge.load_state().held_notices)
        quiet = [body["text"] for body in fake.of("sendMessage")]
        await bridge.fetch(bridge.load_state())                          # still quiet: nothing
        clock.at(7, 5)
        await bridge.fetch(bridge.load_state())                          # over: the digest
        await bridge.fetch(bridge.load_state())                          # once
        return bridge, held, quiet

    bridge, held, quiet = run(scenario())
    assert held == 2 and len(quiet) == 2 and all(text.startswith("🛠 Task started") for text in quiet)
    digests = [_plain(body["text"]) for body in fake.of("sendMessage") if "quiet hours" in _plain(body["text"])]
    assert len(digests) == 1 and digests[0].startswith("🌙 While the quiet hours were on, 2 notices waited:")
    assert digests[0].count("✅ Done in") == 2 and bridge.load_state().held_notices == []
    assert fake.of("sendMessage")[-1]["chat_id"] == OWNER_CHAT


# --------------------------------------------------------------------------- #
# The switch off: as today
# --------------------------------------------------------------------------- #

def test_switched_off_a_task_reports_as_today(services):
    fake = BotApi()

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(EVENTS), tasks=TASKS, quiet_hours="00:00-23:59")
        await _task(bridge)
        await bridge.fetch(bridge.load_state())
        return bridge

    bridge = run(scenario())
    sent = fake.of("sendMessage")
    assert "disable_notification" not in sent[0] and sent[0]["text"].startswith("🛠 Task started")
    assert any(body["text"].startswith("⏳") for body in sent)              # the live status message
    assert _plain(sent[-1]["text"]) == "Report: the plan of the raised beds is ready."
    assert "editMessageReplyMarkup" not in fake.methods() and bridge.load_state().held_notices == []
    assert bridge.update_kinds() == ["message"] and bridge._parts == {}
