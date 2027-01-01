"""
Warm memory of a chat: what a next message finds already in memory (the "memory clock" of the chat bar).

CarlEgid's warm memory has two layers, both local and costing only time:

  1. the model in RAM/VRAM. Ollama keeps it for `ollama.keep_alive` after the last request and reports the exact
     moment it will unload it (/api/ps -> expires_at): the chat bar shows a precise countdown from it.
  2. the conversation in the model's KV cache. Ollama reuses the cache for the longest common prefix with the
     previous request to the same model, so only the chat whose request was the LAST one sent to its model is warm:
     another chat, a sub-agent, a title or a summary sent to the same model replace the cache; an unloaded (or
     evicted) model loses it.

The second layer is not reported by Ollama: this module tracks it. OllamaClient records every request it sends
(`WarmTracker.started`): the model, the conversation of the turn that sent it (a context variable bound by the
turn's broadcast, inherited by the turn task) and whether it is the main agent's own step (`main_call()` around
the call in the agent loop). An embedding request is recorded too (`WarmTracker.used`), only as CarlEgid's own use
of the model: whose model Ollama holds is told from these records (external_turns.py, engines/ollama_owners.py). A chat is warm when the last request to its model was a main step of that chat and
the model is still loaded. With Ollama serving several requests in parallel (OLLAMA_NUM_PARALLEL > 1) a chat may
keep a cache slot anyway: the tracker stays conservative and calls it cold.

`chat_state()` answers from /api/ps (reused for a couple of seconds by OllamaClient.loaded_models) and the
tracker: it never sends a request to a model, so it never loads one. A model on CarlEgid's own llama-server
(llamacpp backend, `ollama.dispatch`) is not listed by /api/ps: its state comes from the server itself
(`own_server_entry`), its countdown from the server's idle stop (llamacpp.idle_timeout_s).
"""

from __future__ import annotations

import contextlib
import contextvars
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterator

# Conversations whose last main step is remembered (the oldest are dropped)
MAX_CONVERSATIONS = 512
# A model "kept" further away than this has no countdown (keep_alive < 0 = forever: Ollama reports a far date)
FOREVER_SECONDS = 365 * 24 * 3600

_conversation: contextvars.ContextVar[str | None] = contextvars.ContextVar("carlegid_warm_conversation", default=None)
_main: contextvars.ContextVar[bool] = contextvars.ContextVar("carlegid_warm_main", default=False)


def bind_conversation(conversation_id: str | None) -> None:
    """The requests sent from the current context (the turn task inherits it) belong to this conversation."""
    _conversation.set(conversation_id or None)


def current_conversation() -> str | None:
    return _conversation.get()


def is_main_call() -> bool:
    """The request being sent is a main step of a chat's turn."""
    return bool(_conversation.get()) and _main.get()


def enter_main_call() -> contextvars.Token:
    """The model requests sent from now on are the main agent's own steps (they keep the chat warm)."""
    return _main.set(True)


def exit_main_call(token: contextvars.Token | None) -> None:
    """Ends enter_main_call() (None: nothing was entered)."""
    if token is not None:
        _main.reset(token)


@contextlib.contextmanager
def main_call() -> Iterator[None]:
    """enter_main_call() for the duration of a block."""
    token = enter_main_call()
    try:
        yield
    finally:
        exit_main_call(token)


def measured_prompt(counted: Any, estimated: int) -> int:
    """
    The prompt tokens of a finished request: the backend's own count (prompt_eval_count) when it is the whole prompt,
    else the estimate. With a warm prompt cache some backends count only the new part (the activity tracker's rule).
    """
    counted = int(counted or 0)
    return counted if counted > 0 and counted * 2 >= int(estimated or 0) else int(estimated or 0)


def loaded_window(entry: dict | None, requested: int = 0) -> int:
    """The context the loaded model really has (/api/ps context_length), else the num_ctx requested."""
    try:
        return int((entry or {}).get("context_length") or 0) or int(requested or 0)
    except (TypeError, ValueError):
        return int(requested or 0)


