"""
Short-term memory.

It coincides with the current conversation: recent messages are sent to the
model in full, while those that no longer fit in the context window are
condensed into a PROGRESSIVE SUMMARY saved in the database.

The summary is incremental: when more messages leave the window, the model
updates the previous summary with the new parts only, without re-reading
the whole history. This way even very long chats stay coherent.

The summary is never computed on the path of the answer: before the turn the
stored summary is used as it is (current_summary), after the turn the chat runner
updates it in the background (summary_for). It changes only when the history is
trimmed (the cut point of the window moves), i.e. rarely: the system prompt stays
identical between turns and Ollama can reuse its cached prefix.

When messages leave the window at the start of a turn the chat shows a short status
("Older messages folded into the summary", newly_folded): once per fold, never sent to the model.
"/compact" (compact) folds the conversation on demand: the chat's main model summarises it up to
the last request, and the window of the next turns starts there (the compaction point is saved
with the summary). The stored messages are never changed or deleted.

The summary is written by a model and can LOSE a key fact (seen in a very long test chat: a date and a place told at
its start). With virtual_context.situation_model on (off by default), the chat's transcript adds
after it the record of the same dropped part kept by rules (engine/agents/virtual_context/situation.py); nothing here
changes. A coding or plan turn likewise adds the decisions of the dropped part and their reasons, kept by rules
(engine/agents/virtual_context/decisions.py, agent.compaction_decisions). It can also INVENT one (four files that never existed, live 2026-10-31): what the model writes is checked
against its source before it is kept, and what is stored is checked once when first read
(engine/memory/summary_check.py). That first reading is remembered per stored text, so a summary still changes only
when it is rewritten: a file deleted between two turns cannot change the system prompt.

A summary request byte-identical to one already sent (same model, options and prompt: the same previous summary and the
same folded messages) is not sent again: the model's reply is reused and checked again as a fresh one would be (PERF-1).
Measured offline (2026-12-21): two updates of the same long chat ran side by side, the one after a turn starting while
the one before it was still folding, and asked the model every chunk twice; an identical request still in flight is
waited for. The on-demand compaction and the API compactor always ask the model (a retry of theirs is meant).

The updates after a turn run one at a time per chat (serial_update, engine/memory/summary_updates.py; PERF-1b): the next
turn's waits for the one still folding, and a newer one supersedes one still waiting.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections import OrderedDict

from engine.core.ids import utc_now_iso
from engine.llm.context.call_context import input_room
from engine.llm.context.context_builder import clip_to_tokens, estimate_text_tokens, stored_message_as_text
from engine.llm.backends.ollama_client import OllamaClient
from engine.llm.backends.think_tags import CLOSE as CLOSE_TAG, OPEN as OPEN_TAG
from engine.llm.residency.side_calls import SideCallYielded
from engine.memory.summary_check import checked_summary, source_of
from engine.storage.database import Database

logger = logging.getLogger(__name__)

# Maximum size of new text summarised in a single call
SUMMARY_CHUNK_CHARS = 14000
# Characters of one message given to the summary
MESSAGE_CHARS = 4000
# Answer room of a summary call (at most 300 words) and the room kept for the summary growing between chunks
SUMMARY_REPLY_TOKENS = 1024
SUMMARY_GROWTH_TOKENS = 600
# Below this much room for new messages in the loaded context, the call gets a larger context instead (one reload)
MIN_SUMMARY_INPUT_TOKENS = 512
# Chats whose fold notice is tracked in memory (the oldest are forgotten: at worst one notice is shown again)
MAX_TRACKED_CHATS = 512
# Model replies to summary requests kept for an identical request (at most ~1024 tokens each: some 256 KB in all; one
# fold of a 900-message chat is about 25 requests)
MAX_REUSED_REPLIES = 64


class CompactionFailed(RuntimeError):
    """The on-demand compaction got no summary from the model (nothing was saved)."""

SUMMARY_PROMPT = """You are the memory module of an assistant. Update the SUMMARY of a conversation.
Keep: the user's goals, decisions taken, important facts, files produced (with paths),
open problems, stated preferences. Write in the user's language (the language of the conversation),
in concise bullet points, at most 300 words.
Answer ONLY with the updated summary.

