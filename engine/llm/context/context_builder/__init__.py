"""
Building the context to send to the model.

Converts the saved history (independent of the model) into the message
format expected by Ollama, adapting it to the capabilities of the chosen model:

  - model with vision    -> the recent images are actually sent
  - model without vision -> the images are replaced by their text
                            description (generated once by the vision model)
  - model without tools  -> tool calls and results become text

Then it separates the messages that fit in the context window from the older
ones: the latter are passed to the short-term memory, which condenses them
into a progressive summary.
This is the mechanism that allows changing model without losing the thread.

Prefix stability ("block policy"): backends with a prompt cache (Ollama, llama.cpp,
vLLM) only reuse the part of the prompt that is byte-identical to the previous
request. So the window is NOT recomputed message by message: it changes only at
rare COMPACTIONS, and between two compactions every request is the previous one
plus the newly appended messages. A compaction happens when
  - more than MASK_TRIGGER_TOOL_OUTPUTS long tool results are whole in the window
    (they are masked down to the last KEEP_RECENT_TOOL_OUTPUTS),
  - the turn notes of past turns take too much room (TURN_NOTES_MAX_SHARE) while the window
    is above TRIM_TARGET (a large note alone, e.g. an instruction pack, never forces one),
  - the window no longer fits the budget (or, at the start of a turn, is above
    TRIM_HIGH_WATER of it).
At a compaction everything is done at once: old results masked, old turn notes
and the step notes of the past turns dropped, and, if the window is above TRIM_HIGH_WATER
of the budget, the oldest messages trimmed in one block down to TRIM_TARGET (the
short-term summary covers them).

Step notes (system notes the agent loop sends between steps: verification outcome, debugging
stage, requirements, initial analysis...) are saved with the message they followed and rendered
right after it (stored["step_note"], fractional seq): once sent, a note stays in place, so the
next request is still the previous one plus the new messages.

Budget numbers (example: num_ctx 20480, system prompt ~2600 tokens, 35 tool definitions ~7900
tokens estimated, a coding turn): reply reserve = the output expected for the kind of turn (3072 for a
coding step, see reply_reserve), history budget = 20480 - 3072 - 2600 - 7900 ~ 6900 tokens (with the old
fixed 25% reserve it was ~4860); at the start of a turn the window is trimmed when above 90% of it, in the
middle of a turn only when it no longer fits, and a trim cuts down to 70%. The agent loop asks the memory
planner for a context that leaves at least agent_loop.WORKING_ROOM_TOKENS of history after the reserve
(required_context). The decisions (cut point, masking frontiers) are kept per chat and model,
so they do not move when the budget changes slightly from one step to the next.
Truncation guard: prompt (system + tools + window) + reply reserve <= num_ctx, always (Ollama would silently
cut the beginning of the prompt otherwise).
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: attachments, reserve, tokens, window, builder. Every name of the old module stays
# importable from here: its imports, then its definitions (re-exports).
import base64
import json
import logging
import math
import os
import re
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Awaitable, Callable, Protocol

from engine.core.awareness.time_awareness import compact_timestamp, parse_iso_to_local
from engine.llm.backends.think_tags import split_message
from engine.llm.catalogue.model_registry import ModelInfo

from engine.llm.context.context_builder.attachments import (
    MAX_CACHED_IMAGES,
    MAX_IMAGES_IN_CONTEXT,
    _IMAGE_CACHE,
    _photo_preview,
    encode_image,
    photo_attachment_note,
    stored_message_as_text,
    tool_calls_as_text,
)
from engine.llm.context.context_builder.reserve import (
    CHAT_REPLY_TOKENS,
    CODING_REPLY_TOKENS,
    LONG_WRITE_REPLY_TOKENS,
    LONG_WRITE_TOOLS,
    REPLY_RESERVE_FLOOR,
    REPLY_RESERVE_MAX_SHARE,
    SIDE_REQUEST_TOKENS,
    THINKING_REPLY_TOKENS,
    _EXTENDED_CONTEXT,
    expected_reply_tokens,
    extended_context,
    full_reply_reserve,
    reply_limit,
    reply_reserve,
    set_extended_context,
)
from engine.llm.context.context_builder.tokens import (
    CALIBRATION_FILE_VERSION,
    CHARS_PER_TOKEN,
    MIN_CALIBRATION_TOKENS,
    NON_ASCII_CHARS_PER_TOKEN,
    TOKENS_PER_IMAGE,
    TOKEN_COUNT_CACHE_MIN_CHARS,
    TOKEN_COUNT_CACHE_SIZE,
    TOKEN_FACTOR_MAX,
    TOKEN_FACTOR_SAMPLES,
    WIDE_CHARS,
    _CALIBRATION_FILE,
    _NO_TOOL_CALLS,
    _TOKEN_RATIOS,
    _cached_char_counts,
    _char_counts,
    _count_chars,
    _save_token_calibration,
    _text_tokens,
    _tokens_of_counts,
    clip_to_tokens,
    configure_token_calibration,
    estimate_text_tokens,
    estimate_tokens,
    logger,
    reset_token_calibration,
    scaled_tokens,
    token_factor,
)
from engine.llm.context.context_builder.window import (
    ContextSplit,
    KEEP_RECENT_TOOL_OUTPUTS,
    KEEP_RECENT_TURN_NOTES,
    MASK_MIN_CHARS,
    MASK_PREVIEW_CHARS,
    MASK_TRIGGER_TOOL_OUTPUTS,
    MAX_WINDOW_STATES,
    SESSION_INDEX_MAX_SHARE,
    SESSION_INDEX_MAX_TOKENS,
    TRIM_HIGH_WATER,
    TRIM_TARGET,
    TURN_NOTES_MAX_SHARE,
    TURN_NOTE_LABEL,
    WHOLE_CACHE_TRIM_TARGET,
    WindowArchive,
    WindowState,
    _apply_cut_floor,
    _archive_compaction,
    _is_long_tool,
    _make_room_for_task_state,
    _notes_need_room,
    _past_notes_tokens,
    _request_seqs,
    _superseded_reads,
    _task_state_pair,
    _task_state_tokens,
    _whole_tool_outputs,
    _window,
    _with_session_index,
    _with_task_state,
    mask_tool_output,
    plan_window,
    render_window,
    restart_at,
    session_index_reserve,
    with_turn_note,
)
from engine.llm.context.context_builder.builder import (
    ContextBuilder,
    ImageDescriber,
    _in_history_order,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "describe_attachment_reference": "attachments",
    "observe_prompt_tokens": "tokens",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