@dataclass
class CallRecord:
    model: str
    conversation: str | None
    main: bool
    at: float                       # wall-clock time the request was sent
    prompt_tokens: int = 0          # prompt of the request: estimated, then the backend's count (measured_prompt)
    output_tokens: int = 0
    window: int = 0                 # num_ctx of the request


class WarmTracker:
    """Who owns each model's KV cache, and the last main step of each conversation (kept in memory only)."""

    def __init__(self, max_conversations: int = MAX_CONVERSATIONS):
        self._by_model: dict[str, CallRecord] = {}
        self._by_conversation: OrderedDict[str, CallRecord] = OrderedDict()
        self._max = max_conversations

    def started(self, model: str, *, prompt_tokens: int = 0, window: int = 0) -> CallRecord:
        """A request to `model` is being sent: from now on its cache holds this request's prompt."""
        conversation = _conversation.get()
        record = CallRecord(model=model, conversation=conversation, main=is_main_call(),
                            at=time.time(), prompt_tokens=int(prompt_tokens or 0), window=int(window or 0))
        self._by_model[model] = record
        if record.main:
            self._by_conversation[conversation] = record
            self._by_conversation.move_to_end(conversation)
            while len(self._by_conversation) > self._max:
                self._by_conversation.popitem(last=False)
        return record

    def used(self, model: str) -> CallRecord:
        """A request that holds no chat in a cache (an embedding) is being sent to `model`: it is CarlEgid's own from
        now on (external_turns._ours, engine/llm/engines/ollama_owners.py), and no conversation's last step changes."""
        record = CallRecord(model=model, conversation=None, main=False, at=time.time())
        self._by_model[model] = record
        return record

    @staticmethod
    def finished(record: CallRecord | None, final: dict[str, Any]) -> None:
        """The final chunk of the request: the reply now follows the prompt in the cache (and in the chat)."""
        if record is not None and final:
            record.output_tokens = int(final.get("eval_count") or 0)
            record.prompt_tokens = measured_prompt(final.get("prompt_eval_count"), record.prompt_tokens)

    def forget_model(self, model: str | None = None) -> None:
        """The model was unloaded (None = every model): its cache is gone."""
        if model is None:
            self._by_model.clear()
        else:
            self._by_model.pop(model, None)

    def owner(self, model: str) -> CallRecord | None:
        return self._by_model.get(model)

    def last_main(self, conversation_id: str) -> CallRecord | None:
        return self._by_conversation.get(conversation_id)

    def is_warm(self, conversation_id: str, model: str) -> bool:
        """The last request to `model` was a main step of this conversation (the model being loaded is checked apart)."""
        record = self._by_model.get(model)
        return bool(record and record.main and record.conversation == conversation_id)


# --------------------------------------------------------------------------- #
# State of a chat for the interface
# --------------------------------------------------------------------------- #

def _seconds_left(expires_at: Any, now: float) -> float | None:
    """Seconds until the expiry Ollama reported (None = unknown or unreadable)."""
    if not expires_at:
        return None
    try:
        moment = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp() - now


