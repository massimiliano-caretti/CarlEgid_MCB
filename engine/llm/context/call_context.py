"""
Context window of the calls that do not plan one (side and background calls).

The agent loop asks the memory planner for a num_ctx that holds its prompt and its reply. Many other calls do not
(titles, memory extraction, conversation summaries, router classification, follow-up suggestions, nightly batch
jobs...): sent WITHOUT num_ctx, Ollama loads a model that is not loaded at its own default context (4096 tokens on
many installations) and silently TRUNCATES a longer prompt: the instructions at its beginning are lost.

OllamaClient applies this policy to every call that reaches Ollama:
  - the context the call needs = its prompt (estimated, corrected by the learned per-model factor of
    context_builder.token_factor) + its reply (num_predict when set, else SIDE_REPLY_TOKENS, more when thinking);
  - a call with num_ctx (the planner's decision, or the loaded context chosen by the residency policy) keeps it,
    and a call without one gets the context the model is LOADED with (no reload; reported by /api/ps or the one
    the client loaded it with), when that holds prompt + reply; otherwise a context that holds them (one reload:
    better than a truncated prompt). A fresh load decided here is never below MIN_SIDE_CONTEXT (the next side
    call should not reload it again). The agent loop never triggers the growth: its window already keeps prompt +
    reply reserve inside its num_ctx, with the same estimate;
  - the context is never above the model's own maximum (its native context length, reported by /api/show): Ollama
    would not serve it whole. When even the maximum cannot hold the prompt + the smallest useful answer
    (MIN_REPLY_TOKENS), the call is NOT sent (ollama_client.ContextOverflowError, a clear message for the user)
    instead of being silently cut at its start; when the maximum holds the prompt but not the whole planned answer,
    num_predict is capped to the room left (otherwise Ollama would shift the context in the middle of the answer).
    Setting ollama.context_overflow_guard: false restores the previous behaviour (no cap, no refusal).
Callers that can shorten their input (conversation summaries, batch jobs) ask OllamaClient.context_for() first and
clip their input to the context actually available, so a loaded model is not reloaded for them.
"""

from __future__ import annotations

import json

from engine.llm.backends.ollama_call_options import LIMIT_ONLY
from engine.llm.context.context_builder import (
    REPLY_RESERVE_FLOOR, THINKING_REPLY_TOKENS, estimate_text_tokens, estimate_tokens, scaled_tokens, token_factor,
)

# Answer room of a side call that sets no num_predict (titles, summaries, classifications are short)
SIDE_REPLY_TOKENS = 1024
# Smallest context of a fresh load decided here (Ollama's own default is often 4096)
MIN_SIDE_CONTEXT = 8192
CONTEXT_STEP = 4096
# Headroom of a context decided here: a slightly longer next prompt does not reload the model again
HEADROOM_RATIO = 1.25
# Rounding differences between this estimate and the context builder's (per-message overhead): not worth a reload
FIT_SLACK_TOKENS = 32
# Smallest answer a call must have room for at the model's largest context (the reply reserve floor of the context
# builder): a prompt that leaves less is refused before it is sent (see overflows)
MIN_REPLY_TOKENS = REPLY_RESERVE_FLOOR


def tools_tokens(tools: list[dict] | None) -> int:
    """Tokens of the tool definitions, estimated as the agent loop does (~1 token every 3 characters of JSON)."""
    return len(json.dumps(tools, ensure_ascii=False)) // 3 if tools else 0


def estimated_prompt_tokens(messages: list[dict], tools: list[dict] | None = None) -> int:
    """Estimate of a request's prompt (messages + tool definitions), not corrected by the learned factor."""
    return sum(estimate_tokens(m) for m in messages or []) + tools_tokens(tools)


def prompt_tokens(model: str, messages: list[dict], tools: list[dict] | None = None) -> int:
    """Prompt tokens of a request, corrected by the model's learned factor (conservative)."""
    return scaled_tokens(estimated_prompt_tokens(messages, tools), model)


def reply_tokens(options: dict | None, think=None) -> int:
    """Room the answer of a call needs: its num_predict (unless it is only a limit: LIMIT_ONLY), else a short side answer
    (plus thinking when enabled)."""
    predict = int((options or {}).get("num_predict") or 0)
    if predict > 0 and not (options or {}).get(LIMIT_ONLY):
        return predict                                 # Ollama counts the thinking inside num_predict too
    return SIDE_REPLY_TOKENS + (THINKING_REPLY_TOKENS if think not in (None, False) else 0)


def round_up(tokens: float) -> int:
    return int(-(-int(tokens) // CONTEXT_STEP) * CONTEXT_STEP)


def fitted_context(prompt: int, reply: int, *, explicit: int | None = None, loaded: int | None = None,
                   maximum: int | None = None) -> int:
    """
    num_ctx for a call (see the module docstring). explicit: the num_ctx the caller set; loaded: the context the
    model is loaded with (None = not loaded, or unknown); maximum: the largest context the model has (its native
    context length; None = unknown, no cap). A context above the model's maximum is not served whole: it is capped.
    """
    needed = prompt + reply
    current = explicit or loaded
    if current:
        fitted = current if needed <= current + FIT_SLACK_TOKENS else max(current, round_up(needed * HEADROOM_RATIO))
    else:
        fitted = max(MIN_SIDE_CONTEXT, round_up(needed * HEADROOM_RATIO))
    return min(fitted, maximum) if maximum else fitted


def overflows(prompt: int, maximum: int | None) -> bool:
    """
    True when a prompt cannot be sent whole even at the model's largest context: prompt + the smallest useful answer
    (MIN_REPLY_TOKENS) above `maximum`. Ollama would silently drop the start of such a prompt (the instructions and
    the request): the client refuses it with a clear message instead (ollama_client.ContextOverflowError).
    """
    return bool(maximum) and prompt + MIN_REPLY_TOKENS > maximum


def answer_room(prompt: int, num_ctx: int) -> int:
    """Tokens left for the answer in num_ctx after the prompt (never below MIN_REPLY_TOKENS)."""
    return max(MIN_REPLY_TOKENS, num_ctx - prompt)


def input_room(context: int, *, fixed_text: str = "", reply: int = SIDE_REPLY_TOKENS, model: str | None = None) -> int:
    """
    Tokens left in `context` for a caller's variable input after its fixed text (instructions, template) and its
    reply, in ESTIMATED tokens (what context_builder.clip_to_tokens counts): the learned factor is applied.
    """
    room = context - reply - scaled_tokens(estimate_text_tokens(fixed_text) + 8, model)     # real tokens
    return max(0, int(room / token_factor(model)))
