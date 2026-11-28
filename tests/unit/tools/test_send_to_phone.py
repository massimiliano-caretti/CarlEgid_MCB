"""
send_to_phone (the owner's request 2026-10-23: "scrivimi su telegram la posizione del pub" got "non posso inviare
messaggi su Telegram"): a message to the owner's paired channel, Telegram first; a paused channel is opened for the
message and closed again; nobody but the owner can use it; a refusal is caught by the capability check.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.integrations.channels.manager import ChannelManager
from engine.tools.personal.phone_message import SendToPhoneTool


class Adapter:
    def __init__(self, name, paired=True, running=False):
        self.name, self.label, self.running, self.paired = name, name.title(), running, paired
        self.sent, self.events = [], []

    def load_state(self):
        return SimpleNamespace(paired=self.paired)

    def address(self, state):
        return 42 if state.paired else None

    async def open(self):
        self.events.append("open")

    async def close(self):
        self.events.append("close")

    async def send(self, address, text):
        self.sent.append((address, text))

    async def send_file(self, address, file):
        self.sent.append((address, file.name))


def _manager(*adapters):
    manager = ChannelManager.__new__(ChannelManager)
    manager.all = lambda: list(adapters)
    return manager


def test_telegram_first_and_a_paused_channel_is_opened_and_closed(tmp_path):
    telegram, discord = Adapter("telegram"), Adapter("discord", running=True)
    photo = tmp_path / "map.png"
    photo.write_bytes(b"\x89PNG")
    label = asyncio.run(_manager(discord, telegram).send_to_owner("The Old Mill, 11 High St", [photo]))
    assert label == "Telegram" and telegram.sent == [(42, "The Old Mill, 11 High St"), (42, "map.png")]
    assert telegram.events == ["open", "close"] and discord.sent == []
    assert asyncio.run(_manager(discord, telegram).send_to_owner("hi", name="discord")) == "Discord"
    assert discord.events == []                                        # already running: left as it is


def test_no_paired_channel_is_a_clear_failure():
    try:
        asyncio.run(_manager(Adapter("telegram", paired=False)).send_to_owner("hi"))
    except RuntimeError as exc:
        assert "pair one" in str(exc)
    else:
        raise AssertionError("expected a failure")


def _context(tmp_path, channels, user=None, restricted=False):
    services = SimpleNamespace(channels=channels, users=SimpleNamespace(get=lambda uid: user))
    return SimpleNamespace(services=services, user_id="u1" if user else None, restricted=restricted, workspace=tmp_path)


def test_the_tool_sends_to_the_owner_only(tmp_path):
    telegram = Adapter("telegram")
    manager = _manager(telegram)
    result = asyncio.run(SendToPhoneTool().run({"message": "Ecco la posizione"}, _context(tmp_path, manager)))
    assert result.ok and "Telegram" in result.output and telegram.sent == [(42, "MainProfile: Ecco la posizione")]
    refused = asyncio.run(SendToPhoneTool().run({"message": "x"}, _context(tmp_path, manager, restricted=True)))
    other = asyncio.run(SendToPhoneTool().run({"message": "x"},
                                              _context(tmp_path, manager, user={"role": "user"})))
    assert not refused.ok and not other.ok and len(telegram.sent) == 1


def test_a_refusal_to_write_on_telegram_is_caught():
    from engine.agents.loop.capability_check import denied_capabilities

    assert denied_capabilities("Non posso inviare messaggi su Telegram o su altre piattaforme.") == ["message"]