PREVIOUS SUMMARY:
{previous}

NEW MESSAGES TO INTEGRATE:
{new_messages}"""


def without_reasoning(summary: str) -> str:
    """
    The summary without the model's reasoning. With think off some models (lfm2.5:8b, live 2026-10-30) still write it
    in the answer, sometimes with only the closing tag: 3 194 characters of it reached every turn's system prompt,
    with invented facts ("ho dormito 8 ore") that the model then took for the conversation's. The text is what follows
    the last closing tag; saved summaries are cleaned when read too.
    """
    text = str(summary or "")
    if CLOSE_TAG in text:
        text = text.rsplit(CLOSE_TAG, 1)[1]
    return text.split(OPEN_TAG, 1)[0].strip()


class ShortTermMemory:
    def __init__(self, database: Database, client: OllamaClient, summary_model: str):
        self._db = database
        self._client = client
        self._model = summary_model
        self.residency = None          # ResidencyPolicy (set by the services); None = always the summary model
        # Summary prepared after a turn for the next cut of the window: chat -> (summary, covered_seq, based_on_seq)
        self._prepared: dict[str, tuple[str, int, int]] = {}
        # Last message (seq) already announced as folded into the summary, per chat (see newly_folded)
        self._folded: "OrderedDict[str, int]" = OrderedDict()
        # Compaction point of each chat read from the database (see compact_floor)
        self._floors: dict[str, int] = {}
        # Stored summary already checked, per chat: stored text -> checked text (see _checked)
        self._checked: "OrderedDict[str, tuple[str, str]]" = OrderedDict()
        # The model's reply to each recent summary request, by the request's hash (see _reply_once)
        self._replies: "OrderedDict[str, asyncio.Future]" = OrderedDict()
        self.reuse_replies = True      # False: every request asks the model (the code before PERF-1, the golden tests)
        self.reused = 0                # requests not sent again (diagnostics, tests)
        self._updates = None           # SummaryUpdates: one update after a turn at a time per chat (see serial_update)

    # ------------------------------------------------------------------ #
    # Reading / writing the summary
    # ------------------------------------------------------------------ #

    def get_summary(self, conversation_id: str) -> tuple[str, int]:
        rows = self._db.query(
            "SELECT summary, covered_seq FROM conversation_summaries WHERE conversation_id = ?", (conversation_id,)
        )
        return (self._checked_text(conversation_id, rows[0]["summary"], rows[0]["covered_seq"]),
                rows[0]["covered_seq"]) if rows else ("", 0)

    def _checked_text(self, conversation_id: str, stored: str, covered_seq: int) -> str:
        """The stored summary as read: without reasoning, checked against the messages it covers (once per text)."""
        known = self._checked.get(conversation_id)
        if known and known[0] == stored:
            return known[1]
        text = without_reasoning(stored)
        try:
            rows = self._db.query("SELECT content, tool_calls, attachments, created_at FROM messages "
                                  "WHERE conversation_id = ? AND seq <= ?", (conversation_id, covered_seq))
            source = source_of((" ".join(str(row[key] or "") for key in ("content", "tool_calls", "attachments"))
                                for row in rows), [row["created_at"] for row in rows])
            text = checked_summary(text, source)
        except Exception as exc:                     # a help: the summary is read anyway
            logger.warning("Summary of %s not checked: %s", conversation_id, exc)
        self._remember_checked(conversation_id, stored, text)
        return text

    def _remember_checked(self, conversation_id: str, stored: str, text: str) -> None:
        self._checked[conversation_id] = (stored, text)
        self._checked.move_to_end(conversation_id)
        while len(self._checked) > MAX_TRACKED_CHATS:
            self._checked.popitem(last=False)

    def _save_summary(self, conversation_id: str, summary: str, covered_seq: int) -> None:
        text = without_reasoning(summary)
        with self._db.transaction() as conn:
            conn.execute(
                # The chat may have been deleted while the summary was being written: save only if it still exists
                """INSERT INTO conversation_summaries (conversation_id, summary, covered_seq, updated_at)
                   SELECT ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM conversations WHERE id = ?)
                   ON CONFLICT(conversation_id) DO UPDATE SET summary = excluded.summary,
                       covered_seq = excluded.covered_seq, updated_at = excluded.updated_at""",
                (conversation_id, text, covered_seq, utc_now_iso(), conversation_id),
            )
        self._remember_checked(conversation_id, text, text)      # checked when written: read as it is

    def invalidate_from(self, conversation_id: str, deleted_from_seq: int | None) -> None:
        """After edit/regenerate: if the summary included deleted messages it must be rebuilt."""
        if deleted_from_seq is None:
            return
        _, covered_seq = self.get_summary(conversation_id)
        if covered_seq >= deleted_from_seq:
            self.reset(conversation_id)
            return
        # the summary prepared after the last turn may cover the messages just hidden (review 2026-10-29: adopted at
        # the next turn, the discarded branch reached the model): dropped with the fold notices past the cut
        prepared = self._prepared.get(conversation_id)
        if prepared and prepared[1] >= deleted_from_seq:
            self._prepared.pop(conversation_id, None)
        if self._folded.get(conversation_id, 0) >= deleted_from_seq:
            self._folded[conversation_id] = deleted_from_seq - 1

    def reset(self, conversation_id: str) -> None:
        """Forgets the summary (and with it the compaction point): it is rebuilt from the stored messages."""
        self._prepared.pop(conversation_id, None)
        self._floors.pop(conversation_id, None)
        self._folded.pop(conversation_id, None)
        self._checked.pop(conversation_id, None)
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM conversation_summaries WHERE conversation_id = ?", (conversation_id,))

    # ------------------------------------------------------------------ #
    # Visible fold notice and on-demand compaction ("/compact")
    # ------------------------------------------------------------------ #

    def newly_folded(self, conversation_id: str, dropped_messages: list[dict]) -> int:
        """
        How many of the messages outside the window are folded into the summary NOW: neither covered by the stored
        summary nor announced before. The chat runner shows a short status when this is not 0 (once per fold, also
        after a restart of the engine: what the stored summary covers was folded earlier).
        """
        if not dropped_messages:
            return 0
        seen = self._folded.get(conversation_id)
        if seen is None:
            seen = self.get_summary(conversation_id)[1]
        last = dropped_messages[-1]["seq"]
        self._folded[conversation_id] = max(seen, last)
        self._folded.move_to_end(conversation_id)
        while len(self._folded) > MAX_TRACKED_CHATS:
            self._folded.popitem(last=False)
        return sum(1 for message in dropped_messages if message["seq"] > seen)

    def compact_floor(self, conversation_id: str) -> int:
        """First message (seq) the window may start from after a "/compact" of the chat (0 = never compacted)."""
        if conversation_id not in self._floors:
            rows = self._db.query("SELECT compacted_seq FROM conversation_summaries WHERE conversation_id = ?",
                                  (conversation_id,))
            self._floors[conversation_id] = int(rows[0]["compacted_seq"] or 0) if rows else 0
        return self._floors[conversation_id]

    async def compact(self, conversation_id: str, history: list[dict], model: str) -> tuple[str, int]:
        """
        On-demand compaction ("/compact"): the conversation up to its last request is summarised NOW by `model` (the
        chat's main model) into the progressive summary, and the window of the next turns starts at that request.
        The stored messages are never changed (the whole chat stays in the archive). Returns (summary, folded
        messages); ("", 0) when there is nothing to fold. Raises CompactionFailed when the model writes no summary
        (nothing is saved then: the window keeps trimming as before).
        """
        requests = [m["seq"] for m in history if m["role"] == "user"]
        keep_from = requests[-1] if requests else 0
        summary, covered_seq = self.get_summary(conversation_id)
        previous_floor = self.compact_floor(conversation_id)
        if not keep_from or keep_from <= previous_floor:
            return "", 0
        folded = [m for m in history if m["seq"] < keep_from]
        pending = [m for m in folded if m["seq"] > covered_seq]
        if not folded:
            return "", 0
        context = await self._context_for(model, None)
        room = self._input_room(context, summary, model) if context else None
        chunk_tokens = room - SUMMARY_GROWTH_TOKENS if room is not None else None
        for chunk in self._chunks(pending, chunk_tokens):
            text = await self._summary_reply(summary, chunk, model, None)
            if not text:
                raise CompactionFailed("the model wrote an empty summary")
            summary = text
        if not summary:
            raise CompactionFailed("no summary to keep")
        self._save_summary(conversation_id, summary, max(covered_seq, folded[-1]["seq"]))
        with self._db.transaction() as conn:
            conn.execute("UPDATE conversation_summaries SET compacted_seq = ? WHERE conversation_id = ?",
                         (keep_from, conversation_id))
        self._floors[conversation_id] = keep_from
        self._prepared.pop(conversation_id, None)
        self._folded[conversation_id] = max(self._folded.get(conversation_id, 0), folded[-1]["seq"])
        return summary, sum(1 for m in folded if m["seq"] >= previous_floor)

    # ------------------------------------------------------------------ #
    # Update
    # ------------------------------------------------------------------ #

    def current_summary(self, conversation_id: str, dropped_messages: list[dict]) -> str:
        """
        The summary to use now, WITHOUT any model call (before the answer). When the window cut has just
        moved and a summary was prepared for it after the previous turn (prepare_next), it is adopted now:
        the summary changes together with the trimming, not one turn later.
        """
        if not dropped_messages:
            return ""
        summary, covered_seq = self.get_summary(conversation_id)
        prepared = self._prepared.get(conversation_id)
        if prepared and covered_seq < dropped_messages[-1]["seq"]:
            # never past the window's own cut: a summary of messages still sent in full repeats them
            if prepared[2] == covered_seq and covered_seq < prepared[1] <= dropped_messages[-1]["seq"]:
                summary, covered_seq = prepared[0], prepared[1]
                self._save_summary(conversation_id, summary, covered_seq)
            self._prepared.pop(conversation_id, None)
        return summary

    def dated(self, conversation_id: str, summary: str) -> str:
        """The summary with the day of the last message it covers, for the prompt: a long chat's summary keeps the plans
        of weeks ago, read as today's (live 2026-11-05: "pronta per il tuo viaggio a Roma" a day after the arrival)."""
        if not summary:
            return summary
        try:
            _, covered_seq = self.get_summary(conversation_id)
            rows = self._db.query("SELECT created_at FROM messages WHERE conversation_id = ? AND seq <= ? "
                                  "ORDER BY seq DESC LIMIT 1", (conversation_id, covered_seq))
        except Exception as exc:                     # a help: the summary is used anyway
            logger.debug("Summary date of %s not read: %s", conversation_id, exc)
            return summary
        if not rows or not rows[0]["created_at"]:
            return summary
        day = str(rows[0]["created_at"])[:10]
        return (f"(Written from the messages up to {day}: the plans and goals in it may already be done or past; the "
                f"latest messages and the time orientation say what is true now.)\n{summary}")

    def needs_update(self, conversation_id: str, dropped_messages: list[dict]) -> bool:
        """True when messages left the window that the stored summary does not cover yet."""
        if not dropped_messages:
            return False
        _, covered_seq = self.get_summary(conversation_id)
        return covered_seq < dropped_messages[-1]["seq"]

    async def summary_for(self, conversation_id: str, dropped_messages: list[dict], main_model: str | None = None,
                          wait: bool = False) -> str:
        """
        Returns the summary that covers the messages outside the window.
        wait=False (default, the path of the answer): no model call, see current_summary; the chat runner
        brings the summary up to date after the turn. wait=True: updates it first if there are new
        messages not summarised yet. main_model: the model of the chat, used when the summary model would evict it.
        """
        if not wait:
            return self.current_summary(conversation_id, dropped_messages)
        if not dropped_messages:
            return ""
        summary, covered_seq = self.get_summary(conversation_id)
        last_dropped_seq = dropped_messages[-1]["seq"]
        if covered_seq > last_dropped_seq:
            # The window got larger (more VRAM or a different model): the summary is still valid
            return summary
        pending = [m for m in dropped_messages if m["seq"] > covered_seq]
        if not pending:
            return summary
        steps = await self._extend(summary, pending, main_model,
                                   on_chunk=lambda text, seq: self._save_summary(conversation_id, text, seq))
        return steps[-1][0] if steps else summary

    async def prepare_next(self, conversation_id: str, will_drop: list[dict], main_model: str | None = None) -> bool:
        """
        Prepares (without using it yet) the summary for the messages the NEXT turn will leave out of the window:
        it is adopted by current_summary only when the cut actually moves. True if prepared.
        """
        summary, covered_seq = self.get_summary(conversation_id)
        pending = [m for m in will_drop if m["seq"] > covered_seq]
        if not pending:
            return False
        steps = await self._extend(summary, pending, main_model)
        if not steps:
            return False
        new_summary, new_covered = steps[-1]
        self._prepared[conversation_id] = (new_summary, new_covered, covered_seq)
        return True

    async def serial_update(self, conversation_id: str, model: str, job) -> bool:
        """
        Runs job() (the update after a turn: fold, prepare the next cut) when no other update of the chat runs; a newer
        request of the same chat and model supersedes one still waiting (engine/memory/summary_updates.py). False when
        superseded.
        """
        if self._updates is None:
            from engine.memory.summary_updates import SummaryUpdates
            self._updates = SummaryUpdates()
        return await self._updates.run(conversation_id, model, job)

    async def _extend(self, summary: str, pending: list[dict], main_model: str | None,
                      on_chunk=None) -> list[tuple[str, int]]:
        """
        Integrates the pending messages chunk by chunk; returns the (summary, covered_seq) after each chunk
        (empty when the model cannot run now without evicting the loaded one, or on error).
        """
        model, options = self._model, {}
        if self.residency is not None:
            from engine.llm.residency.residency import USE_RESIDENT
            choice = await self.residency.choose(self._model, USE_RESIDENT, main_model)
            if not choice.runnable:
                return []
            model, options = choice.model, choice.options
        steps = []
        try:
            # The input is sized to the context the call will really have (the loaded one: no reload, and nothing
            # silently truncated by Ollama); None = the model is not loaded, the call gets a context that holds it
            context = await self._context_for(model, options)
            room = self._input_room(context, summary, model) if context else None
            chunk_tokens = room - SUMMARY_GROWTH_TOKENS if room is not None else None
            for chunk in self._chunks(pending, chunk_tokens):
                summary = await self._yielding(model, self._summarize(summary, chunk, model, options))
                steps.append((summary, chunk[-1]["seq"]))
                if on_chunk:
                    on_chunk(summary, chunk[-1]["seq"])
        except SideCallYielded:                    # the chunks done stay; the rest after the next turn
            logger.info("Summary update stopped for a chat turn after %d chunks", len(steps))
        except Exception as exc:
            logger.warning("Summary update failed: %s", exc)
        return steps

    def _yielding(self, model: str | None, call):
        """A summary request stops for a chat turn (engine/llm/residency/side_calls.py)."""
        calls = getattr(self.residency, "side_calls", None)
        return calls.run(model or self._model, lambda: call) if calls is not None else call

    async def _context_for(self, model: str | None, options: dict | None) -> int | None:
        context_for = getattr(self._client, "context_for", None)
        if context_for is None:
            return None
        try:
            return await context_for(model or self._model, options or None)
        except Exception:
            return None

    @staticmethod
    def _input_room(context: int, previous: str, model: str | None) -> int | None:
        """Estimated tokens for the new messages of a summary call in `context` (None: too small, let it grow)."""
        room = input_room(context, fixed_text=SUMMARY_PROMPT + (previous or "(none)"), reply=SUMMARY_REPLY_TOKENS,
                          model=model)
        return room if room >= MIN_SUMMARY_INPUT_TOKENS else None

    @staticmethod
    def _chunks(messages: list[dict], max_tokens: int | None = None) -> list[list[dict]]:
        """Chunks of at most SUMMARY_CHUNK_CHARS characters and, when given, about max_tokens estimated tokens."""
        chunks, current, size, tokens = [], [], 0, 0
        for message in messages:
            text = stored_message_as_text(message)[:MESSAGE_CHARS]
            length, cost = len(text), estimate_text_tokens(text) + 1
            if current and (size + length > SUMMARY_CHUNK_CHARS or (max_tokens is not None and tokens + cost > max_tokens)):
                chunks.append(current)
                current, size, tokens = [], 0, 0
            current.append(message)
            size += length
            tokens += cost
        if current:
            chunks.append(current)
        return chunks

    async def summarize_messages(self, messages: list[dict], model: str | None = None) -> str:
        """One summary of `messages` (role/content dicts) from nothing: the compactor of /v1/responses/compact (A63-06)."""
        return (await self._summary_reply("", messages, model) or "").strip()      # always asked: a retry is meant

    async def _summarize(self, previous: str, messages: list[dict], model: str | None = None, options: dict | None = None) -> str:
        """One chunk folded into the progressive summary (the previous one when nothing is left of the reply)."""
        return (await self._summary_reply(previous, messages, model, options, reuse=True) or previous).strip()

    async def _summary_reply(self, previous: str, messages: list[dict], model: str | None = None,
                             options: dict | None = None, reuse: bool = False) -> str:
        """
        The summary the model writes for `previous` + `messages`, checked against them ("" when nothing is left).
        reuse: the reply to an identical request sent before (or still in flight) stands for the model's (_reply_once).
        """
        text = "\n\n".join(stored_message_as_text(m)[:MESSAGE_CHARS] for m in messages)
        context = await self._context_for(model, options)
        room = self._input_room(context, previous, model) if context else None
        if room is not None:
            text = clip_to_tokens(text, room)          # never more than the context the call really has
        prompt = SUMMARY_PROMPT.format(previous=previous or "(none)", new_messages=text)
        if reuse and self.reuse_replies:
            reply = await self._reply_once(model or self._model, prompt, options or None)
        else:
            reply = await self._client.chat(model or self._model, [{"role": "user", "content": prompt}], think=False,
                                            options=options or None)
        # The check stays in this step on purpose: an await here (a thread, L2.2) let a turn that came meanwhile stop
        # the side call and throw the model's finished summary away, to be written again after the turn
        source = source_of([previous, *(stored_message_as_text(m) for m in messages)],
                           [m.get("created_at") for m in messages])
        return checked_summary(without_reasoning(reply.get("content") or ""), source)

    async def _reply_once(self, model: str, prompt: str, options: dict | None) -> dict:
        """
        The model's reply to the summary request, asked once: a byte-identical request (same client, model, options
        and prompt) sent before gets the reply it got, one still in flight is waited for. A request that failed or was
        stopped is forgotten (the next one asks the model, as before); a waiter stopped itself stops, one whose request
        was stopped for another caller asks the model itself.
        """
        key = hashlib.sha256(json.dumps([id(self._client), model, options, prompt], sort_keys=True, default=str)
                             .encode()).hexdigest()
        known = self._replies.get(key)
        if known is not None:
            try:
                reply = await asyncio.shield(known)
                if self._replies.get(key) is known:
                    self._replies.move_to_end(key)
                self.reused += 1
                return {"content": reply.get("content")}
            except asyncio.CancelledError:
                task = asyncio.current_task()
                if task is None or task.cancelling():
                    raise                                   # this caller was stopped, not only the first request
            except Exception:                               # another loop's or a failed request: ask the model
                pass
        future = asyncio.get_running_loop().create_future()
        self._replies[key] = future
        self._replies.move_to_end(key)
        while len(self._replies) > MAX_REUSED_REPLIES:
            self._replies.popitem(last=False)
        try:
            reply = await self._client.chat(model, [{"role": "user", "content": prompt}], think=False, options=options)
        except BaseException:
            if self._replies.get(key) is future:
                del self._replies[key]
            future.cancel()
            raise
        future.set_result({"content": reply.get("content")})
        return reply
