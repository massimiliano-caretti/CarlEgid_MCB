"""
How much of a prompt Ollama really read, for correct prompt-reading ("prefill") speeds.

Ollama reports prompt_eval_count for the whole prompt but prompt_eval_duration only for the part that was not in its
prompt cache. Dividing the two made a cache hit look like a reading speed of 11,000-21,000 tokens/s for a 4B model
whose real speed from scratch is ~400 tokens/s (data/strategy_speeds.json before this change): the time budgets of the
adaptive strategies, the CPU-only context cap and the step-cost predictions all used the inflated number.

PrefillTracker (one per OllamaClient) remembers, per model, the last request it sent (a digest per message, the
tools, num_ctx and the prompt tokens Ollama counted) and tells for each finished call how many prompt tokens were NEW:
  - the model was loaded for this call (load_duration >= LOAD_S; the traces show two clear groups: under 0.05 s
    when the model was loaded, over 1 s when it had to be loaded) or num_ctx changed: nothing was cached -> all;
  - the request extends the previous one on the model (its messages start with the previous messages, same tools,
    same num_ctx): the previous prompt was cached -> prompt tokens minus the previous prompt tokens (a runtime that
    counts only the uncached tokens is recognised: an extension can never be shorter than its prefix);
  - the first message (the system prompt, first in every chat template) differs: nothing reusable -> all;
  - anything else (only a part shared, other tools, nothing known about what the cache holds): None, "cannot be
    told", and the call teaches no speed;
  - "all" read faster than MAX_READ_SPEED with no load: wrong, the digests lost track of the slot (measured: 37216 "new"
    tokens in 0.9 s, 48 of 152 such records on the traces): None too.
The result of a call is looked up with new_tokens(final_chunk) right after its stream ended.
"""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass
from functools import lru_cache

LOAD_S = 0.25             # load_duration above this: the model was (re)loaded for the call
MAX_READ_SPEED = 5000     # tokens/s: "all new" read faster than this was a cache hit (real reads: 350-1900)
MAX_RESULTS = 64          # results kept until their caller reads them


def _digest(value) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.blake2b(text.encode("utf-8", "replace"), digest_size=12).hexdigest()


@lru_cache(maxsize=4096)
def _text_digest(role: str, content: str) -> str:
    return _digest({"content": content, "role": role})


def message_digest(message: dict) -> str:
    """The digest of one message, as _digest gives it. A plain {role, content} message (most of a chat) is digested
    once and then found by its text: the same history is sent at every step (review 2026-10-28: the prompt was
    serialised and hashed three times a step, 22 ms on a 550-message chat)."""
    if len(message) == 2 and isinstance(message.get("content"), str) and isinstance(message.get("role"), str):
        return _text_digest(message["role"], message["content"])
    return _digest(message)


@dataclass
class RequestSignature:
    messages: tuple[str, ...]
    tools: str
    num_ctx: int
    prompt_tokens: int = 0


class PrefillTracker:
    """The new (uncached) prompt tokens of every finished call, per model (see the module docstring)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._last: dict[str, RequestSignature] = {}
        self._results: dict[int, int | None] = {}

    @staticmethod
    def signature(messages: list[dict] | None, tools, num_ctx) -> RequestSignature:
        return RequestSignature(tuple(message_digest(m) for m in messages or []), _digest(tools or []), int(num_ctx or 0))

    def forget(self, model: str) -> None:
        """The model was unloaded: what its cache held is unknown again (the next load is measured cold)."""
        with self._lock:
            self._last.pop(model, None)

    def observe(self, model: str, request: RequestSignature, final: dict) -> int | None:
        """The new prompt tokens of the finished call (None = cannot be told). Kept for new_tokens(final)."""
        prompt = int(final.get("prompt_eval_count") or 0)
        loaded = (final.get("load_duration") or 0) / 1e9 >= LOAD_S
        request.prompt_tokens = prompt
        with self._lock:
            previous = self._last.get(model)
            if prompt > 0:
                self._last[model] = request
            else:                                      # no counts (a failed or cut call): the slot is unknown now
                self._last.pop(model, None)
            exact = final.get("prompt_new_tokens")              # llama-server says it (openai_bridge.durations)
            new = int(exact) if isinstance(exact, int) and prompt > 0 else self._new_tokens(previous, request, prompt,
                                                                                            loaded)
            seconds = (final.get("prompt_eval_duration") or 0) / 1e9
            if new == prompt and exact is None and not loaded and seconds and prompt / seconds > MAX_READ_SPEED:
                new = None                             # e.g. a side call moved the tracker off the main slot
            self._results[id(final)] = new
            while len(self._results) > MAX_RESULTS:
                self._results.pop(next(iter(self._results)))
        return new

    @staticmethod
    def _new_tokens(previous: RequestSignature | None, request: RequestSignature, prompt: int,
                    loaded: bool) -> int | None:
        if prompt <= 0:
            return None
        if loaded:
            return prompt
        if previous is None:
            return None
        if previous.num_ctx and request.num_ctx and previous.num_ctx != request.num_ctx:
            return prompt                              # another num_ctx reloads the model
        if not previous.messages:
            return prompt                              # an empty request (a load) left nothing in the cache
        size = len(previous.messages)
        if previous.tools == request.tools and request.messages[:size] == previous.messages:
            if prompt < previous.prompt_tokens:
                return prompt                          # the runtime counts only the tokens it read
            return prompt - previous.prompt_tokens
        if previous.messages and request.messages and previous.messages[0] != request.messages[0]:
            return prompt                              # another system prompt: nothing before it is shared
        return None

    def new_tokens(self, final: dict | None) -> int | None:
        """The result of the call whose last chunk is `final` (read once)."""
        if not final:
            return None
        with self._lock:
            return self._results.pop(id(final), None)


def new_prompt_tokens(client, final: dict | None) -> int | None:
    """The new prompt tokens of a finished call of `client` (None when unknown or the client does not track them)."""
    tracker = getattr(client, "prefill", None)
    if not isinstance(tracker, PrefillTracker):
        return None
    return tracker.new_tokens(final)
