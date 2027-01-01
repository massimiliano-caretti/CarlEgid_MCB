"""
The incoming side of a channel adapter (a mixin of ChannelAdapter, engine/integrations/channels/base.py):
pairing, the paired account only, the queue, the chat commands (/new, /chats, /continue, /mirror...), voice
notes, and the turn run as a restricted chat of the owner.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
from typing import Any

from engine.core import persons
from engine.core.i18n import msg
from engine.core import stream_events
from engine.core.ids import utc_now_iso
from engine.integrations.channels.common import (
    CHANNEL_CLIENT, CHANNEL_NOTE, MAX_INBOUND_CHARS, MAX_LISTED_CHATS, MAX_PAIRING_FAILURES, OWNER_AUTO_TOOLS,
    OWNER_CHANNEL_NOTE, PAIRING_LENGTH, TYPING_EVERY_S, ChannelApiError, ChannelState, Inbound, InboundFile,
    channel_tools, hash_code, normalize_code,
)
from engine.security.privacy.sensitive import chat_categories, withheld_notice
from engine.tools.framework.base import Tool

logger = logging.getLogger(__name__)


class ChannelInbound:
    # ------------------------------------------------------------------ #
    # Incoming messages
    # ------------------------------------------------------------------ #

    async def accept(self, inbound: Inbound, state: ChannelState | None = None, queued: Any = None) -> None:
        """
        Approval replies and agent tasks of allow-listed senders first; then pairing, and only the paired account in
        its direct chat: its messages are queued (one at a time).
        """
        state = state or self.load_state()
        if inbound.from_bot:
            return
        if state.paired and await self.approval_relay().answer(self, inbound, state):
            return                                   # the owner's "approve CODE" / "deny CODE" (approval_relay.py)
        task = self.match_task(inbound, state) if state.paired else None
        if task is not None:
            await self.submit_task(inbound, task)    # an allow-listed sender's agent task (agent_tasks.py)
            return
        if not inbound.direct:
            return
        if not state.paired:
            await self._try_pairing(inbound, state)
            return
        if not self.is_owner(inbound, state):
            return                                   # anybody else: no answer at all
        if self._queue is not None:
            self._queue.put_nowait(queued if queued is not None else inbound)
        else:
            await self.handle_queued(queued if queued is not None else inbound)

    async def _try_pairing(self, inbound: Inbound, state: ChannelState) -> None:
        """Only the pending one-time code is accepted; everything else gets no answer."""
        if not self.pairing_pending(state):
            return
        text = (inbound.pairing_text if inbound.pairing_text is not None else inbound.text or "").strip()
        if text.startswith("/start"):
            text = text[len("/start"):]
        if not hmac.compare_digest(hash_code(text), state.pairing_hash) or len(normalize_code(text)) != PAIRING_LENGTH:
            state.pairing_failures += 1
            if state.pairing_failures >= MAX_PAIRING_FAILURES:
                state.pairing_hash, state.enabled = "", False     # too many wrong codes: start again from CarlEgid
            self.save_state(state)
            return
        self.bind_peer(state, inbound)
        state.paired_at, state.pairing_hash, state.pairing_failures, state.last_error = utc_now_iso(), "", 0, ""
        state.language = inbound.language or state.language
        self.save_state(state)
        await self.send(self.address(state), self.say(msg("Paired with {assistant}. Write to me as in a chat; voice notes "
                                                          "and photos work too.", assistant=persons.name()))
                        + "\n\n" + self.help_text())

    def help_text(self) -> str:
        return self.say(msg("Commands: /new starts a new chat, /help shows this help. From {channel} I cannot use the "
                            "computer (files, programs, desktop): I can search and read the web, use your memory, read your "
                            "calendar and set reminders. Actions that need your approval must be approved in CarlEgid.",
                            channel=self.label)) + "\n" + self.say(self.chat_commands_text())

    @staticmethod
    def chat_commands_text() -> str:
        return msg("The chat continues on the PC too. /chats lists your recent chats, /continue N continues one of them, "
                   "/mirror on sends here also the answers you get on the PC in this chat (/mirror off stops it).")

    def _rate_limited(self) -> bool:
        now = self._clock()
        while self._recent and now - self._recent[0] > 60:
            self._recent.popleft()
        if len(self._recent) >= int(self.config.get("max_messages_per_minute", 6)):
            return True
        self._recent.append(now)
        return False

    async def handle_inbound(self, inbound: Inbound) -> None:
        """A message of the paired account: command, or a chat turn whose answer goes back to the channel."""
        state = self.load_state()
        address = self.address(state)
        if address is None:
            return
        address = self.reply_address(inbound, address)
        if inbound.language and inbound.language != state.language:
            state.language = inbound.language                  # the bridge's own texts follow the app's language
            self.save_state(state)
        if self._rate_limited():
            if self._clock() - self._limit_warned_at > 60:
                self._limit_warned_at = self._clock()
                await self.send(address, msg("Too many messages: wait a minute and try again."))
            return
        text = (inbound.text or "").strip()[:MAX_INBOUND_CHARS]
        command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
        if await self._command(command, text, state, address):
            return
        conversation_id = self.inbound_conversation(inbound, state)
        attachment_ids: list[str] = []
        try:
            for audio in [f for f in inbound.files if f.is_audio]:
                transcript = await self._transcribe(audio)
                if not transcript:
                    await self.send(address, msg("I could not understand the voice note."))
                    return
                text = f"{text}\n\n{transcript}".strip() if text else transcript
            for file in [f for f in inbound.files if not f.is_audio]:
                data = await file.fetch()
                if len(data) > self.max_file_bytes:
                    raise ChannelApiError("file too large")
                attachment_ids.append(self._services.files.save_bytes(conversation_id, file.name, data)["id"])
                if file.is_image:
                    text = text or "What is in this image?"
                else:
                    text = text or "I am sending you this file."
        except ChannelApiError as exc:
            await self.send(address, msg("The attachment could not be downloaded from {channel}: {error}",
                                         channel=self.label, error=exc.description))
            return
        if inbound.cards and not text:
            text = "I am sharing my location."
        if not text:
            await self.send(address, self.empty_message_text())
            return
        if self._confidential(conversation_id):
            await self.send(address, withheld_notice())   # nothing of a confidential chat goes through the channel
            return
        before = len(self._services.conversations.list_messages(conversation_id))
        answer = await self._typing_while(address, self.run_turn(conversation_id, text, attachment_ids, state,
                                                                 inbound.language, cards=inbound.cards, address=address))
        if self._confidential(conversation_id):            # the turn itself read confidential files
            await self.send(address, withheld_notice())
            return
        await self.deliver_turn(inbound, address, conversation_id, answer, before)

    async def deliver_turn(self, inbound: Inbound, address: Any, conversation_id: str, answer: str, before: int) -> None:
        """The answer of a channel turn and its files (Telegram can add a voice note, quick buttons, the reactions)."""
        await self.deliver(address, answer, self._answer_attachments(conversation_id, before))

    def reply_address(self, inbound: Inbound, address: Any) -> Any:
        """Where the answer to this message goes: the paired address (Telegram with topics: the message's topic)."""
        return address

    def inbound_conversation(self, inbound: Inbound, state: ChannelState) -> str:
        """The chat this message continues (Telegram with topics: the chat of the message's topic)."""
        return self._conversation(state)

    def _confidential(self, conversation_id: str) -> bool:
        """
        The chat holds health / legal / financial data (engine/security/privacy/sensitive.py): no dialog is possible on a
        channel, so its content never goes through one (only a generic notice, no category, no data).
        """
        return bool(chat_categories(self._services, conversation_id))

    def empty_message_text(self) -> str:
        return msg("Send text, a voice note or a photo.")

    async def _command(self, command: str, text: str, state: ChannelState, address: Any) -> bool:
        """/help, /new, /chats, /continue N, /mirror on|off; True when the message was a command."""
        if command in ("/help", "/start"):
            await self.send(address, self.help_text())
            return True
        if command == "/new":
            state.conversation_id = None
            self.save_state(state)
            await self.send(address, msg("New chat started."))
            return True
        if command == "/chats":
            chats = self._recent_chats(state)
            if not chats:
                await self.send(address, msg("No chats yet."))
                return True
            lines = [f"{index}. {chat['title']}" + (" *" if chat["id"] == state.conversation_id else "")
                     for index, chat in enumerate(chats, 1)]
            await self.send(address, self.say(msg("Your recent chats (* = the one continued here):")) + "\n" + "\n".join(lines)
                            + "\n" + self.say(msg("Send /continue N to continue one of them.")))
            return True
        if command == "/continue":
            argument = text.split()[1] if len(text.split()) > 1 else ""
            chats = self._recent_chats(state)
            if not argument.isdigit() or not 1 <= int(argument) <= len(chats):
                await self.send(address, msg("Send /chats, then /continue N with the number of the chat."))
                return True
            chosen = chats[int(argument) - 1]
            state.conversation_id = chosen["id"]
            self.save_state(state)
            await self.send(address, msg("Now continuing: {title}", title=chosen["title"]))
            return True
        if command == "/mirror":
            argument = (text.split()[1] if len(text.split()) > 1 else "").lower()
            if argument not in ("on", "off"):
                await self.send(address, msg("Mirroring is {state}. Send /mirror on or /mirror off.",
                                             state="on" if state.mirror else "off"))
                return True
            state.mirror = argument == "on"
            self.save_state(state)
            await self.send(address, msg("The answers given on the PC in this chat are now sent here too.") if state.mirror
                            else msg("The answers given on the PC are no longer sent here."))
            return True
        return False

    def _recent_chats(self, state: ChannelState) -> list[dict]:
        try:
            chats = self._services.conversations.list_conversations(user_id=state.owner_user_id, archived=False)
        except Exception as exc:
            logger.info("%s channel: chats not listed: %s", self.label, exc)
            return []
        return [c for c in chats if not c.get("temporary")][:MAX_LISTED_CHATS]

    async def _transcribe(self, audio: InboundFile) -> str:
        data = await audio.fetch()
        try:
            return (await asyncio.to_thread(self._services.stt.transcribe, data, None)).strip()
        except Exception as exc:
            logger.warning("%s channel: voice note not transcribed: %s", self.label, exc)
            return ""

    def conversation_title(self) -> str:
        return self.label

    def _conversation(self, state: ChannelState) -> str:
        """The chat of the owner this channel continues (a new one after /new or when it was deleted)."""
        conversations = self._services.conversations
        existing = conversations.get_conversation(state.conversation_id) if state.conversation_id else None
        if existing and conversations.belongs_to(existing, state.owner_user_id):
            return existing["id"]
        created = conversations.create_conversation(title=self.conversation_title(), user_id=state.owner_user_id)
        state.conversation_id = created["id"]
        self.save_state(state)
        return created["id"]

    async def typing(self, address: Any) -> None:
        """Shows "typing..." in the channel (when it has such an indicator)."""

    async def _typing_while(self, address: Any, work) -> str:
        if not self.supports_typing:
            return await work

        async def typing() -> None:
            while True:
                try:
                    await self.typing(address)
                except ChannelApiError:
                    pass
                await asyncio.sleep(TYPING_EVERY_S)

        indicator = asyncio.create_task(typing())
        try:
            return await work
        finally:
            indicator.cancel()

    def channel_note(self) -> str:
        return CHANNEL_NOTE.format(channel=self.label)

    def owner_note(self) -> str:
        return OWNER_CHANNEL_NOTE.format(channel=self.label)

    def turn_tools(self, owner: bool = False) -> list[Tool]:
        return channel_tools(self._services, owner)

    async def run_turn(self, conversation_id: str, text: str, attachment_ids: list[str], state: ChannelState,
                       language: str | None = None, cards: list[dict] | None = None, address: Any = None) -> str:
        """Runs the chat turn (computer access off, remote limits, fixed tools); permission requests are refused."""
        from engine.agents.chat.runner import ChatAccessError, ChatTurnRequest
        from engine.security.auth import access_policy, ai_disclosure
        from engine.security.permissions.permission_manager import ALLOW_ONCE, DENY

        if self._runner is None:
            return msg("CarlEgid is not ready yet: try again in a moment.")
        owner = self._services.users.get(state.owner_user_id) if state.owner_user_id else None
        if state.owner_user_id and owner is None:
            return msg("The CarlEgid account this bridge was paired with no longer exists.")
        paired_to_owner = access_policy.user_is_owner(owner)   # the guest (no account) or an admin account
        model = str(self.config.get("model") or "auto")
        request = ChatTurnRequest(
            conversation_id=conversation_id, message=(self.owner_note() if paired_to_owner else self.channel_note()) + text, attachment_ids=attachment_ids, model=model,
            user_id=state.owner_user_id, user_display_name=owner["display_name"] if owner else None,
            computer_access=False, full_access=False, restricted=True, fixed_tools=self.turn_tools(paired_to_owner),
            client=CHANNEL_CLIENT if paired_to_owner else None,
            language=language,                       # language of the channel app: default language of the answers
            channel=self.name, cards=list(cards or []), self_owner=paired_to_owner,
        )
        try:
            self._runner.validate(request)
        except ChatAccessError as exc:
            return exc.message
        answer, error, refused = "", "", False
        notice = ai_disclosure.shown_to(getattr(self._services, "settings", None), paired_to_owner)
        draft = self.answer_stream(state, conversation_id,          # the answer live (None: not here)
                                   ai_disclosure.notice_text(language) + "\n\n" if notice else "", address=address)
        try:
            async for sse in self._runner.stream_turn(request):
                event = stream_events.from_sse(sse)
                kind = event.get("type")
                if kind == "permission_request":
                    if paired_to_owner and event.get("tool") in OWNER_AUTO_TOOLS and not event.get("warning"):
                        self._services.permissions.resolve(event["request_id"], ALLOW_ONCE)   # the owner's own reminder
                        continue
                    self._services.permissions.resolve(event["request_id"], DENY)    # nobody can approve from here
                    refused = True
                elif kind == "message_start":
                    answer = ""
                elif kind == "token":
                    answer += event.get("text", "")
                    if draft is not None:
                        draft.feed(answer)
                elif kind == "error":
                    error = event.get("text", "")
        finally:
            if draft is not None:
                await draft.close()
        if draft is not None and draft.stopped:            # Stop pressed on the draft: what was written, then why
            answer = (answer.strip() + "\n\n" if answer.strip() else "") + self.say(msg("⏹ Stopped."), language)
        answer = answer.strip() or error or msg("(no answer)")
        if refused:
            answer += "\n\n" + msg("Some actions need your approval: open CarlEgid to approve them.")
        return ai_disclosure.channel_answer(self._services, conversation_id, answer, paired_to_owner, language)   # GR11

    def _answer_attachments(self, conversation_id: str, after: int) -> list[dict]:
        """Attachments (cards and files) of the answers saved after the first `after` messages of the chat."""
        try:
            messages = self._services.conversations.list_messages(conversation_id)[after:]
        except Exception:
            return []
        return [a for m in messages if m.get("role") == "assistant" for a in m.get("attachments") or []]
