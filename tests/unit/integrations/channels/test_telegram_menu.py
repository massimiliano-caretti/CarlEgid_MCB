"""
The command menu and the suggestion buttons on Telegram (integrations.telegram.command_menu, telegram_menu.py and
telegram_quick.py): setMyCommands for the paired chat only, in English and per language (language_code), nothing
called when nothing changed, taken away when the switch goes off, a failure logged once and retried later; the PC's
follow-up suggestions as one-time buttons under the answer, a tap being the owner's next message exactly once, only
the paired user in the paired private chat; the switch off identical to today. A fake Bot API and a fake clock:
nothing reaches Telegram, no model runs.
"""

from __future__ import annotations

import logging
import re

from engine.agents.chat import followups
from engine.integrations.channels.telegram_menu import RETRY_AFTER_S, command_lists, commands
from engine.integrations.channels.telegram_quick import QUICK_TTL_S
from tests.support.telegram_fake import BotApi, buttons, paired_bridge, run, tap
from tests.unit.integrations.test_sharing_bridge_batch import OWNER_CHAT, OWNER_TG, STRANGER_TG, FakeRunner, _update

SUGGESTED = ["Show me a planting calendar", "Which seeds need shade?", "Make a watering checklist"]


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def _suggest(monkeypatch, options=SUGGESTED):
    async def suggestions(services, conversation_id):
        return list(options)
    monkeypatch.setattr(followups, "suggest_followups", suggestions)


# --------------------------------------------------------------------------- #
# The menu
# --------------------------------------------------------------------------- #

def test_the_commands_follow_the_bot_command_rules_and_the_switches(services):
    fake = BotApi()

    async def scenario():
        return await paired_bridge(services, fake, FakeRunner(), command_menu=True)

    bridge = run(scenario())
    names = [name for name, _ in commands(bridge)]
    assert names == ["help", "new", "chats", "continue", "mirror"]
    bridge.config = {**bridge.config, "applice_widgets": True, "voice_replies": True}
    names = [name for name, _ in commands(bridge)]
    assert names[-2:] == ["applice", "voice"]
    lists = command_lists(commands(bridge))
    assert len(lists) <= 100 and "it" in lists and "de" in lists
    for listed in lists.values():
        assert [entry["command"] for entry in listed] == names
        for entry in listed:
            assert re.fullmatch(r"[a-z0-9_]{1,32}", entry["command"]) and 1 <= len(entry["description"]) <= 256
    assert lists["it"][1]["description"] == "Inizia una nuova chat" and lists[""][1]["description"] == "Start a new chat"


def test_the_menu_is_set_for_the_paired_chat_once_and_again_only_when_it_changes(services):
    fake = BotApi()

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(), command_menu=True)
        await bridge.fetch(bridge.load_state())
        first = fake.of("setMyCommands")
        await bridge.fetch(bridge.load_state())
        await bridge.fetch(bridge.load_state())
        again = fake.of("setMyCommands")
        bridge.config = {**bridge.config, "voice_replies": True}           # a new command: the menu changes
        await bridge.fetch(bridge.load_state())
        return bridge, first, again

    bridge, first, again = run(scenario())
    assert first == again and len(first) >= 2                               # nothing called when nothing changed
    assert all(body["scope"] == {"type": "chat", "chat_id": OWNER_CHAT} for body in fake.of("setMyCommands"))
    assert first[0].get("language_code") is None and {body.get("language_code") for body in first[1:]} >= {"it", "fr"}
    latest = fake.of("setMyCommands")[len(first):]
    assert len(latest) == len(first) and latest[0]["commands"][-1]["command"] == "voice"
    menu = bridge.load_state().menu
    assert menu["chat"] == OWNER_CHAT and "it" in menu["languages"] and menu["sig"]
    assert fake.of("getUpdates")[-1]["allowed_updates"] == ["message", "callback_query"]


def test_switched_off_the_menu_it_set_is_taken_away_and_then_nothing_is_called(services):
    fake = BotApi()

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(), command_menu=True)
        await bridge.fetch(bridge.load_state())
        languages = len(bridge.load_state().menu["languages"])
        bridge.config = {**bridge.config, "command_menu": False}
        await bridge.fetch(bridge.load_state())
        await bridge.fetch(bridge.load_state())
        return bridge, languages

    bridge, languages = run(scenario())
    deleted = fake.of("deleteMyCommands")
    assert len(deleted) == languages + 1 and bridge.load_state().menu == {}
    assert all(body["scope"] == {"type": "chat", "chat_id": OWNER_CHAT} for body in deleted)
    assert fake.of("getUpdates")[-1]["allowed_updates"] == ["message"]


def test_a_refused_menu_is_logged_once_and_tried_again_later(services, caplog):
    fake = BotApi()
    fake.refuse["setMyCommands"] = (400, "Bad Request: BOT_COMMAND_INVALID")
    clock = Clock()

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(), command_menu=True)
        bridge._clock = clock
        with caplog.at_level(logging.WARNING):
            await bridge.fetch(bridge.load_state())
            await bridge.fetch(bridge.load_state())
            calls = len(fake.of("setMyCommands"))
            clock.now += RETRY_AFTER_S + 1
            fake.refuse.clear()
            await bridge.fetch(bridge.load_state())
        return bridge, calls

    bridge, calls = run(scenario())
    assert calls == 1                                                       # no retry before RETRY_AFTER_S
    assert len([r for r in caplog.records if "command menu" in r.getMessage()]) == 1
    assert bridge.load_state().menu["sig"] and len(fake.of("getUpdates")) == 3


