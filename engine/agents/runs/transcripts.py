"""
Transcripts: where an agent reads and writes the messages of its own work.

  - PersistentTranscript  main agent: the messages end up in the chat
                          history (database) and the context is rebuilt
                          with ContextBuilder + short-term memory
  - EphemeralTranscript   sub-agents: they work in memory, the chat sees only
                          their final report and the tool events

Both apply the block policy of the context builder (the window changes only at rare
compactions) and keep the context note of a turn attached to the same user message
for good: the requests of the following steps and turns only grow at the end, so the
backend's prompt cache is reused. The system notes the agent loop sends between steps
(add_step_note) are kept the same way: appended once, after the last message, and
rendered in that place by every following request.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod

from engine.core.awareness.calendar_names import today_marker
from engine.core.awareness.time_awareness import local_now
from engine.llm.context.context_builder import WindowState, estimate_text_tokens, plan_window, restart_at, with_turn_note
from engine.agents.virtual_context import decisions, situation
from engine.llm.catalogue.model_registry import ModelInfo
from engine.core.service_views import ChatContext
from engine.storage.conversation_store.turn_snapshot import chat_messages
from engine.storage.conversation_store.views import thaw


logger = logging.getLogger(__name__)

# Tokens reserved for the conversation summary in the system prompt
SUMMARY_TOKEN_RESERVE = 600


class Transcript(ABC):
    @abstractmethod
    async def build_messages(self, system_prompt: str, model: ModelInfo, num_ctx: int | None = None,
                             reserved_tokens: int = 0, turn_start: bool = False) -> list[dict]:
        """reserved_tokens: room to leave for what is appended at the end (tool definitions, notes)."""
        ...

    def set_turn_note(self, note: str) -> None:
        """Context note of the turn: rendered after the user message of the turn, the same way at every step."""
        self._turn_note = note

    def window_state(self, model: ModelInfo) -> WindowState | None:
        """Block decisions of the window (mid-turn compaction reads and extends them); None = not available."""
        return None

    def restart_window(self, model: ModelInfo, note: str) -> bool:
        """Fresh restart (agents/fresh_restart.py): the window keeps only the latest step after `note`."""
        return False

    # add_step_note(text): system note for the model (user role) appended after the last message and kept there
    # for good. Optional: the agent loop falls back to sending a note once when a transcript does not have it.

    @abstractmethod
    def add_assistant(self, content: str, thinking: str, tool_calls: list[dict], model: str, message_id: str) -> dict:
        ...

    @abstractmethod
    def add_tool_result(self, call: dict, output: str, attachments: list[dict], ok: bool = True) -> dict:
        ...


class PersistentTranscript(Transcript):
    def __init__(self, services: ChatContext, conversation_id: str):
        self._services = services
        self._conversation_id = conversation_id
        self.conversation_summary = ""   # read by the prompt builder
        self.folded_messages = 0         # messages folded into the summary at the start of this turn (status only)
        self.pin_situation = False       # R15.1: the record of the dropped part joins the summary (situation.py)
        self.pin_decisions = False       # coding/plan turns: the decisions of the dropped part join it (decisions.py)
        self.context_cap = 0             # the turn's own limit of the history window (prefill_budget.py), 0 = none
        self._note_message_id: str | None = None   # user message the note of this turn belongs to
        # The request of the turn, fixed when the transcript is created (turn start): a message the user writes
        # while the agent works (interjection, possibly before the first request) never carries the turn note
        self._request_message_id: str | None = self._last_user_id()
        # The chat's "preserve reasoning" option (UNS-13): the earlier answers keep their reasoning (off = stripped)
        self.preserve_reasoning = False
        # A program request's own short window (runs/compact_history.py); None = the chat's window, as before
        self.compact_history = None

    def _last_user_id(self) -> str | None:
        try:
            last_user = next((m for m in reversed(chat_messages(self._services, self._conversation_id))
                              if m["role"] == "user"), None)
        except Exception as exc:                    # the note then falls back to the last user message
            logger.debug("Request of the turn not read: %s", exc)
            return None
        return last_user["id"] if last_user else None

    async def prepare_summary(self, model: ModelInfo, base_system_prompt: str, num_ctx: int | None = None,
                              reserved_tokens: int = 0) -> str:
        """
        Updates (if needed) the summary of the part of the chat outside the window.
        reserved_tokens: as in build_messages (turn note + tool definitions): the same window as the steps.
        The summary itself is not computed here (no model call before the answer): see short_term_memory.py.
        """
        history = self._history()
        pins_on = getattr(self, "pin_situation", False)          # R15.1 (off: the budget as before)
        decisions_on = getattr(self, "pin_decisions", False)     # off: the budget as before
        budget = (self._services.context_builder.history_budget(model, base_system_prompt, num_ctx,
                                                                cap=self.context_cap)
                  - SUMMARY_TOKEN_RESERVE - reserved_tokens - (situation.PIN_TOKENS if pins_on else 0))
        budget -= decisions.room(history, budget) if decisions_on else 0      # only when something is folded
        # Start of the turn: a compaction (if due) happens now, together with the update of the summary
        archive = self._archive_view(history)
        split = await self._services.context_builder.convert_and_split(
            history, model, budget, state_key=self._conversation_id, turn_start=True, archive=archive,
            **self._floor_argument(), **self.reasoning_argument())
        self._after_build(archive)
        short_term = self._services.short_term_memory
        # Messages that just left the window into the summary (before the summary adopts them): the chat runner
        # shows a short status for them, once; nothing of it reaches the model
        newly_folded = getattr(short_term, "newly_folded", None)
        self.folded_messages = newly_folded(self._conversation_id, split.dropped_stored) if newly_folded else 0
        self.conversation_summary = await short_term.summary_for(self._conversation_id, split.dropped_stored)
        if pins_on and split.dropped_stored:
            # R15.1: the dropped part's record by rules, after the lossy summary (it changes only when the cut moves)
            pins = situation.pinned(split.dropped_stored)
            self.conversation_summary = "\n\n".join(part for part in (self.conversation_summary, pins) if part)
        if decisions_on and split.dropped_stored:
            # the decisions and their reasons of the dropped part, by rules, after the summary (fixed per cut)
            kept = decisions.for_summary(self._conversation_id, split.dropped_stored)
            self.conversation_summary = "\n\n".join(part for part in (self.conversation_summary, kept) if part)
        return self.conversation_summary

    def reasoning_argument(self) -> dict:
        """{"preserve_reasoning": True} when the chat keeps the reasoning, else {} (the call as before)."""
        return {"preserve_reasoning": True} if getattr(self, "preserve_reasoning", False) else {}

    def _floor_argument(self) -> dict:
        """{"cut_floor": seq} when the chat was compacted on demand (/compact), else {} (the window as before)."""
        floor_of = getattr(self._services.short_term_memory, "compact_floor", None)
        try:
            floor = floor_of(self._conversation_id) if floor_of else 0
        except Exception as exc:                    # the floor is a help: never breaks the turn
            logger.warning("Compaction point not read: %s", exc)
            floor = 0
        return {"cut_floor": floor} if floor else {}

    async def build_messages(self, system_prompt: str, model: ModelInfo, num_ctx: int | None = None,
                             reserved_tokens: int = 0, turn_start: bool = False) -> list[dict]:
        compact = getattr(self, "compact_history", None)
        if compact is not None:
            from engine.agents.runs import compact_history
            return await compact_history.build(self, compact, system_prompt, model, num_ctx, reserved_tokens, turn_start)
        history = self._history()
        budget = self._services.context_builder.history_budget(model, system_prompt, num_ctx,
                                                               cap=self.context_cap) - reserved_tokens
        archive = self._archive_view(history)
        split = await self._services.context_builder.convert_and_split(
            history, model, budget, state_key=self._conversation_id, turn_start=turn_start, archive=archive,
            **self._floor_argument(), **self.reasoning_argument())
        self._after_build(archive)
        return [{"role": "system", "content": system_prompt}, *split.kept]

    # Virtual context (engine/agents/virtual_context): archive handles, session index, automatic recall

    def _virtual_context(self):
        from engine.agents import virtual_context
        try:
            return virtual_context.of(self._services)
        except Exception as exc:                    # the archive must never break a turn
            logger.warning("Virtual context not available: %s", exc)
            return None

    def _archive_view(self, history: list[dict]):
        vc = self._virtual_context()
        return vc.view(self._conversation_id, history) if vc is not None else None

    def _after_build(self, archive) -> None:
        if archive is not None and archive.added:
            vc = self._virtual_context()
            if vc is not None:
                vc.schedule_embeddings(self._conversation_id)

    def recall_snapshot(self, model: ModelInfo) -> tuple[str, str] | None:
        """
        (text of the current window, latest user request) for the automatic recall, rendered with the sticky
        decisions of the window (nothing is decided here). None without a virtual context.
        """
        from engine.llm.context.context_builder import render_window

        vc = self._virtual_context()
        if vc is None:
            return None
        history = self._history()
        state = self._services.context_builder.window_state(self._conversation_id, model.name)
        pairs = [(stored, {"role": stored["role"], "content": with_turn_note(stored.get("content") or "", "")})
                 for stored in history if stored.get("content") or stored.get("tool_calls")]
        # Masked outputs count as absent: the window shows only their handle, not what they said
        rendered = [(s, m) for s, m in render_window(pairs, state)
                    if not (s["role"] == "tool" and m["content"] != (s.get("content") or ""))]
        parts = [state.task_state] if state.cut_seq else []
        parts += [m["content"] for s, m in rendered if s["seq"] >= state.cut_seq]
        parts += [s.get("turn_note") or "" for s, _ in rendered if s["seq"] >= state.cut_seq and s["seq"] > state.note_frontier]
        last_user = next((s.get("content") or "" for s in reversed(history)
                          if s["role"] == "user" and not s.get("step_note")), "")
        return "\n".join(p for p in parts if p), last_user

    def window_state(self, model: ModelInfo) -> WindowState | None:
        compact = getattr(self, "compact_history", None)
        if compact is not None:
            return compact.state                    # the turn's own window: mid-turn trims work on it
        return self._services.context_builder.window_state(self._conversation_id, model.name)

    def calendar_in_window(self, model: ModelInfo, language: str) -> bool:
        """An earlier turn note the model still sees has today's Calendar line (one per day per chat: a line of ~60
        tokens in every note cost 123 tokens in the median request, up to 308; a past note cannot lose it without
        breaking the prefix, so the newest note alone is no option)."""
        state = self.window_state(model)
        if state is None or not state.initialized:
            return False
        marker = today_marker(local_now(), language)
        latest = self._request_message_id
        return any(marker in (stored.get("turn_note") or "") for stored in self._history()
                   if stored["role"] == "user" and stored["id"] != latest
                   and stored["seq"] >= state.cut_seq and stored["seq"] > state.note_frontier)

    def restart_window(self, model: ModelInfo, note: str) -> bool:
        state = self.window_state(model)
        if state is None:
            return False
        seq = next((stored["seq"] for stored in reversed(self._history())
                    if stored["role"] == "assistant" and not stored.get("step_note")), None)
        return restart_at(state, seq, note)

    def set_turn_note(self, note: str) -> None:
        """
        The note is saved with the user message of the turn (the last one when the turn starts): in the
        following turns that message is rendered exactly as it was sent, so their prefix stays the same.
        """
        if not note:
            return
        if self._note_message_id is None:
            message_id = getattr(self, "_request_message_id", None) or self._last_user_id()
            if message_id is None:
                return
            self._note_message_id = message_id
            try:                                    # regenerate / resume: notes of an earlier run of this turn
                clear_step_notes(self._services.database, self._conversation_id, message_id)
            except Exception as exc:
                logger.warning("Old step notes not cleared: %s", exc)
        if getattr(self, "_turn_note", None) == note:
            return
        self._turn_note = note
        try:
            save_turn_note(self._services.database, self._conversation_id, self._note_message_id, note)
        except Exception as exc:                    # e.g. the message was deleted meanwhile: only the cache suffers
            logger.warning("Turn note not saved: %s", exc)

    def add_step_note(self, text: str) -> None:
        """
        Saved after the last visible message of the chat (the request of the turn, a tool result...):
        every following build renders it right there, exactly as it was sent.
        """
        history = self._last_messages()
        if not history:
            return
        try:
            save_step_note(self._services.database, self._conversation_id, history[-1]["id"], text)
        except Exception as exc:                    # only the prompt cache suffers
            logger.warning("Step note not saved: %s", exc)

    def add_step_note_before_request(self, text: str) -> bool:
        """
        A note saved right BEFORE the person's message that starts the turn (after the message before it), so the
        request still ends with what they asked: at the turn's first request that message is new anyway, so the
        cached prefix is the same. False when the chat ends with no user message to put it before.
        """
        history = self._last_messages()
        if len(history) < 2 or history[-1].get("role") != "user":
            return False
        try:
            save_step_note(self._services.database, self._conversation_id, history[-2]["id"], text)
            return True
        except Exception as exc:                    # only the prompt cache suffers
            logger.warning("Step note not saved: %s", exc)
            return False

    def _last_messages(self) -> list[dict]:
        """The chat's last two visible messages ({id, role}): a step note needs no copy of the whole chat (review
        2026-10-28: list_messages copied all 550 messages, once per note)."""
        conversations = self._services.conversations
        last = getattr(conversations, "last_messages", None)
        return last(self._conversation_id, 2) if last is not None else conversations.list_messages(self._conversation_id)[-2:]

    def drop_step_notes(self, prefix: str) -> int:
        """
        Notes of one turn that must not stay in the chat (a self-claim correction QUOTES the false sentence: kept, the
        next turns copied it word for word, live 2026-10-27): deleted once the turn's answer is delivered. Only the
        tail of the cached prefix changes. 0 when none (or on a failure).
        """
        try:
            return drop_step_notes(self._services.database, self._conversation_id, prefix)
        except Exception as exc:
            logger.warning("Step notes not dropped: %s", exc)
            return 0

    def _history(self) -> list[dict]:
        # The turn's frozen snapshot; a message with attachments as its own changeable copy: the context builder saves
        # an image's description on the attachment it converts (read by the summary of the messages left out)
        history = [thaw(stored) if stored.get("attachments") else stored
                   for stored in chat_messages(self._services, self._conversation_id)]
        notes = load_turn_notes(self._services.database, self._conversation_id)
        if notes:
            history = [{**stored, "turn_note": notes[stored["id"]]} if stored["role"] == "user" and stored["id"] in notes
                       else stored for stored in history]
        step_notes = load_step_notes(self._services.database, self._conversation_id)
        if not step_notes:
            return history
        merged: list[dict] = []
        for stored in history:
            merged.append(stored)
            for index, (note_id, text) in enumerate(step_notes.get(stored["id"], ())):
                # Right after the message it followed (fractional seq: never a cut point, never summarized)
                merged.append({"id": f"step-note-{note_id}", "seq": stored["seq"] + (index + 1) / 1000,
                               "conversation_id": self._conversation_id, "role": "user", "content": text,
                               "tool_calls": [], "attachments": [], "created_at": None, "step_note": True})
        return merged

    def add_assistant(self, content, thinking, tool_calls, model, message_id) -> dict:
        return self._services.conversations.add_message(
            self._conversation_id, "assistant", content, thinking=thinking, tool_calls=tool_calls,
            model=model, message_id=message_id,
        )

    def drop_last_assistant(self, message_id: str) -> bool:
        """The chat's last message, when it is this assistant message, is removed (self_review.reviewed_reply)."""
        conversations = self._services.conversations
        messages = conversations.list_messages(self._conversation_id)
        if not messages or messages[-1]["id"] != message_id or messages[-1]["role"] != "assistant":
            return False
        return conversations.delete_messages_from(self._conversation_id, message_id) is not None

    def add_tool_result(self, call, output, attachments, ok=True) -> dict:
        return self._services.conversations.add_message(
            self._conversation_id, "tool", output, tool_call_id=call["id"], tool_name=call["name"],
            tool_ok=ok, attachments=attachments,
        )


