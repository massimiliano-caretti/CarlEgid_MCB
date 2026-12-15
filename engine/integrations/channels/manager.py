"""
Every remote channel of the engine: created at start-up, started when configured and paired, stopped with
the engine; the link between the chats of the PC and the channels.

  - bindings(conversation_id): the channels that continue a chat (the PC shows "continues on Telegram");
  - bind(): the PC chooses which chat a channel continues;
  - turn_started(): with the replica on (remote control), a turn written on the PC by the paired account is followed
    live on the channel (the question, a status message with the steps, the answer) and the channel continues that chat;
  - relay: the permission requests of the channels' agent tasks, asked to the owner (approval_relay.py);
  - turn_finished(): a turn written on the PC in a chat bound to a channel with mirroring on is also sent to
    that channel (turns that came from a channel are never sent back).

Slack, Teams and Linear (agent tasks) are adapters like the others; a WhatsApp adapter (or any other) is one more ChannelAdapter subclass in ADAPTERS.
"""

from __future__ import annotations

import asyncio
import logging
import mimetypes
from typing import TYPE_CHECKING, Any

from engine.integrations.channels.approval_relay import ApprovalRelay
from engine.integrations.channels.base import ChannelAdapter
from engine.core.service_views import Channels

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner

logger = logging.getLogger(__name__)

TASK_STOP_TIMEOUT_S = 5.0          # how long stop_all waits for the cancelled channel tasks


def adapter_classes() -> list[type[ChannelAdapter]]:
    from engine.integrations.channels.discord import DiscordChannel
    from engine.integrations.channels.email_channel import EmailChannel
    from engine.integrations.channels.linear import LinearChannel
    from engine.integrations.channels.matrix import MatrixChannel
    from engine.integrations.channels.signal import SignalChannel
    from engine.integrations.channels.slack import SlackChannel
    from engine.integrations.channels.teams import TeamsChannel
    from engine.integrations.channels.telegram import TelegramBridge

    return [TelegramBridge, DiscordChannel, MatrixChannel, SignalChannel, EmailChannel, SlackChannel, TeamsChannel,
            LinearChannel]


