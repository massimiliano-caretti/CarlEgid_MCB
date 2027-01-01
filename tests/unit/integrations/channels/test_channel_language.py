"""
The bridge's own texts in the paired account's language (2026-11-14, a known limitation: "bridge messages English
only"): pairing, /help, /new, /chats and the errors follow the language of the Telegram app (language_code of the
message being answered, else the last one seen, kept in the channel state); English when it is unknown or the
catalog has no translation. Against the fake Telegram API of test_sharing_bridge_batch.
"""

from __future__ import annotations

import asyncio

from tests.unit.integrations.test_sharing_bridge_batch import OWNER_TG, FakeTelegram, _paired, _update


def _italian(update_id, text):
    update = _update(update_id, OWNER_TG, text)
    update["message"]["from"]["language_code"] = "it"
    return update


def test_pairing_and_commands_answer_in_the_app_language(services):
    fake = FakeTelegram()

    async def scenario():
        bridge, code = await _paired(services, fake)
        await bridge.process_update(_italian(2, f"/start {code}"))
        paired = fake.sent[-1]["text"]
        assert "Comandi" in paired and "Commands" not in paired, paired
        assert bridge.load_state().language == "it"
        await bridge.process_update(_italian(3, "/new"))
        assert fake.sent[-1]["text"] != "New chat started."
        await bridge.process_update(_update(4, OWNER_TG, "/help"))         # the app switched to English
        assert "Commands" in fake.sent[-1]["text"]
        assert bridge.load_state().language == "en"

    asyncio.run(scenario())


def test_without_a_known_language_the_texts_stay_english(services):
    fake = FakeTelegram()

    async def scenario():
        bridge, code = await _paired(services, fake)
        update = _update(2, OWNER_TG, f"/start {code}")
        update["message"]["from"].pop("language_code")
        await bridge.process_update(update)
        assert "Commands" in fake.sent[-1]["text"]
        assert bridge.say("plain text, not a template") == "plain text, not a template"

    asyncio.run(scenario())
