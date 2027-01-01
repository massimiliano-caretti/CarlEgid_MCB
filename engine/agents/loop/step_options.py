"""
The options of a chat step's request (part of PromptMixin._step_messages): the context the memory planner decides,
the caller's options, the reply cap and the reserve the turn's reply needs beyond a chat answer.
"""

from __future__ import annotations

from typing import Any

from engine.agents.loop.common import required_context
from engine.llm.context.context_builder import estimate_text_tokens, reply_limit, reply_reserve


async def planned(loop: Any, model: Any, stable: str, turn_note: str, tools_tokens: int,
                  reply_tokens: int) -> tuple[dict, int]:
    """(options, extra reserve) of the next request of the turn."""
    services = loop._services
    # The planner decides the context once per load of the model, never below what prompt + tool definitions need
    # (otherwise Ollama truncates the beginning)
    options = await services.memory_planner.options_for(
        model, services.context_builder.context_window(model),
        min_ctx=required_context(estimate_text_tokens(stable) + tools_tokens + estimate_text_tokens(turn_note),
                                 reply_tokens=reply_tokens))
    options.update(loop._config.options)
    # A context smaller than the expected reply needs (the model's maximum, a manual choice): the answer is capped to the
    # reserve instead, so prompt + answer stay inside num_ctx (otherwise Ollama shifts out the prompt)
    limit = reply_limit(options["num_ctx"], reply_tokens)
    if limit and not 0 < int(options.get("num_predict") or 0) <= limit:
        options["num_predict"] = limit
    # The history budget of the builder keeps a chat-sized reply reserve: the rest of this turn's reserve (coding step,
    # long writes, thinking) is reserved by the caller (truncation guard: prompt + reserve <= num_ctx)
    return options, max(0, reply_reserve(options["num_ctx"], reply_tokens) - reply_reserve(options["num_ctx"]))


__all__ = ["planned"]