def own_server_entry(ollama: Any, model: str, now: float) -> dict[str, Any] | None:
    """
    CarlEgid's own llama-server when it holds `model` (alive, serving it or its local alias): an /api/ps-like entry
    {name, context_length, seconds_left | kept}. None when it does not hold it (then Ollama's /api/ps decides).
    The countdown is the server's idle stop: idle_timeout_s after its last use, full while a request or a turn holds it.
    """
    backend = getattr(ollama, "dispatch", None)
    server = getattr(backend, "_server", None)
    if server is None or not getattr(server, "alive", False):
        return None
    served = getattr(backend, "served_name", None)
    names = {model, served(model) if callable(served) else model}
    if getattr(server, "model", None) not in names:
        return None
    entry: dict[str, Any] = {"name": model, "context_length": int(getattr(server, "context", 0) or 0)}
    try:
        idle = float(getattr(getattr(backend, "_settings", None), "idle_timeout_s", 600) or 0)
    except (TypeError, ValueError):
        idle = 600.0
    if idle > 0 and getattr(backend, "keep_alive_policy", None) is not None:   # engines.adaptive_keep_alive
        idle = float(backend.idle_limit(server))
    if idle <= 0:
        entry["kept"] = True                           # 0 = never stopped for inactivity
    elif getattr(backend, "_active", 0) or getattr(backend, "held", False):
        entry["seconds_left"] = idle                   # in use: the idle timer restarts when it ends
    else:
        last = float(getattr(backend, "_last_used", 0) or 0) or now
        entry["seconds_left"] = max(0.0, last + idle - now)
    return entry


def _same_model(entry: dict, model: str) -> bool:
    names = {entry.get("name"), entry.get("model")}
    return model in names or (":" not in model and f"{model}:latest" in names)


async def chat_state(ollama, conversation_id: str, model: str | None, *, estimated_tokens: int = 0,
                     now: float | None = None) -> dict[str, Any]:
    """
    The memory clock of a chat: {model, loaded, seconds_left, kept, warm, reason, reload_tokens, context}.

      model          the chat's model (the one of its last main step when known, else `model`)
      loaded         True / False, None when Ollama could not be asked (CarlEgid's llama-server is asked first)
      seconds_left   until Ollama unloads it (None when not loaded, unknown or kept forever: kept = True)
      warm           the conversation is in the model's cache (a fast reply)
      reason         why it is cold: "unloaded", "other" (another request used the cache since) or "unknown"
      reload_tokens  what a cold chat re-reads: the last main prompt, else `estimated_tokens`
      context        {used, window} of the last main step (the context-fill bar), None before the first one
    """
    now = time.time() if now is None else now
    tracker: WarmTracker | None = getattr(ollama, "warm", None)
    last = tracker.last_main(conversation_id) if tracker else None
    model = (last.model if last else None) or model or ""
    loaded: bool | None = None
    window = last.window if last else 0            # the loaded model's context when /api/ps tells it
    seconds_left: float | None = None
    kept = False
    own = own_server_entry(ollama, model, now) if model else None
    if own is not None:                                # on CarlEgid's llama-server: /api/ps does not list it
        loaded, window = True, loaded_window(own, last.window if last else 0)
        if own.get("kept"):
            kept = True
        else:
            seconds_left = max(0.0, round(float(own["seconds_left"]), 1))
    elif model:
        try:
            running = await ollama.loaded_models()
        except Exception:                              # Ollama busy / unreachable: the countdown is unknown
            running = None
        if running is not None:
            entry = next((m for m in running if _same_model(m, model)), None)
            loaded = entry is not None
            window = loaded_window(entry, last.window if last else 0)
            if entry is not None:
                seconds_left = _seconds_left(entry.get("expires_at"), now)
                if seconds_left is not None and seconds_left > FOREVER_SECONDS:
                    kept, seconds_left = True, None
                elif seconds_left is not None:
                    seconds_left = max(0.0, round(seconds_left, 1))
    warm = bool(model and loaded and tracker and tracker.is_warm(conversation_id, model))
    if warm:
        reason = ""
    elif loaded is False:
        reason = "unloaded"
    elif loaded and last is not None:
        reason = "other"
    else:
        reason = "unknown"
    reload_tokens = (last.prompt_tokens + last.output_tokens) if last and last.prompt_tokens else int(estimated_tokens or 0)
    context = ({"used": last.prompt_tokens + last.output_tokens, "window": window}
               if last and last.prompt_tokens and window else None)
    return {
        "model": model or None, "loaded": loaded, "seconds_left": seconds_left, "kept": kept,
        "warm": warm, "reason": reason, "reload_tokens": reload_tokens, "context": context,
    }