class EphemeralTranscript(Transcript):
    def __init__(self, task: str, context_tokens: int):
        self._task = task
        self._messages: list[dict] = []
        self._context_tokens = context_tokens
        self._turn_note = ""
        self._window = WindowState()               # block decisions (same policy as the main agent)
        self._last_thinking = ""                   # the latest step's reasoning (only the agents map reads it)

    async def build_messages(self, system_prompt: str, model: ModelInfo, num_ctx: int | None = None,
                             reserved_tokens: int = 0, turn_start: bool = False) -> list[dict]:
        window = num_ctx or self._context_tokens       # the context the request is sent with (see history_budget)
        task = with_turn_note(self._task, self._turn_note)        # the note always goes with the task
        budget = int(window * 0.7) - estimate_text_tokens(system_prompt) - estimate_text_tokens(task) - reserved_tokens
        pairs = [({"seq": index + 1, **message}, message) for index, message in enumerate(self._messages)]
        kept = plan_window(pairs, budget, self._window, turn_start=turn_start)
        return [{"role": "system", "content": system_prompt}, {"role": "user", "content": task}, *[m for _, m in kept]]

    def window_state(self, model: ModelInfo) -> WindowState | None:
        return self._window

    def restart_window(self, model: ModelInfo, note: str) -> bool:
        last = next((index for index in range(len(self._messages) - 1, -1, -1)
                     if self._messages[index]["role"] == "assistant"), None)
        return restart_at(self._window, last + 1 if last is not None else None, note)

    def add_assistant(self, content, thinking, tool_calls, model, message_id) -> dict:
        message = {"role": "assistant", "content": content}
        if tool_calls:
            message["tool_calls"] = [{"function": {"name": c["name"], "arguments": c["arguments"]}} for c in tool_calls]
        self._messages.append(message)
        self._last_thinking = str(thinking or "")
        return {"id": message_id, "role": "assistant", "content": content, "tool_calls": tool_calls}

    def last_assistant(self) -> tuple[str, str]:
        """(words, reasoning) of the agent's latest step, for the agents map (engine/agents/runs/agent_board.py)."""
        last = next((m for m in reversed(self._messages) if m["role"] == "assistant"), None)
        return (str(last.get("content") or ""), self._last_thinking) if last is not None else ("", "")

    def drop_last_assistant(self, message_id: str) -> bool:
        if self._messages and self._messages[-1]["role"] == "assistant" and not self._messages[-1].get("tool_calls"):
            self._messages.pop()
            return True
        return False

    def add_tool_result(self, call, output, attachments, ok=True) -> dict:
        message = {"role": "tool", "content": output, "tool_name": call["name"]}
        # The pictures the tool showed this agent's model (read_file of an image): a small saved copy, read once here
        from engine.llm.context.context_builder.attachments import encode_image

        images = [encode_image(att["path"]) for att in attachments or []
                  if att.get("kind") == "model_image" and att.get("path")]
        if any(images):
            message["images"] = [image for image in images if image]
        self._messages.append(message)
        return message

    def add_step_note(self, text: str) -> None:
        self._messages.append({"role": "user", "content": text})

    def tool_outputs(self) -> list[str]:
        """The texts the run's tools returned (a domain agent's report check compares its report with them)."""
        return [str(m.get("content") or "") for m in self._messages if m.get("role") == "tool"]

    def add_user_note(self, text: str) -> None:
        """User message that arrived while the specialist was working."""
        self._messages.append({"role": "user", "content": f"[The user has just written, take it into account] {text}"})

    def add_inbox_note(self, note: str) -> None:
        """A message from the main conversation, already marked (engine/agents/delegation/inbox.py)."""
        self._messages.append({"role": "user", "content": note})


