"""
The same chat on the phone (integrations.telegram.continue_on_phone, off by default; RG-10).

"Continue on the phone" in the chat menu of the PC binds the open chat to the paired Telegram account: the channel
continues that chat, its topic opens (integrations.telegram.topics; the private chat itself without topics) and a turn
already running on the PC is streamed there at once, with the live replica of the remote control (outbound.py). From
then on every PC turn of that chat is streamed there too, even with the replica switch off, and a reply written there
continues the same chat: the PC view follows it live (interface/js/components/phone_handoff.js asks whether a turn
runs and follows it as after a reload).

  - Only the owner's own chats and the owner's paired Telegram account: a reply from anybody else is never read (the
    bridge's rule); a temporary or confidential chat is never bound (its content never reaches Telegram).
  - Nothing is sent that the chat does not show: the question, the steps, the answer and its own files (the replica).
  - Revocable from both sides: "Back to the PC only" on the PC (its topic is forgotten, so a message there starts a new
    chat) or /pc on the phone; /new, /continue N, a PC turn in another chat with the replica on, unpairing: the bind ends.
  - The bind is one field of the bridge state (phone_chat): an older version ignores it.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any

from engine.core.i18n import msg

logger = logging.getLogger(__name__)


class TelegramPhone:
    """The chat continued on the phone (telegram.py creates one per bridge)."""

    def __init__(self, bridge: Any):
        self._bridge = bridge
        self._watching: dict[str, asyncio.Task] = {}     # chat -> the stream of the turn that ran when it was bound

    @property
    def enabled(self) -> bool:
        return bool(self._bridge.config.get("continue_on_phone", False))

    def bound(self, state: Any, conversation_id: str | None) -> bool:
        """This chat continues on the phone: bound to it and still the chat the channel continues."""
        return bool(self.enabled and conversation_id and getattr(state, "paired", False)
                    and getattr(state, "phone_chat", None) == conversation_id == state.conversation_id)

    def _refusal(self, state: Any, conversation_id: str, user_id: str | None) -> str:
        """Why this chat cannot be continued on the phone ("" = it can)."""
        bridge = self._bridge
        if not self.enabled or not bridge.allowed:
            return msg("Continuing a chat on the phone is turned off (integrations.telegram.continue_on_phone)")
        if not state.paired or state.chat_id is None:
            return msg("Pair the {channel} channel first", channel=bridge.label)
        if not state.enabled or not bridge.running:
            return msg("Switch the remote control on first")
        conversations = bridge._services.conversations
        conversation = conversations.get_conversation(conversation_id)
        if not conversation or user_id != state.owner_user_id or not conversations.belongs_to(conversation, state.owner_user_id):
            return msg("This chat does not belong to the account paired with {channel}", channel=bridge.label)
        if conversation.get("temporary") or bridge._confidential(conversation_id):
            return msg("This chat stays on the PC: its content never goes to a channel")
        return ""

    def status(self, conversation_id: str, user_id: str | None) -> dict[str, Any]:
        state = self._bridge.load_state()
        bound = self.bound(state, conversation_id)
        thread = ((state.topics or {}).get(conversation_id) or {}).get("thread") if bound else None
        return {"available": self.enabled and not self._refusal(state, conversation_id, user_id), "bound": bound,
                "watching": conversation_id in self._watching, "link": self._bridge.topics.link(state, thread)}

    async def bind(self, conversation_id: str, user_id: str | None) -> dict[str, Any]:
        """The chat continues on the phone: its topic, a line there, the running turn streamed (ValueError: why not)."""
        bridge = self._bridge
        state = bridge.load_state()
        refused = self._refusal(state, conversation_id, user_id)
        if refused:
            raise ValueError(refused)
        state.conversation_id = state.phone_chat = conversation_id
        bridge.save_state(state)
        place = await bridge.conversation_place(state, conversation_id, state.chat_id)
        title = (bridge._services.conversations.get_conversation(conversation_id) or {}).get("title") or "CarlEgid"
        await bridge.send(place, bridge.say(msg("📱 This chat continues here from the PC: {title}", title=title)) + "\n"
                          + bridge.say(msg("Write here to go on; /pc gives it back to the PC only.")))
        self.watch(conversation_id)
        return self.status(conversation_id, user_id)

    def watch(self, conversation_id: str) -> bool:
        """The turn running now in the chat, streamed to the phone (unless the replica already follows it)."""
        bridge = self._bridge
        runner = bridge._runner
        broadcast = runner.turn_broadcast(conversation_id) if runner is not None and hasattr(runner, "turn_broadcast") else None
        if broadcast is None or conversation_id in bridge.replicating or conversation_id in self._watching:
            return False
        state = bridge.load_state()
        messages = bridge._services.conversations.list_messages(conversation_id)
        question = next((m.get("content") or "" for m in reversed(messages) if m.get("role") == "user"), "")
        request = SimpleNamespace(message=question, language=state.language or None, user_id=state.owner_user_id)
        events = broadcast.observe()

        async def stream() -> None:
            bridge.replicating.add(conversation_id)
            try:
                await bridge.replicate_turn(conversation_id, request, events)
            except asyncio.CancelledError:
                raise
            except Exception as exc:                  # the stream never disturbs the turn
                logger.warning("Telegram: the running turn was not streamed to the phone: %s", exc)
            finally:
                broadcast.unsubscribe(events)
                bridge.replicating.discard(conversation_id)
                self._watching.pop(conversation_id, None)

        try:
            self._watching[conversation_id] = asyncio.get_running_loop().create_task(stream())
        except RuntimeError:
            broadcast.unsubscribe(events)
            return False
        return True

    async def release(self, conversation_id: str, user_id: str | None) -> dict[str, Any]:
        """Back to the PC only (from the PC): the stream stops, the topic is forgotten, the phone is told."""
        bridge = self._bridge
        state = bridge.load_state()
        if user_id != state.owner_user_id:
            raise ValueError(msg("This chat does not belong to the account paired with {channel}", channel=bridge.label))
        was_bound = self.bound(state, conversation_id)
        place = await bridge.conversation_place(state, conversation_id, state.chat_id) if was_bound else None
        self._stop(conversation_id)
        if getattr(state, "phone_chat", None) == conversation_id:
            state.phone_chat = None
            if state.conversation_id == conversation_id:
                state.conversation_id = None          # the next message from the phone starts a new chat
            state.topics = {cid: entry for cid, entry in (state.topics or {}).items() if cid != conversation_id}
            bridge.save_state(state)
        if place is not None:
            try:
                await bridge.send(place, msg("💻 This chat went back to the PC: what you write here now starts a new chat."))
            except Exception as exc:
                logger.debug("Telegram: the end of the bind was not told on the phone: %s", exc)
        return self.status(conversation_id, user_id)

    async def command(self, state: Any, address: Any) -> None:
        """/pc on the phone: the chat goes back to the PC only (its turns are no longer streamed here)."""
        conversation_id = getattr(state, "phone_chat", None)
        if not self.bound(state, conversation_id):
            await self._bridge.send(address, msg("No chat of the PC continues here now."))
            return
        self._stop(conversation_id)
        state.phone_chat = None
        self._bridge.save_state(state)
        await self._bridge.send(address, msg("Done: the turns written on the PC in this chat are no longer sent here."))

    def forget(self, state: Any) -> None:
        """Unpaired: no chat continues on the phone."""
        for conversation_id in list(self._watching):
            self._stop(conversation_id)
        state.phone_chat = None

    def _stop(self, conversation_id: str | None) -> None:
        task = self._watching.pop(conversation_id or "", None)
        if task is not None and not task.done():
            task.cancel()