def test_the_switch_off_sets_no_menu_and_asks_for_no_taps(services):
    fake = BotApi()

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner())
        await bridge.fetch(bridge.load_state())
        await bridge.process_update(_update(2, OWNER_TG, "what should I sow in spring?"))
        return bridge

    bridge = run(scenario())
    assert "setMyCommands" not in fake.methods() and "deleteMyCommands" not in fake.methods()
    assert "editMessageReplyMarkup" not in fake.methods() and bridge.update_kinds() == ["message"]
    assert bridge._parts == {}


# --------------------------------------------------------------------------- #
# The suggestion buttons
# --------------------------------------------------------------------------- #

def _answered(services, fake, monkeypatch, runner=None, options=SUGGESTED, **switches):
    _suggest(monkeypatch, options)

    async def scenario():
        bridge = await paired_bridge(services, fake, runner or FakeRunner(), command_menu=True, **switches)
        await bridge.process_update(_update(2, OWNER_TG, "what should I sow in spring?"))
        return bridge

    return run(scenario())


def test_the_suggestions_come_as_one_time_buttons_under_the_answer(services, monkeypatch):
    fake = BotApi()
    _answered(services, fake, monkeypatch)
    edit = fake.of("editMessageReplyMarkup")[-1]
    assert edit["chat_id"] == OWNER_CHAT and isinstance(edit["message_id"], int)
    shown = buttons(fake)
    assert [b["text"] for b in shown] == SUGGESTED
    assert all(b["callback_data"].startswith("q:") and len(b["callback_data"].encode()) <= 64 for b in shown)
    assert len({b["callback_data"] for b in shown}) == 3 and not any(s in b["callback_data"] for s in SUGGESTED for b in shown)
    assert "You could ask" not in " ".join(body["text"] for body in fake.of("sendMessage"))


def test_a_tap_is_the_owners_next_message_exactly_once(services, monkeypatch):
    fake, runner = BotApi(), FakeRunner()
    bridge = _answered(services, fake, monkeypatch, runner)
    edit = fake.of("editMessageReplyMarkup")[-1]
    data = buttons(fake)[1]["callback_data"]

    async def scenario():
        await bridge.process_update(tap(data, edit["message_id"], OWNER_TG, OWNER_CHAT, update_id=60))
        await bridge.process_update(tap(data, edit["message_id"], OWNER_TG, OWNER_CHAT, update_id=61))

    run(scenario())
    assert len(runner.requests) == 2 and runner.requests[-1].message.endswith("Which seeds need shade?")
    answers = fake.of("answerCallbackQuery")
    assert answers[0].get("text") is None and answers[1]["text"] == "That suggestion is no longer available."
    closed = [e for e in fake.of("editMessageReplyMarkup") if e["message_id"] == edit["message_id"]][1]
    assert closed["reply_markup"]["inline_keyboard"] == [[{"text": "✓ Which seeds need shade?", "disabled": {}}]]


def test_taps_from_anybody_else_or_elsewhere_get_no_answer_at_all(services, monkeypatch):
    fake, runner = BotApi(), FakeRunner()
    bridge = _answered(services, fake, monkeypatch, runner)
    edit = fake.of("editMessageReplyMarkup")[-1]
    data = buttons(fake)[0]["callback_data"]

    async def scenario():
        await bridge.process_update(tap(data, edit["message_id"], STRANGER_TG, OWNER_CHAT, update_id=70))
        await bridge.process_update(tap(data, edit["message_id"], OWNER_TG, -100123, kind="group", update_id=71))
        await bridge.process_update(tap(data, edit["message_id"] + 5, OWNER_TG, OWNER_CHAT, update_id=72))
        await bridge.process_update(tap("q:forged-token", edit["message_id"], OWNER_TG, OWNER_CHAT, update_id=73))

    run(scenario())
    answers = fake.of("answerCallbackQuery")
    assert len(answers) == 2 and all(a["text"] == "That suggestion is no longer available." for a in answers)
    assert len(runner.requests) == 1 and bridge.quick.live() == 3          # still tappable by the owner


def test_a_suggestion_expires(services, monkeypatch):
    fake, runner, clock = BotApi(), FakeRunner(), Clock()
    _suggest(monkeypatch)

    async def scenario():
        bridge = await paired_bridge(services, fake, runner, command_menu=True)
        bridge._clock = clock
        await bridge.process_update(_update(2, OWNER_TG, "what should I sow in spring?"))
        edit = fake.of("editMessageReplyMarkup")[-1]
        clock.now += QUICK_TTL_S + 1
        await bridge.process_update(tap(buttons(fake)[0]["callback_data"], edit["message_id"], OWNER_TG, OWNER_CHAT))

    run(scenario())
    assert fake.of("answerCallbackQuery")[-1]["text"] == "That suggestion is no longer available."
    assert len(runner.requests) == 1


def test_no_suggestions_no_buttons(services, monkeypatch):
    fake = BotApi()
    _answered(services, fake, monkeypatch, options=[])
    assert "editMessageReplyMarkup" not in fake.methods()