# --------------------------------------------------------------------------- #
# Turn notes saved with their user message
# --------------------------------------------------------------------------- #

def save_turn_note(database, conversation_id: str, message_id: str, note: str) -> None:
    from engine.core.ids import utc_now_iso

    with database.transaction() as conn:
        conn.execute(
            """INSERT INTO turn_notes (message_id, conversation_id, note, created_at) VALUES (?, ?, ?, ?)
               ON CONFLICT(message_id) DO UPDATE SET note = excluded.note""",
            (message_id, conversation_id, note, utc_now_iso()),
        )


def load_turn_notes(database, conversation_id: str) -> dict[str, str]:
    rows = database.query("SELECT message_id, note FROM turn_notes WHERE conversation_id = ?", (conversation_id,))
    return {row["message_id"]: row["note"] for row in rows}


# --------------------------------------------------------------------------- #
# Step notes saved after the message they followed
# --------------------------------------------------------------------------- #

def save_step_note(database, conversation_id: str, after_message_id: str, note: str) -> None:
    from engine.core.ids import utc_now_iso

    with database.transaction() as conn:
        conn.execute("INSERT INTO step_notes (conversation_id, after_message_id, note, created_at) VALUES (?, ?, ?, ?)",
                     (conversation_id, after_message_id, note, utc_now_iso()))


def load_step_notes(database, conversation_id: str) -> dict[str, list[tuple[int, str]]]:
    """{message id: [(note id, note), ...] in the order they were sent}."""
    rows = database.query("SELECT id, after_message_id, note FROM step_notes WHERE conversation_id = ? ORDER BY id",
                          (conversation_id,))
    notes: dict[str, list[tuple[int, str]]] = {}
    for row in rows:
        notes.setdefault(row["after_message_id"], []).append((row["id"], row["note"]))
    return notes


def drop_step_notes(database, conversation_id: str, prefix: str) -> int:
    """The chat's step notes that start with `prefix` deleted (how many)."""
    with database.transaction() as conn:
        cursor = conn.execute("DELETE FROM step_notes WHERE conversation_id = ? AND substr(note, 1, ?) = ?",
                              (conversation_id, len(prefix), prefix))
        return int(cursor.rowcount or 0)


def clear_step_notes(database, conversation_id: str, after_message_id: str) -> None:
    with database.transaction() as conn:
        conn.execute("DELETE FROM step_notes WHERE conversation_id = ? AND after_message_id = ?",
                     (conversation_id, after_message_id))