class ChannelManager:
    def __init__(self, services: Channels, runner: "ChatRunner | None" = None,
                 adapters: list[ChannelAdapter] | None = None):
        self._services = services
        self._runner = runner
        self._adapters: dict[str, ChannelAdapter] = {}
        # One relay of the agent tasks' permission requests to the owner, for every channel (approval_relay.py)
        self.relay = ApprovalRelay(services, self.all)
        for adapter in adapters if adapters is not None else [cls(services, runner) for cls in adapter_classes()]:
            self._adapters[adapter.name] = adapter
            adapter.relay = self.relay
        self._background: set[asyncio.Task] = set()

    def get(self, name: str) -> ChannelAdapter | None:
        return self._adapters.get(name)

    def all(self) -> list[ChannelAdapter]:
        return list(self._adapters.values())

    def replace(self, adapter: ChannelAdapter) -> None:
        self._adapters[adapter.name] = adapter
        adapter.relay = self.relay

    def statuses(self) -> list[dict[str, Any]]:
        found = []
        for adapter in self.all():
            try:
                found.append(adapter.status())
            except Exception as exc:                  # one broken channel never hides the others
                logger.warning("%s channel: status not read: %s", adapter.label, exc)
        return found

    async def start_all(self) -> None:
        for adapter in self.all():
            try:
                await adapter.start_if_configured()
            except Exception:
                logger.exception("%s channel: not started", adapter.label)

    async def stop_all(self) -> None:
        """The channel tasks cancelled AND awaited (up to TASK_STOP_TIMEOUT_S, AR-18), then every adapter stopped."""
        tasks = [task for task in self._background if not task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            _, alive = await asyncio.wait(tasks, timeout=TASK_STOP_TIMEOUT_S)
            if alive:
                logger.warning("Chat channels: %d task(s) did not stop within %.0f s", len(alive), TASK_STOP_TIMEOUT_S)
        for adapter in self.all():
            try:
                await adapter.stop()
            except Exception:
                logger.exception("%s channel: not stopped cleanly", adapter.label)

    # ------------------------------------------------------------------ #
    # Chats shared with the PC
    # ------------------------------------------------------------------ #

    def bindings(self, conversation_id: str) -> list[dict[str, Any]]:
        """The paired channels that continue this chat."""
        bound = []
        for adapter in self.all():
            try:
                state = adapter.load_state()
            except Exception as exc:
                logger.warning("%s channel: state not read: %s", adapter.label, exc)
                continue
            if state.paired and state.conversation_id == conversation_id:
                bound.append({"name": adapter.name, "label": adapter.label, "mirror": bool(state.mirror),
                              "running": adapter.running})
        return bound

    def paired(self) -> list[dict[str, Any]]:
        """The paired channels (the PC offers "continue this chat on ...")."""
        found = []
        for adapter in self.all():
            try:
                state = adapter.load_state()
            except Exception as exc:                  # one broken channel never hides the others (as statuses())
                logger.warning("%s channel: state not read: %s", adapter.label, exc)
                continue
            if state.paired:
                found.append({"name": adapter.name, "label": adapter.label, "conversation_id": state.conversation_id,
                              "mirror": bool(state.mirror)})
        return found

    async def send_to_owner(self, text: str, files: list | None = None, name: str = "") -> str:
        """
        A message to the owner on a paired channel (send_to_phone; the owner asked for it, 2026-10-23): `name`, else
        Telegram, else the first paired one. A paused channel (not polling) is opened for this message and closed
        again. Returns the channel's label; a RuntimeError with the reason when none can send.
        """
        from engine.integrations.channels.cards import OutgoingFile

        adapters = sorted(self.all(), key=lambda adapter: (adapter.name != (name or "telegram"), adapter.name))
        for adapter in adapters:
            if name and adapter.name != name:
                continue
            state = adapter.load_state()
            address = adapter.address(state) if state.paired else None
            if address is None:
                continue
            opened = not adapter.running
            if opened:
                await adapter.open()
            try:
                await adapter.send(address, text)
                for path in files or []:
                    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                    await adapter.send_file(address, OutgoingFile(path, path.name, mime, path.stat().st_size))
            finally:
                if opened:
                    await adapter.close()
            return adapter.label
        raise RuntimeError(f"no paired {name or 'messaging'} channel: pair one in Settings > Integrations")

    def turn_started(self, conversation_id: str, request: Any, broadcast: Any) -> None:
        """Start of a turn (called by the chat runner): the channels with the replica on follow it live."""
        for adapter in self.all():
            try:
                if not adapter.follow_turn(conversation_id, request):
                    continue
            except Exception as exc:
                logger.warning("%s channel: replica not started: %s", adapter.label, exc)
                continue
            events = broadcast.observe()
            try:
                task = asyncio.get_running_loop().create_task(self._replicate(adapter, conversation_id, request, broadcast, events))
            except RuntimeError:
                broadcast.unsubscribe(events)
                return
            self._background.add(task)
            task.add_done_callback(self._finished)

    @staticmethod
    async def _replicate(adapter: ChannelAdapter, conversation_id: str, request: Any, broadcast: Any, events) -> None:
        replicating = getattr(adapter, "replicating", set())     # the chats streamed there now (telegram_phone.py)
        replicating.add(conversation_id)
        try:
            await adapter.replicate_turn(conversation_id, request, events)
        finally:
            broadcast.unsubscribe(events)
            replicating.discard(conversation_id)

    def turn_finished(self, conversation_id: str, request: Any) -> None:
        """End of a turn (called by the chat runner): mirrors PC turns to the bound channels that want them."""
        if getattr(request, "channel", None) or getattr(request, "temporary", False):
            return
        for adapter in self.all():
            try:
                state = adapter.load_state()
            except Exception:
                continue
            if not (state.paired and state.mirror and state.conversation_id == conversation_id and adapter.running):
                continue
            follows = getattr(adapter, "follows_live", None)
            live = follows(state, conversation_id) if follows is not None else getattr(state, "follow_pc", False)
            if live and getattr(state, "enabled", False):
                continue                              # the live replica already sent this turn
            try:
                task = asyncio.get_running_loop().create_task(adapter.mirror_turn(conversation_id))
            except RuntimeError:
                return
            self._background.add(task)
            task.add_done_callback(self._finished)

    def _finished(self, task: asyncio.Task) -> None:
        self._background.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.warning("Channel mirroring failed: %s", task.exception())
