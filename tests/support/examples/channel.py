"""
A minimal chat channel (docs/EXTENDING.md "A chat channel"): a ChannelAdapter subclass whose "service" is an in-memory
mailbox, so the whole life of a real adapter runs without a network: configure, pairing with the one-time code, the
paired account only, a restricted chat turn, the answer sent back, stop. Not registered anywhere: the tests hand it to
a ChannelManager (adapters=[...]).

What an adapter provides (engine/integrations/channels/base.py): name / label, configured(), configure(),
open() / close() (the service's client), fetch() (one round of polling), process_update() (raw update -> Inbound ->
accept) and send_text(). Everything else (pairing, the queue, commands, turns, mirroring, errors recorded in the
state) is the common layer's.
"""

from __future__ import annotations

import asyncio
from typing import Any

from engine.integrations.channels.base import ChannelAdapter
from engine.integrations.channels.common import ChannelApiError, Inbound, PeerState

POLL_WAIT_S = 0.05           # how long one fetch() waits for a message (a real service long-polls ~30-50 s)


class Mailbox:
    """The 'service': what the person writes (inbox) and what CarlEgid answered (sent)."""

    def __init__(self) -> None:
        self.inbox: asyncio.Queue | None = None
        self.sent: list[tuple[str, str]] = []
        self.opened = 0

    def write(self, sender: str, text: str, direct: bool = True) -> None:
        assert self.inbox is not None, "the channel is not open"
        self.inbox.put_nowait({"from": sender, "text": text, "direct": direct})


class LoopbackChannel(ChannelAdapter):
    name = "loopback"
    label = "Loopback (example)"
    state_class = PeerState

    def __init__(self, services, runner=None, mailbox: Mailbox | None = None, **kwargs):
        super().__init__(services, runner, **kwargs)
        self.mailbox = mailbox or Mailbox()

    # Configuration: a real adapter checks the credentials with the service and stores them as a secret
    def configured(self) -> bool:
        return bool(self.load_state().account_name)

    async def configure(self, secret: str | None, options: dict[str, Any]) -> dict:
        state = self.load_state()
        state.account_name = str(options.get("account") or "carlegid")
        self.save_state(state)
        return self.status()

    # The service's client
    async def open(self) -> None:
        self.mailbox.inbox = asyncio.Queue()
        self.mailbox.opened += 1

    async def close(self) -> None:
        self.mailbox.inbox = None

    async def fetch(self, state: PeerState) -> list:
        if self.mailbox.inbox is None:
            raise ChannelApiError("the mailbox is closed")
        try:
            return [await asyncio.wait_for(self.mailbox.inbox.get(), POLL_WAIT_S)]
        except asyncio.TimeoutError:
            return []

    async def process_update(self, update: dict) -> None:
        await self.accept(Inbound(sender_id=update["from"], address=update["from"], text=update["text"],
                                  sender_name=update["from"].title(), direct=update["direct"]))

    async def send_text(self, address: Any, text: str) -> None:
        self.mailbox.sent.append((str(address), text))
