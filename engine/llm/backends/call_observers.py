"""
What a finished model call teaches, the same for every backend (P1-7, 2026-10-24): before, only Ollama's path ran
these, so on llama.cpp slow mode could never fire and the speed store got no sample.

  observe_final(client, model, messages, tools, final, ...)   after the final chunk (stream) or the body (no stream):
    - the prompt size against the estimate (context_builder.observe_prompt_tokens; not with images)
    - the warm state: the reply now follows the prompt in the model's cache (warm_state.finished)
    - the prefill tracker: how many prompt tokens were really read (prefill_cache.PrefillTracker.observe)
    - the live metrics: the final chunk and those fresh tokens go to the call's meter (call_metering.note_final)
A call made through a backend (llama.cpp) passes only its options: its request record and signature are made here.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("engine.llm.backends.ollama_client")


def observe_prompt(model: str, messages: list[dict], tools, final: dict, estimated: int | None = None) -> None:
    """Learns how the model's real prompt sizes compare with the estimate (context_builder.token_factor)."""
    actual = int(final.get("prompt_eval_count") or 0)
    if actual <= 0 or any(m.get("images") for m in messages or []):
        return
    try:
        from engine.llm.context import call_context
        from engine.llm.context.context_builder import observe_prompt_tokens
        if estimated is None:
            estimated = call_context.estimated_prompt_tokens(messages, tools)
        observe_prompt_tokens(model, estimated, actual)
    except Exception as exc:                       # diagnostics only: never break a call
        logger.debug("Prompt size not observed: %s", exc)


def observe_final(client: Any, model: str, messages: list[dict], tools, final: dict, estimated: int | None = None,
                  record: Any = None, signature: Any = None, options: dict | None = None) -> None:
    if estimated is None:
        estimated = client._estimate(messages, tools)
    observe_prompt(model, messages, tools, final, estimated)
    if record is None:
        record = client._note_request(model, messages, tools, options or {}, estimated)
    client.warm.finished(record, final)
    if signature is None:
        signature = client.prefill.signature(messages, tools, (options or {}).get("num_ctx"))
    new_tokens = client.prefill.observe(model, signature, final)
    from engine.llm.backends.call_metering import note_final

    note_final(final, new_tokens)


__all__ = ["observe_final", "observe_prompt"]
