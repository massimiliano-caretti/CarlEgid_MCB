"""
Thinking budget of a coding step (agent.coding_thinking_budget: off | auto = size class small | on).

Bench 2026-12-12 (qwen3.5:9b, v2/12): one step thought for 81 s (2,571 tokens), renamed a project function to debug
it and broke it; a 9B model's long reasoning drifts more than it helps. A step whose thinking passes
agent.coding_thinking_budget_tokens (default 800) is stopped there (the stream closes: the GPU is freed) and the SAME
request is asked again with thinking off, once: the step then acts on what the prompt already shows.

  guard(loop, think)   the counter of one model call (None: no budget for this call)
  after_call(...)      the call that ran over: asked again without thinking (MixIn: model_call._call_model_recovering);
                       with agent.think_budget_carry the end of its reasoning goes with it (think_carry.py)

Without the setting, or for a model that does not think, nothing changes (no counter is made).
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

OVER_BUDGET = "think_budget"            # ModelTurn.done_reason of a call stopped by the budget
CHARS_PER_TOKEN = 4                     # streamed thinking: a chunk is about a token; long chunks count by characters
DEFAULT_TOKENS = 800


class ThinkingBudget:
    """Counts the thinking of one call; feed() is True once the budget is passed."""

    def __init__(self, tokens: int):
        self.limit = max(1, int(tokens))
        self.chunks = 0
        self.chars = 0

    @property
    def tokens(self) -> int:
        return max(self.chunks, self.chars // CHARS_PER_TOKEN)

    def feed(self, piece: str) -> bool:
        self.chunks += 1
        self.chars += len(piece or "")
        return self.tokens > self.limit


def guard(loop, think) -> ThinkingBudget | None:
    """The budget of this call: a coding step that thinks, with the setting on for the model (auto: size class small)."""
    if not think or not getattr(loop._config, "coding", False) or getattr(loop, "_think_budget_off", False):
        return None
    try:
        from engine.llm.catalogue.model_profile import on_for_size
        agent = getattr(getattr(loop._services, "settings", None), "agent", None)
        if not on_for_size(agent, "coding_thinking_budget", loop._config.model):
            return None
        tokens = int(getattr(agent, "coding_thinking_budget_tokens", DEFAULT_TOKENS) or 0)
    except Exception as exc:                          # a help: never breaks the step
        logger.debug("Thinking budget not set: %s", exc)
        return None
    return ThinkingBudget(tokens) if tokens > 0 else None


def reserve_tokens(agent, model, coding: bool) -> int | None:
    """The thinking a step may do under the budget (its reply reserve: the planned context counts this, not the
    default 2,048 tokens of thinking); None = no budget for this model and turn. The stream stops one chunk past it."""
    try:
        from engine.llm.catalogue.model_profile import on_for_size
        if not coding or not on_for_size(agent, "coding_thinking_budget", model):
            return None
        tokens = int(getattr(agent, "coding_thinking_budget_tokens", DEFAULT_TOKENS) or 0)
    except Exception:
        return None
    return tokens if tokens > 0 else None


async def after_call(loop, turn, messages: list[dict], message_id: str, options: dict):
    """(turn, message id): a call stopped by the budget is asked again with thinking off (once); others unchanged."""
    if getattr(turn, "done_reason", "") != OVER_BUDGET:
        return turn, message_id
    loop._think_budget_off = True
    try:
        from engine.agents.loop import think_carry
        think_carry.before_retry(loop, turn, messages)   # agent.think_budget_carry (off): the reasoning's end as a note
        message_id = await loop._restart_segment(message_id)
        return await loop._call_model_parsed(messages, message_id, options)
    finally:
        loop._think_budget_off = False


__all__ = ["OVER_BUDGET", "ThinkingBudget", "after_call", "guard", "reserve_tokens"]
