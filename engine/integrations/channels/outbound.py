"""
The outgoing side of a channel adapter (a mixin of ChannelAdapter, engine/integrations/channels/base.py): text
split under the channel's limit, files and cards, the mirror of the PC's answers and the live replica of a PC
turn (a status message edited while the turn runs).
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from engine.core.i18n import Localizable, localized, msg
from engine.integrations.channels.cards import OutgoingFile, render_cards
from engine.integrations.channels.common import ChannelApiError, split_plain
from engine.security.privacy.sensitive import withheld_notice

logger = logging.getLogger(__name__)

REPLICA_EDIT_EVERY_S = 2.5                        # live replica: at most one edit of the status message this often
REPLICA_MAX_STEPS = 8                             # steps listed in the status message (the latest ones)
REPLICA_QUESTION_CHARS = 1500


class ChannelOutbound:
    # ------------------------------------------------------------------ #
    # Outgoing messages
    # ------------------------------------------------------------------ #

    async def send_text(self, address: Any, text: str) -> None:
        """Sends one piece of plain text (under message_limit)."""
        raise NotImplementedError

    async def send_file(self, address: Any, file: OutgoingFile, caption: str = "") -> None:
        """Sends a file (only for channels with supports_files)."""
        raise ChannelApiError("files are not supported")

    def say(self, text: Any, language: str | None = None) -> str:
        """A text of the bridge itself (msg()) in the paired account's language: the one of the message being answered,
        else the last one seen; English when none is known or the catalog has no translation."""
        return localized(text, language or self.load_state().language or None)

    async def send(self, address: Any, text: str) -> None:
        text = self.say(text) if isinstance(text, Localizable) else text
        for piece in split_plain(text, self.message_limit):
            try:
                await self.send_text(address, piece)
            except ChannelApiError as exc:
                self._record_error(exc.description)

    async def send_answer(self, address: Any, answer: str) -> None:
        await self.send(address, answer)

    async def send_report(self, address: Any, report: str) -> None:
        """An agent task's final report (Telegram with rich_messages: a rich message, its detail expandable)."""
        await self.send_answer(address, report)

    async def deliver(self, address: Any, answer: str, attachments: list[dict], report: bool = False) -> None:
        """The answer (or a task's report), then its cards as text and its files (per channel capability)."""
        await (self.send_report if report else self.send_answer)(address, answer)
        await self.send_cards(address, attachments)

    async def send_cards(self, address: Any, attachments: list[dict]) -> None:
        texts, files = render_cards(attachments, files=self.supports_files, max_file_bytes=self.max_file_bytes)
        if texts:
            await self.send(address, "\n\n".join(texts))
        for file in files:
            try:
                await self.send_file(address, file)
            except ChannelApiError as exc:
                self._record_error(exc.description)
                await self.send(address, msg("{name} (open CarlEgid to see it)", name=file.name))

    def _last_exchange(self, conversation_id: str) -> tuple[str, str, list[dict]]:
        """The last question of a chat, its final answer and the files of that answer ("" when there is none)."""
        messages = self._services.conversations.list_messages(conversation_id)
        last_user = next((i for i in range(len(messages) - 1, -1, -1) if messages[i]["role"] == "user"), None)
        if last_user is None:
            return "", "", []
        answers = [m for m in messages[last_user + 1:] if m["role"] == "assistant"]
        answer = next((m["content"] for m in reversed(answers) if (m.get("content") or "").strip()), "")
        return ((messages[last_user].get("content") or "").strip(), answer,
                [a for m in answers for a in m.get("attachments") or []])

    async def mirror_turn(self, conversation_id: str) -> bool:
        """Sends to the channel the last exchange of a chat continued on the PC (mirroring on)."""
        state = self.load_state()
        address = self.address(state)
        if not state.paired or not state.mirror or state.conversation_id != conversation_id or address is None:
            return False
        question, answer, attachments = self._last_exchange(conversation_id)
        if not answer:
            return False
        if self._confidential(conversation_id):
            await self.send(address, withheld_notice())
            return False
        address = await self.conversation_place(state, conversation_id, address)
        await self.send(address, msg("On the PC you asked: {text}", text=question[:300]))
        await self.deliver(address, answer, attachments)
        return True

    # ------------------------------------------------------------------ #
    # Live replica of the PC chat
    # ------------------------------------------------------------------ #

    def set_follow(self, on: bool) -> dict:
        """Replica of the PC chat on / off (the remote control dialog)."""
        state = self.load_state()
        state.follow_pc = bool(on)
        self.save_state(state)
        return self.status()

    def follow_turn(self, conversation_id: str, request: Any) -> bool:
        """
        A turn written on the PC by the paired account starts: with the replica on, the channel now continues that
        chat (writing from the phone goes on there) and the turn is replicated live. Turns of other accounts, of
        temporary chats and of the channels themselves are never replicated.
        """
        if getattr(request, "channel", None) or getattr(request, "temporary", False) or not self.running:
            return False
        state = self.load_state()
        if not (state.paired and state.enabled and self.follows_live(state, conversation_id)) or self.address(state) is None:
            return False
        if getattr(request, "user_id", None) != state.owner_user_id:
            return False
        if state.conversation_id != conversation_id:
            state.conversation_id = conversation_id
            self.save_state(state)
        return True

    def follows_live(self, state: Any, conversation_id: str) -> bool:
        """The live replica follows this chat's PC turns (the replica switch; Telegram: also a chat on the phone)."""
        return bool(getattr(state, "follow_pc", False))

    async def send_status(self, address: Any, text: str) -> Any:
        """Sends the status message of a replicated turn; returns what edit_status needs (channels that can edit)."""
        await self.send_text(address, text)
        return None

    async def edit_status(self, address: Any, handle: Any, text: str) -> None:
        """Changes the status message (only adapters with supports_edit)."""

    def answer_stream(self, state: Any, conversation_id: str, prefix: str = "", address: Any = None) -> Any:
        """
        The live draft of an answer while its turn runs: an object with feed(text_so_far), close() and stopped (the
        owner pressed Stop there). None where the channel has none (the default; Telegram with stream_drafts on).
        """
        return None

    async def conversation_place(self, state: Any, conversation_id: str | None, fallback: Any) -> Any:
        """Where the messages of this chat go: `fallback`, the paired address (Telegram with topics: its topic)."""
        return fallback

    # Approval buttons (approval_relay.py): channels without them get the typed "approve CODE" only
    def approval_buttons_on(self) -> bool:
        return False

    async def send_approval(self, address: Any, pending: Any, text: str) -> bool:
        """Sends a permission request with its buttons; False = not sent (the relay sends the text alone)."""
        return False

    async def approval_closed(self, pending: Any, outcome: str) -> None:
        """The request ended (approved | denied | expired | elsewhere): its buttons are disabled."""

    async def replicate_turn(self, conversation_id: str, request: Any, events: asyncio.Queue) -> None:
        """
        Live replica of a PC turn: the question, ONE status message changed while CarlEgid works (the steps, a
        permission waiting on the PC), then the final answer with its files. A confidential chat sends only the
        generic notice. events is a passive listener of the turn (it ends with None).
        """
        state = self.load_state()
        address = self.address(state)
        language = getattr(request, "language", None)
        address = await self.conversation_place(state, conversation_id, address)   # never a topic when confidential

        def say(text: Any) -> str:
            return localized(text, language)

        if self._confidential(conversation_id):
            await self.send(address, say(withheld_notice()))
            while await events.get() is not None:
                pass
            return
        conversation = self._services.conversations.get_conversation(conversation_id) or {}
        question = (getattr(request, "message", "") or "").strip()
        await self.send(address, say(msg("💻 On the PC ({title}):", title=conversation.get("title") or "CarlEgid"))
                        + ("\n" + question[:REPLICA_QUESTION_CHARS] if question else ""))
        started = time.monotonic()
        steps: list[str] = []
        current = ""
        handle: Any = None
        sent_status = False
        last_edit = 0.0
        dirty = False
        errors: list[str] = []
        asked: set = set()                                # permissions already announced (a resync replays them)
        withheld = False

        from engine.agents.prompts.identity import assistant_name

        answerer = assistant_name()

        def confidential_now() -> bool:
            """Checked before each message: a turn can make the chat confidential halfway (review 2026-10-29)."""
            nonlocal withheld
            withheld = withheld or self._confidential(conversation_id)
            return withheld

        def board(final: bool) -> str:
            head = (say(msg("✅ Done in {seconds} s", seconds=int(time.monotonic() - started))) if final
                    else say(msg("⏳ {assistant} is working…", assistant=answerer)))
            hidden = len(steps) - REPLICA_MAX_STEPS
            lines = ([say(msg("… {count} earlier steps", count=hidden))] if hidden > 0 else []) + steps[-REPLICA_MAX_STEPS:]
            if current and not final:
                lines.append(current)
            return "\n".join([head, *lines])

        async def show(force: bool = False) -> None:
            nonlocal handle, sent_status, last_edit, dirty
            if not self.supports_edit:
                return                                   # no live status where a message cannot be changed
            if not force and time.monotonic() - last_edit < REPLICA_EDIT_EVERY_S:
                dirty = True
                return
            dirty, last_edit = False, time.monotonic()
            if confidential_now():
                return                                   # its status ends as the generic notice (below)
            try:
                if not sent_status:
                    handle, sent_status = await self.send_status(address, board(False)), True
                elif handle is not None:
                    await self.edit_status(address, handle, board(False))
            except Exception as exc:                     # the replica never disturbs the turn
                logger.debug("%s replica: status not updated: %s", self.label, exc)

        draft = self.answer_stream(state, conversation_id, address=address)   # the answer live, with Stop (None: not here)
        streamed = ""
        early = ""                                       # the short answer of an AppliCE turn (answer_first.py)
        try:
            while True:
                try:
                    event = await asyncio.wait_for(events.get(), timeout=max(0.5, REPLICA_EDIT_EVERY_S))
                except asyncio.TimeoutError:
                    if dirty:
                        await show(force=True)
                    continue
                if event is None:
                    break
                data = event.data if isinstance(event.data, dict) else {}
                if event.type in ("resume", "message_start"):
                    streamed = ""
                elif event.type == "token" and draft is not None:
                    streamed += str(data.get("text") or "")
                    draft.feed(streamed)
                if event.type == "resume":                    # the replay follows (first one, or after a resync)
                    steps.clear()
                    current = ""
                elif event.type == "tool_call":
                    steps.append(replica_step(str(data.get("name") or ""), data.get("arguments")))
                    current = ""
                    await show()
                elif event.type == "status":
                    text = event_text(data, "", language)
                    current = f"… {text}"[:200] if text else ""
                    await show()
                elif event.type == "permission_request" and data.get("request_id") not in asked:
                    asked.add(data.get("request_id"))
                    summary = event_text(data, "summary_", language) or str(data.get("tool") or "")
                    if not confidential_now():
                        await self.send(address, say(msg("⚠️ Waiting for your approval on the PC: {summary}",
                                                         summary=summary[:300])))
                elif event.type == "error":
                    errors.append(str(data.get("text") or "")[:300])
                elif event.type == "message_end" and (data.get("message") or {}).get("answer_first") and not early:
                    early = str(data["message"].get("content") or "").strip()     # sent at once, the AppliCE later
                    if early and not confidential_now():
                        await self.send_answer(address, early)
        finally:
            if draft is not None:
                await draft.close()
        confidential = confidential_now()                # the turn itself may have made the chat confidential
        if sent_status and handle is not None:
            try:                                         # the steps already shown give way to the notice
                await self.edit_status(address, handle, say(withheld_notice()) if confidential else board(True))
            except Exception as exc:
                logger.debug("%s replica: final status not shown: %s", self.label, exc)
        if confidential:
            await self.send(address, say(withheld_notice()))
            return
        _, answer, attachments = self._last_exchange(conversation_id)
        if draft is not None and draft.stopped:          # Stop pressed on the phone: the PC turn stopped there
            answer = (answer.strip() + "\n\n" if answer.strip() else "") + say(msg("⏹ Stopped."))
        if early:                                        # the AppliCE is ready: said in a message of its own
            from engine.assistant.artifacts.answer_first import ready_lines
            ready = ready_lines(attachments, language)
            if ready:
                await self.send(address, "\n".join(ready))
            answer = answer.strip()[len(early):].strip() if answer.strip().startswith(early) else answer   # not twice
            if not answer:
                await self.send_cards(address, attachments)
        if answer:
            await self.deliver(address, answer, attachments)
        elif errors:
            await self.send(address, say(msg("❌ The turn on the PC ended with an error: {error}", error=errors[-1])))



def event_text(data: dict, prefix: str, language: str | None) -> str:
    """A text of a stream event in the interface language (its template and parameters when it carries them)."""
    text = str(data.get(f"{prefix}text" if not prefix else prefix.rstrip("_")) or "")
    key = data.get(f"{prefix}key")
    if key:
        try:
            return localized(msg(key, **(data.get(f"{prefix}params") or {})), language)
        except (KeyError, IndexError, ValueError):
            pass
    return text


def replica_step(name: str, arguments: Any) -> str:
    """One line of the live status: the tool and the most telling argument (path, address, query...)."""
    hint = ""
    if isinstance(arguments, dict):
        for key in ("path", "file", "url", "query", "command", "name", "title", "pattern"):
            value = arguments.get(key)
            if isinstance(value, str) and value.strip():
                hint = value.strip().splitlines()[0]
                break
    if len(hint) > 60:
        hint = hint[:57] + "…"
    return f"🔧 {name}" + (f": {hint}" if hint else "")

