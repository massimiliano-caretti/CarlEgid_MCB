"""ContextBuilder: the saved history as the messages a model can read."""

from __future__ import annotations

import asyncio
import functools
import time
from collections import OrderedDict
from typing import Awaitable, Callable

from engine.core.awareness.time_awareness import compact_timestamp, parse_iso_to_local
from engine.llm.backends.think_tags import split_message
from engine.llm.catalogue.model_registry import ModelInfo

from engine.llm.context.context_builder.attachments import (
    MAX_IMAGES_IN_CONTEXT,
    encode_image,
    photo_attachment_note,
    tool_calls_as_text,
)
from engine.llm.context.context_builder import attachments as _attachments_module   # patched names: read at call time
from engine.llm.context.context_builder.reserve import extended_context, reply_reserve
from engine.llm.context.context_plan import within_allowance
from engine.llm.context.context_builder.tokens import estimate_text_tokens, token_factor
from engine.llm.context.context_builder.window import (
    ContextSplit,
    MAX_WINDOW_STATES,
    WindowState,
    _apply_cut_floor,
    _archive_compaction,
    _with_session_index,
    drop_cold_notes,
    plan_window,
    session_index_reserve,
)
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.llm.context.context_builder.window import WindowArchive


ImageDescriber = Callable[[dict], Awaitable[str]]
# history -> {attachment id: its label line} (engine/storage/camera_frames.frame_labels, wired by the container while
# interface.camera_frame_labels is on: which camera / screen frame is of now, which ones are earlier); {} = no labels
FrameLabeler = Callable[[list[dict]], dict[str, str]]


OUT_OF_CONTEXT = "out_of_context"
TOOL_IMAGE_KIND = "model_image"          # engine/tools/files/visual_read.py VIEW_KIND (llm stays below tools)


def _reasoned(message: dict, stored: dict, split: dict) -> dict:
    """
    "Preserve reasoning" (UNS-13): the answer with its saved reasoning in the message's own field (Ollama "thinking",
    llama-server reasoning_content); the chat template decides how it is shown to the model. None saved = unchanged.
    """
    thinking = (stored.get("thinking") or split.get("thinking") or "").strip()
    if thinking:
        message["thinking"] = thinking
    return message


def _in_history_order(pairs: list[tuple[dict, dict]], outside: list[tuple[int, dict]]) -> list[dict]:
    """
    The stored messages of the converted pairs with those left unconverted before the cut put back in their place
    (outside: (number of converted pairs before it, message), in history order).
    """
    if not outside:
        return [stored for stored, _ in pairs]
    merged: list[dict] = []
    position = 0
    for before, stored in outside:
        merged.extend(pair[0] for pair in pairs[position:before])
        merged.append(stored)
        position = max(position, before)
    merged.extend(pair[0] for pair in pairs[position:])
    return merged


async def _tool_images(stored: dict) -> list[str]:
    """
    The pictures a tool result showed its model (read_file of an image / PDF pages: "model_image" attachments, a
    saved copy that never changes), every time the message is rendered: the same bytes at every step and turn.
    """
    images = []
    for att in stored.get("attachments") or []:
        if att.get("kind") == TOOL_IMAGE_KIND and att.get("path"):
            encoded = await asyncio.to_thread(encode_image, att["path"])
            if encoded:
                images.append(encoded)
    return images


# ---------------------------------------------------------------------------
# Builder
# ---------------------------------------------------------------------------

