"""
Public API of the chat runner: validation, streaming of a turn and its live state.

The turn runs in its own task and its events go to a TurnBroadcast: the listener can disconnect and reconnect
(resume_stream). Here also the shared queue of the turns (server.max_parallel_turns), the messages written
while the agent works (delivered at the safe points of the loop), stop, shutdown and the "Answer ready"
notification of a turn nobody was watching.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import AsyncIterator

from engine.agents.chat.request import ChatAccessError, ChatTurnRequest
from engine.agents.runs.turn_broadcast import TurnBroadcast
from engine.core import log_context, stream_events
from engine.core.i18n import msg
from engine.core.ids import is_valid_id
from engine.storage import temporary_chat
from engine.storage.conversation_store.turn_snapshot import chat_messages

logger = logging.getLogger(__name__)

PRIVATE_ACTIVITY = ("label", "detail", "think", "turn", "heartbeat")   # never in live_turns (text, or not live)


class TurnStreamingMixin:
    """Public API and live state of the turns (mixin of ChatRunner: the state is set in its __init__)."""

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    def validate(self, request: ChatTurnRequest) -> None:
        """Checks to do BEFORE opening the stream (so the API can answer with an HTTP error)."""
        if request.conversation_id:
            if not is_valid_id(request.conversation_id):
                raise ChatAccessError(msg("Conversation not found"))
            conversation = self._services.conversations.get_conversation(request.conversation_id)
            if conversation and not self._services.conversations.belongs_to(conversation, request.user_id):
                raise ChatAccessError(msg("Conversation not found"))
            if self.is_busy(request.conversation_id):
                raise ChatAccessError(msg("CarlEgid is already answering in this chat"), status_code=409)
        if request.restricted:
            limit = self._services.settings.server.max_turns_per_user
            running = sum(1 for cid, uid in self._turn_users.items() if uid == request.user_id and self.is_busy(cid))
            if running >= limit:
                raise ChatAccessError(msg("You already have {count} answers in progress: wait for them to finish",
                                          count=running), status_code=429)
        from engine.security.auth.quotas import seconds_to_reset, turn_refusal
        refused = turn_refusal(self._services, request.user_id)      # PC-4.4: the account's daily quota (off: free)
        if refused:
            raise ChatAccessError(refused, status_code=429, headers={"Retry-After": str(seconds_to_reset())})

    async def stream_turn(self, request: ChatTurnRequest, detach_on_disconnect: bool = True) -> AsyncIterator[str]:
        """
        Runs the turn and yields the SSE events to send to the interface.
        The turn lives on its own: if the listener disconnects (page closed) the work continues and it is possible
        to reconnect with resume_stream. With detach_on_disconnect=False (API client) the disconnection stops the turn.
        """
        try:
            self.validate(request)        # repeated: another request may have arrived in the meantime
        except ChatAccessError as exc:
            yield stream_events.error(exc.message).to_sse()
            yield stream_events.done().to_sse()
            return
        request = self.journal.prepare_resume(request)     # "Continue" after an interrupted turn
        conversation = self._prepare_conversation(request)
        conversation_id = conversation["id"]
        broadcast = TurnBroadcast(conversation_id, request.user_id)
        queue = broadcast.subscribe()
        await broadcast.emit(stream_events.StreamEvent("conversation", {"conversation": conversation}))

        emit = self.attention.wrap(conversation_id, request, broadcast, self.journal.wrap(conversation_id, broadcast.emit))
        turn = self._run_turn(request, conversation, emit)    # attention: a permission or a question is told outside
        task = asyncio.create_task(log_context.bound(turn, turn_id=log_context.new_turn_id(),
                                                     conversation_id=conversation_id))   # its log lines carry both
        self._active[conversation_id] = task
        self._broadcasts[conversation_id] = broadcast
        self._turn_users[conversation_id] = request.user_id
        task.add_done_callback(lambda finished: self._turn_finished(conversation_id, finished, broadcast, request))
        channels = getattr(self._services, "channels", None)
        if channels is not None:
            try:
                channels.turn_started(conversation_id, request, broadcast)   # live replica on the remote control
            except Exception as exc:
                logger.warning("Channel replica not started: %s", exc)
        try:
            async for sse in self._listen(queue):
                yield sse
        finally:
            broadcast.unsubscribe(queue)
            if not detach_on_disconnect and not task.done():
                task.cancel()

    async def resume_stream(self, conversation_id: str) -> AsyncIterator[str]:
        """Reconnection to a turn in progress: first the turn so far (compact), then the live events."""
        broadcast = self._broadcasts.get(conversation_id)
        if not broadcast or broadcast.finished:
            yield stream_events.done().to_sse()
            return
        queue = broadcast.subscribe(replay=True)
        try:
            async for sse in self._listen(queue):
                yield sse
        finally:
            broadcast.unsubscribe(queue)

    @staticmethod
    async def _listen(queue: asyncio.Queue) -> AsyncIterator[str]:
        while True:
            event = await queue.get()
            if event is None:
                break
            yield event.to_sse()

    def _turn_finished(self, conversation_id: str, task: asyncio.Task, broadcast: TurnBroadcast, request: ChatTurnRequest) -> None:
        """End of the turn (even without listeners): closes the broadcast and frees the state of the chat."""
        nobody_listening = broadcast.subscriber_count == 0
        broadcast.finish()
        if self._shutting_down:
            self.journal.mark_interrupted(conversation_id)       # engine stopping: resumable at the next start
        else:
            self.journal.end(conversation_id, owner=request)     # normal end, stop by the user or error
        self._remember_speeds(conversation_id, broadcast)
        if self._active.get(conversation_id) is task:       # do not touch a later turn that has already started
            self._active.pop(conversation_id, None)
            self._broadcasts.pop(conversation_id, None)
            self._turn_users.pop(conversation_id, None)
            self._keep_unread(conversation_id, self._inboxes.pop(conversation_id, None) or [])
            self._interjections_closed.discard(conversation_id)
            self._turn_updates.pop(conversation_id, None)
            self._turn_models.pop(conversation_id, None)
            self.links.turn_finished(conversation_id)       # messages from other chats that arrived too late for it
            self.background_wake.turn_finished(conversation_id)   # background tasks no step note took wake it
            from engine.storage.camera_frames import compact_after_turn
            compact_after_turn(self._services, conversation_id)   # camera mode: used frames shrink to thumbnails
        interrupted = task in self._interrupted_turns
        self._interrupted_turns.discard(task)
        channels = getattr(self._services, "channels", None)
        if channels is not None and not task.cancelled() and not interrupted:
            try:
                channels.turn_finished(conversation_id, request)    # PC turn in a chat bound to a channel: mirrored
            except Exception as exc:
                logger.warning("Channel mirroring not started: %s", exc)
        if nobody_listening and not task.cancelled() and not interrupted and not request.temporary \
                and not temporary_chat.is_temporary(conversation_id):      # a temporary chat's answer: no notification kept
            self._notify_finished(conversation_id, request.user_id)

    def _notify_finished(self, conversation_id: str, user_id: str | None) -> None:
        """The answer arrived while nobody was watching: notification (bell and, if enabled, push notifications)."""
        scheduler = self._services.scheduler
        conversation = self._services.conversations.get_conversation(conversation_id)
        if not scheduler or not conversation:
            return
        messages = chat_messages(self._services, conversation_id)
        last = next((m for m in reversed(messages) if m["role"] == "assistant" and m.get("content")), None)
        try:
            scheduler.tasks.notify(user_id, msg("✅ Answer ready: {title}", title=conversation["title"]),
                                   (last["content"] if last else "")[:300], conversation_id)
        except Exception as exc:
            logger.warning("End-of-turn notification not saved: %s", exc)

    def _remember_speeds(self, conversation_id: str, broadcast: TurnBroadcast) -> None:
        """A finished turn's speeds for `carlegid monitor` (memory only: model, time, tokens, never a text)."""
        tracker, recent = broadcast.activity, getattr(self, "recent_turns", None)
        if recent is None or not tracker.final:
            return
        final = tracker.final
        recent.append({"ended_at": time.time(), "model": self._turn_models.get(conversation_id) or tracker.model,
                       "elapsed_s": final.get("elapsed_s"), "output_tokens": final.get("output_tokens"),
                       "steps": final.get("steps"), **tracker.speeds()})

    def live_turns(self) -> list[dict]:
        """The turns running now as `carlegid monitor` shows them (memory only, never a text): the chat's id prefix,
        the model, waiting for a turn slot or (the seconds) for the model, and the activity tracker's phase, tokens and
        speeds once the loop runs (its label, detail and thinking reason left out: they can quote a tool's arguments, another account's)."""
        rows = []
        queue = getattr(getattr(self, "_services", None), "model_queue", None)
        queued = queue.waited() if queue is not None else {}
        for conversation_id, task in list(self._active.items()):
            if task.done():
                continue
            broadcast = self._broadcasts.get(conversation_id)
            tracker = broadcast.activity if broadcast is not None else None
            row = {"conversation": conversation_id[:8], "waiting_slot": conversation_id in self._slot_waiting,
                   "model": self._turn_models.get(conversation_id) or (tracker.model if tracker is not None else "")}
            if conversation_id in queued:
                row["waiting_model_s"] = queued[conversation_id]
            if tracker is not None and tracker.active:
                live = {key: value for key, value in tracker.live().items() if key not in PRIVATE_ACTIVITY}
                row.update(live, model=row["model"] or tracker.model)
            rows.append(row)
        return rows

    def turn_broadcast(self, conversation_id: str) -> TurnBroadcast | None:
        """The broadcast of the chat's running turn (its activity, sub-agents and open permission requests: the
        agents board, engine/agents/chat/agent_sessions.py), None when no turn runs."""
        broadcast = self._broadcasts.get(conversation_id)
        return broadcast if broadcast is not None and self.is_busy(conversation_id) else None

    def running_turns(self) -> list[tuple[str, str | None, asyncio.Task]]:
        """(chat, its turn's user, the turn's task) of every turn running now ("Stop everything of mine",
        engine/agents/runs/stop_everything.py: it stops the turns of the user's scheduled jobs and background wakes)."""
        return [(cid, self._turn_users.get(cid), task) for cid, task in list(self._active.items()) if not task.done()]

    def active_conversations(self, user_id: str | None = None, all_users: bool = True) -> list[str]:
        """Chats with a turn in progress (of everybody, or only of the given user)."""
        return [cid for cid, task in self._active.items()
                if not task.done() and (all_users or self._turn_users.get(cid) == user_id)]

    def _keep_unread(self, conversation_id: str, pending: list[dict]) -> None:
        """Messages accepted while the turn ran that no safe point took in (the turn ended by a final gate, ask_user,
        the step limit...): stored as the person's messages, never lost (review 2026-10-29)."""
        for item in pending:
            try:
                attachments = self._owned_attachments(item["attachment_ids"], conversation_id) + (item.get("cards") or [])
                text = item["text"] if item.get("framed") else f"[Message sent while you were working] {item['text']}"
                self._services.conversations.add_message(conversation_id, "user", text, attachments=attachments)
            except Exception as exc:                 # the turn's end never fails for it
                logger.warning("A message sent during the turn could not be kept: %s", exc)

    def is_busy(self, conversation_id: str) -> bool:
        task = self._active.get(conversation_id)
        return bool(task and not task.done())

    def interject(self, conversation_id: str, text: str, attachment_ids: list[str] | None = None) -> bool:
        """
        Queues a message written by the user while the agent is working.
        It will be inserted into the conversation at the next safe point of the loop.
        Returns False if there is no active turn, or when the loop of the turn has finished (end-of-turn checks,
        best-of-N...: no safe point would take it in): it must be sent as a normal message after the turn.
        """
        if not self.is_busy(conversation_id) or conversation_id in self._interjections_closed:
            return False
        self._inboxes.setdefault(conversation_id, []).append({"text": text, "attachment_ids": attachment_ids or []})
        self._turn_updates.setdefault(conversation_id, []).append(text)
        from engine.agents.away.turn import user_wrote
        user_wrote(self._services, conversation_id, self._turn_users.get(conversation_id), text)   # SG-9: away / back
        return True

    def withdraw(self, conversation_id: str, text: str) -> bool:
        """
        A queued message taken back before any safe point read it (the bin and "send now" next
        to a queued message, as in Codex). True when it was still waiting; False when it was read already (or none).
        """
        inbox = self._inboxes.get(conversation_id) or []
        found = next((item for item in inbox if not item.get("framed") and item.get("text") == text), None)
        if found is None:
            return False
        inbox.remove(found)
        updates = self._turn_updates.get(conversation_id) or []
        if text in updates:
            updates.remove(text)
        return True

    def deliver_from_chat(self, conversation_id: str, framed_text: str, card: dict) -> bool:
        """
        A message from another chat (engine/agents/chat/chat_links.py) for a chat whose turn is running: taken in at the
        next safe point like an interjection, but already framed as data from another chat and carrying its card.
        It is not a user update (the specialists never read it as the user's words). False as for interject().
        """
        if not self.is_busy(conversation_id) or conversation_id in self._interjections_closed:
            return False
        self._inboxes.setdefault(conversation_id, []).append(
            {"text": framed_text, "attachment_ids": [], "framed": True, "cards": [card]})
        return True

    def chat_state(self, conversation_id: str) -> str:
        """running | queued (waiting for a turn slot or for the model) | idle: shown in the list of the open chats."""
        if not self.is_busy(conversation_id):
            return "idle"
        queue = getattr(self._services, "model_queue", None)
        if conversation_id in self._slot_waiting or (queue is not None and conversation_id in queue.queued_chats()):
            return "queued"
        return "running"

    def _make_safe_point_hook(self, conversation_id: str, emit):
        """Creates the function that the agentic loop calls at the safe points."""
        runner = self

        class DeliverPendingMessages:
            """The safe-point hook; the loop also tells it when a run starts and ends (interjections open/closed)."""

            user_delivered = 0                       # the person's own messages taken in at the last safe point
            rule_notes: list = []                    # the notes of the rules they stated (saved already)
            taken: tuple = ()                        # every message of the person taken in during this turn
            person_heard = None                      # a hook for a message taken in mid-turn (nothing sets it now)

            async def __call__(self) -> bool:
                pending = runner._inboxes.pop(conversation_id, [])
                self.user_delivered = sum(1 for item in pending if not item.get("framed"))
                for item in pending:
                    attachments = runner._owned_attachments(item["attachment_ids"], conversation_id)
                    attachments += item.get("cards") or []
                    text = item["text"] if item.get("framed") else f"[Message sent while you were working] {item['text']}"
                    message = runner._services.conversations.add_message(conversation_id, "user", text,
                                                                         attachments=attachments)
                    await emit(stream_events.StreamEvent("user_interjection", {"message": message}))
                self.rule_notes = []                     # a rule in them is saved now (post_turn.py), as at turn start
                for item in pending:
                    if not item.get("framed") and hasattr(runner, "_rule_note_for_interjection"):
                        note = await runner._rule_note_for_interjection(conversation_id, item["text"], emit)
                        if note:
                            self.rule_notes.append(note)
                    if not item.get("framed"):
                        self.taken = (*self.taken, item["text"])
                        note = await self.person_heard(item["text"]) if self.person_heard is not None else ""
                        if note:                     # the hook's note, kept with the rule notes
                            self.rule_notes.append(note)
                return bool(pending)

            def loop_started(self) -> None:
                runner._interjections_closed.discard(conversation_id)

            def loop_finished(self) -> None:
                # No safe point follows unless a fix round runs the loop again: interject() answers queued=False
                runner._interjections_closed.add(conversation_id)

        return DeliverPendingMessages()

    async def stop_and_wait(self, conversation_id: str, timeout_s: float = 10) -> None:
        """Stops the turn of the chat and waits until it has finished writing."""
        task = self._active.get(conversation_id)
        if self.stop(conversation_id) and task:
            await asyncio.wait({task}, timeout=timeout_s)

    async def shutdown(self) -> None:
        """At shutdown: stops the active turns and the background activities before closing the database."""
        self._shutting_down = True                   # the turns cut here are "interrupted", not stopped by the user
        self.background_wake.cancel()                 # no background wake starts a turn now
        self.background_agents.cancel()               # background sub-agent runs stop (nothing reported)
        tasks = [t for t in self._active.values() if not t.done()] + list(self._background)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=10)
        for conversation_id in self.journal.live_conversations():
            self.journal.mark_interrupted(conversation_id)

    def stop(self, conversation_id: str) -> bool:
        task = self._active.get(conversation_id)
        self._services.permissions.cancel_conversation(conversation_id)
        if task and not task.done():
            if not task.cancelling():                 # a second Stop never cancels the stopping turn's own cleanup
                task.cancel()
            return True
        return False

    async def _wait_for_turn_slot(self, emit, conversation_id: str | None = None) -> None:
        """Queue shared by all the users: beyond the limit everyone waits for their turn (FIFO: asyncio.Semaphore)."""
        if self._turn_slots.locked():
            await emit(stream_events.status(msg("In the queue: CarlEgid is answering other people, it will be your turn shortly")))
        if conversation_id:
            self._slot_waiting.add(conversation_id)       # "waiting for the model" in the list of the open chats
        try:
            await self._turn_slots.acquire()
        finally:
            if conversation_id:
                self._slot_waiting.discard(conversation_id)

    async def _wait_for_model(self, model_name: str, request: ChatTurnRequest, emit, recorder=None,
                              conversation_id: str | None = None, alone: bool = False):
        """
        Two users on two models that cannot stay loaded together (engine/llm/catalogue/model_queue.py): this turn waits with a
        visible "queued" status instead of making the GPU swap the models at every step. Returns the ticket to
        release at the end of the turn (None: nothing waited for, nothing to release). With
        server.model_queue_scope: chats the chats of one person queue the same way (and on a busy model). alone: only
        when no other turn runs on the model (a light turn too large for a parallel slot: beside_lane.leave_slot).
        """
        from engine.llm.catalogue.model_queue import SCOPE_CHATS, queue_for, queue_scope

        started = time.monotonic()
        queued: list[str] = []
        per_chat = queue_scope(self._services.settings) == SCOPE_CHATS

        async def on_queued(blocking: str, position: int) -> None:
            queued.append(blocking)
            if (per_chat or alone) and blocking == model_name:
                text = msg("Waiting for the model (position {position}): {model} is answering another chat. This "
                           "answer starts as soon as it is free.", position=position, model=model_name)
            elif per_chat:
                text = msg("Waiting for the model (position {position}): another chat is using {other}, which cannot "
                           "stay loaded together with {model} on this computer. This answer starts as soon as it "
                           "finishes, without reloading the models at every step.", position=position,
                           other=blocking or "another model", model=model_name)
            else:
                text = msg(
                    "Queued (position {position}): another person's answer is using {other}, which cannot stay loaded "
                    "together with {model} on this computer. Your answer starts as soon as it finishes, without "
                    "reloading the models at every step.", position=position, other=blocking or "another model",
                    model=model_name)
            await emit(stream_events.status(text))

        ticket = await queue_for(self._services).acquire(model_name, request.user_id, on_queued,
                                                         conversation_id=conversation_id, alone=alone)
        if queued and recorder is not None:
            recorder.decision("model_queue", f"queued behind {queued[0] or 'earlier turns'}",
                              waited_s=round(time.monotonic() - started, 1), model=model_name)
        return ticket

    async def _release_model(self, ticket) -> None:
        if ticket is None:
            return
        from engine.llm.catalogue.model_queue import queue_for
        try:
            await queue_for(self._services).release(ticket)
        except Exception as exc:                          # never blocks the end of the turn
            logger.warning("Model queue not released: %s", exc)

    def _mark_turn_start(self, conversation_id: str) -> None:
        """Remembers where the output of the turn starts: whoever reconnects redraws the chat up to here, then follows the turn."""
        broadcast = self._broadcasts.get(conversation_id)
        messages = chat_messages(self._services, conversation_id)
        if broadcast and messages:
            broadcast.start_seq = messages[-1]["seq"]