class ContextBuilder:
    def __init__(self, default_num_ctx: int, image_describer: ImageDescriber | None = None,
                 cold_after_s: float | None = None):
        self._default_num_ctx = default_num_ctx
        self._describe_image = image_describer
        # ollama.cold_drops_past_notes: a turn starting this long after the chat's last request (the keep_alive: the
        # model was unloaded and re-reads it all) drops the past turns' notes (window.drop_cold_notes); None = off
        self._cold_after_s = cold_after_s
        self._windows: "OrderedDict[tuple, WindowState]" = OrderedDict()   # (chat, model) -> block decisions
        # model -> the context its history may grow to before a compaction (MemoryPlanner.history_ceiling, wired by the
        # container); None or 0 = the context the request is sent with is the budget (as before)
        self.history_ceiling: Callable[[ModelInfo], int] | None = None
        # model -> the context the memory allows it (MemoryPlanner.memory_allowance): no history budget passes it; None
        # or 0 = no limit (as before)
        self.memory_allowance: Callable[[ModelInfo], int] | None = None
        self.frame_labeler: FrameLabeler | None = None       # None (off): user messages rendered as before
        self.audio_input = None              # A63-11 audio_input.AudioInput (audio.native_input); None (off): as before

    def bind_planner(self, planner) -> None:
        """The memory planner's limits of the history (container): its ceiling (grow before compaction) and the
        context the memory allows each model (engine/llm/context/context_hold.py, MemoryAllowanceMixin)."""
        self.history_ceiling = planner.history_ceiling
        self.memory_allowance = planner.memory_allowance

    def context_window(self, model: ModelInfo) -> int:
        if model.context_length:
            return min(self._default_num_ctx, model.context_length)
        return self._default_num_ctx

    def history_budget(self, model: ModelInfo, system_prompt: str, num_ctx: int | None = None,
                       reply_tokens: int | None = None, cap: int = 0) -> int:
        """
        Tokens available for the history after the system prompt and the reserve for the answer.
        num_ctx: the context the request is actually sent with (the memory planner may raise it ABOVE the
        configured default when prompt + tool definitions need it): the budget follows it, capped only by the
        model's own maximum (or its YaRN extension). (Capping it at the configured default left e.g. 16384 * 0.75
        - prompt - tools ~ 1800 tokens of history to a request sent with num_ctx 20480: mid-turn trims at every step.)
        reply_tokens: the output expected for the turn (expected_reply_tokens); None = a chat answer.
        The window never passes the context the memory allows the model (memory_allowance), nor `cap` (0 = none: the
        turn's own limit, e.g. the time a cold read of the prompt may take, engine/agents/loop/prefill_budget.py).
        """
        ceiling = self.history_ceiling(model) if self.history_ceiling is not None else 0
        if ceiling and (num_ctx or 0) < ceiling:
            num_ctx = ceiling            # the history grows the context before it is compacted (loop/context_growth.py)
        if num_ctx:
            limit = max(model.context_length or 0, extended_context(model.name))
            window = min(num_ctx, limit) if limit else num_ctx
        else:
            window = self.context_window(model)
        window = within_allowance(window, self.memory_allowance(model) if self.memory_allowance is not None else 0)
        window = within_allowance(window, int(cap or 0))
        # The budget is in ESTIMATED tokens (what the callers subtract): when the model's real prompts were seen
        # larger than their estimate (token_factor), the room left after the reserve shrinks by that factor
        room = window - reply_reserve(window, reply_tokens)
        factor = token_factor(model.name)
        if factor > 1.0:
            room = int(room / factor)
        return room - estimate_text_tokens(system_prompt)

    def window_state(self, state_key: str | None, model_name: str) -> WindowState:
        """Block decisions of a chat with a model (a fresh one, not kept, without a key)."""
        if state_key is None:
            return WindowState()
        key = (state_key, model_name)
        state = self._windows.get(key)
        if state is None:
            store = getattr(self, "window_store", None)    # the decisions of before a restart (prompt_state.py)
            state = self._windows[key] = store and store.load_window(state_key, model_name) or WindowState()
            while len(self._windows) > MAX_WINDOW_STATES:
                self._windows.popitem(last=False)
        self._windows.move_to_end(key)
        return state

    async def convert_and_split(self, history: list[dict], model: ModelInfo, budget_tokens: int,
                                state_key: str | None = None, turn_start: bool = False,
                                archive: WindowArchive | None = None, cut_floor: float = 0,
                                preserve_reasoning: bool = False, window: WindowState | None = None) -> ContextSplit:
        """
        Converts the history and splits it between the context window and the part to summarise.
        state_key: the chat (the block decisions are kept between calls); turn_start: first build of a
        turn, where a compaction is anticipated (it coincides with the update of the summary).
        A user message may carry its "turn_note" (context of its turn), rendered after its text.
        archive: virtual context of the chat (engine/agents/virtual_context): what a compaction masks or drops is
        archived with a handle, and the session index (room reserved from the budget) precedes the first kept message.
        cut_floor: the window never starts before this message (the point of an on-demand compaction, "/compact":
        what precedes it is in the conversation summary); 0 = no floor, the window as before.
        preserve_reasoning: the earlier answers keep their saved reasoning ("thinking", the chat's "preserve reasoning"
        option, UNS-13); False = stripped, as before.
        window: the block decisions to use instead of the chat's (a turn's own window: runs/compact_history.py).
        """
        image_ids_to_send = self._recent_image_ids(history) if model.has_vision else set()
        state = window if window is not None else self.window_state(state_key, model.name)
        state.whole_cache = bool(getattr(model, "whole_cache", False))
        # The cut only moves forward and every decision of the plan reads the messages from the cut on: the older
        # ones are not converted again (a long chat would re-render its whole history at every step), only checked
        # for the list of the messages left out (the same list a full conversion gives)
        convert_from = state.cut_seq if state.cut_seq > 0 else None
        convert, has_message = self._convert, self._has_message                 # off: the calls of before
        if preserve_reasoning:
            convert = functools.partial(convert, preserve_reasoning=True)
            has_message = functools.partial(has_message, preserve_reasoning=True)
        labels = self.frame_labeler(history) if self.frame_labeler is not None else None
        if labels:                                    # camera / screen frames named "of now" or "earlier"
            convert = functools.partial(convert, frame_labels=labels)
        pairs: list[tuple[dict, dict]] = []
        outside: list[tuple[int, dict]] = []                  # (position among the converted, message) before the cut
        for stored in history:
            if convert_from is not None and stored["seq"] < convert_from:
                if await has_message(stored, model, image_ids_to_send):
                    outside.append((len(pairs), stored))
                continue
            message = await convert(stored, model, image_ids_to_send)
            if message:
                pairs.append((stored, message))
        cold = self._cold(state, state_key, turn_start)
        if archive is None:
            _apply_cut_floor(state, cut_floor)
            if cold:
                drop_cold_notes(pairs, state)
            kept = plan_window(pairs, budget_tokens, state, turn_start=turn_start)
        else:
            kept = self._plan_with_archive(pairs, budget_tokens, state, turn_start, archive, cut_floor, cold)
        first_kept_seq = kept[0][0]["seq"] if kept else None
        # Step notes are not part of the chat: never summarized as messages
        dropped = [s for s in _in_history_order(pairs, outside)
                   if (first_kept_seq is None or s["seq"] < first_kept_seq) and not s.get("step_note")]
        if archive is not None:
            kept = _with_session_index(kept, state)
        return ContextSplit(kept=[m for _, m in kept], dropped_stored=dropped)

    def _cold(self, state: WindowState, state_key: str | None, turn_start: bool) -> bool:
        """A turn of a kept chat starting after the keep_alive since its last request (always False when off)."""
        if self._cold_after_s is None or state_key is None:
            return False
        now = time.monotonic()
        cold = (turn_start and state.initialized and state.last_request_at > 0
                and now - state.last_request_at > self._cold_after_s)
        state.last_request_at = now
        return cold

    @staticmethod
    def _plan_with_archive(pairs: list[tuple[dict, dict]], budget_tokens: int, state: WindowState, turn_start: bool,
                           archive: WindowArchive, cut_floor: float = 0, cold: bool = False) -> list[tuple[dict, dict]]:
        """
        plan_window with the virtual context: once the chat has a session index (rendered before the first kept
        message, at most session_index_reserve tokens) that room comes off the budget. The first index appears at a
        trim, which leaves the window at the trim target, well below the budget minus that room: no second plan.
        What a compaction masks or drops is archived.
        """
        room = session_index_reserve(budget_tokens)
        before = (state.compactions, state.cut_seq, state.step_note_frontier, state.note_frontier)
        _apply_cut_floor(state, cut_floor)             # after `before`: what the floor leaves out is archived too
        if cold:                                       # after `before` as well: the notes dropped are archived
            drop_cold_notes(pairs, state)
        kept = plan_window(pairs, budget_tokens - (room if state.session_index else 0), state, turn_start=turn_start,
                           archive=archive)
        if state.compactions != before[0] or state.cut_seq != before[1]:
            _archive_compaction(pairs, state, before, archive, room)
        return kept

    # ------------------------------------------------------------------ #
    # Conversion of the single messages
    # ------------------------------------------------------------------ #

    @staticmethod
    def _recent_image_ids(history: list[dict]) -> set[str]:
        ids: list[str] = []
        for stored in reversed(history):
            if stored["role"] != "user":
                continue
            ids += [att["id"] for att in stored.get("attachments") or [] if att.get("kind") == "image"]
        return set(ids[:MAX_IMAGES_IN_CONTEXT])

    async def _has_message(self, stored: dict, model: ModelInfo, image_ids_to_send: set[str],
                           preserve_reasoning: bool = False) -> bool:
        """
        Whether _convert would give a message for `stored`, without building it: user and tool messages always do,
        an assistant message unless it is empty. The descriptions of images a user message would get are still
        made (they are saved with the attachment and read by the summary of the messages left out).
        """
        role = stored["role"]
        if role == "user":
            for att in stored.get("attachments") or []:
                if self._needs_description(att, image_ids_to_send):
                    att["description"] = await self._describe_image(att)
            return True
        if role == "assistant":
            return self._convert_assistant(stored, model, preserve_reasoning) is not None
        return role == "tool"

    def _needs_description(self, att: dict, image_ids_to_send: set[str]) -> bool:
        """An image the model will not see whose text description is still to be made (once, then saved)."""
        return (att.get("kind") == "image" and bool(att.get("path")) and att.get("id") not in image_ids_to_send
                and not att.get("description") and self._describe_image is not None)

    @staticmethod
    def _convert_assistant(stored: dict, model: ModelInfo, preserve_reasoning: bool = False) -> dict | None:
        # An answer the owner took out of the model's sight (stats "out_of_context"): it stays in the chat, the model
        # never reads it again. The owner, 2026-11-04: the wrong answers of 3 November ("siamo già arrivati",
        # "la tua amica Giulia") were copied by the next turns
        if (stored.get("stats") or {}).get(OUT_OF_CONTEXT):
            return None
        split = split_message({"content": stored.get("content") or ""})    # a saved "<think>" (think_tags)
        content = split["content"]
        calls, attachments = stored.get("tool_calls") or [], stored.get("attachments") or []
        if attachments:
            references = [r for r in (_attachments_module.describe_attachment_reference(a) for a in attachments) if r]
            if references:
                content += "\n" + "\n".join(references)
        if calls and model.has_tools:
            message = {
                "role": "assistant",
                "content": content,
                "tool_calls": [{"function": {"name": c["name"], "arguments": c.get("arguments", {})}} for c in calls],
            }
            return _reasoned(message, stored, split) if preserve_reasoning else message
        if calls:
            content = (content + "\n" + tool_calls_as_text(calls)).strip()
        if not content.strip():
            return None
        message = {"role": "assistant", "content": content}
        return _reasoned(message, stored, split) if preserve_reasoning else message

    async def _convert(self, stored: dict, model: ModelInfo, image_ids_to_send: set[str],
                       preserve_reasoning: bool = False, frame_labels: dict[str, str] | None = None) -> dict | None:
        role = stored["role"]
        content = stored.get("content") or ""

        if role == "user":
            if frame_labels:
                message = await self._convert_user(stored, image_ids_to_send, frame_labels)
            else:
                message = await self._convert_user(stored, image_ids_to_send)
            return await self.audio_input.apply(message, stored, model) if self.audio_input is not None else message

        if role == "assistant":
            return self._convert_assistant(stored, model, preserve_reasoning)

        if role == "tool":
            if model.has_tools:
                message = {"role": "tool", "content": content, "tool_name": stored.get("tool_name")}
            else:                                  # without tool support the result becomes an informational message
                message = {"role": "user", "content": f"[Result of the tool {stored.get('tool_name')}]\n{content}"}
            images = await _tool_images(stored) if model.has_vision else []
            if images:
                message["images"] = images
            return message

        return None

    async def _convert_user(self, stored: dict, image_ids_to_send: set[str],
                            frame_labels: dict[str, str] | None = None) -> dict:
        content = stored.get("content") or ""
        # Time marker: the agent knows when each message was written
        moment = parse_iso_to_local(stored.get("created_at"))
        if moment:
            content = f"[{compact_timestamp(moment)}] {content}"
        images: list[str] = []
        notes: list[str] = []
        for att in stored.get("attachments") or []:
            if att.get("kind") == "image" and att.get("path") and att.get("id") in image_ids_to_send:
                encoded = await asyncio.to_thread(encode_image, att["path"])   # a RAW photo's decode: off the loop
                if encoded:
                    images.append(encoded)
                photo = await asyncio.to_thread(photo_attachment_note, att["path"])   # PSD/RAW/EXR parse: off the loop
                notes.append(f"[Attached image: {att['name']} | path: {att['path']}{photo}]")
                if frame_labels and att.get("id") in frame_labels:
                    notes.append(frame_labels[att["id"]])
                continue
            if self._needs_description(att, image_ids_to_send):
                att["description"] = await self._describe_image(att)
            reference = _attachments_module.describe_attachment_reference(att)
            if reference:
                notes.append(reference)
                if frame_labels and att.get("id") in frame_labels:
                    notes.append(frame_labels[att["id"]])
        if images:                                   # how a seen image is read (attachments.IMAGE_READING_NOTE)
            notes.append(_attachments_module.IMAGE_READING_NOTE)
        if notes:
            content = (content + "\n\n" + "\n".join(notes)).strip()
        message = {"role": "user", "content": content}
        if images:
            message["images"] = images
        return message
