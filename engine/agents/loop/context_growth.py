"""
The history grows the context before it is compacted (performance.grow_before_compaction, the owner 2026-11-21).

Live: qwen3.5:9b (262k native) was loaded with 32k and its chat compacted at 32k: the context only grew when the system
prompt, the tools and the turn note did not fit, never for the history, which every window budget fitted inside the
loaded context. Now every history budget is the model's recommended maximum (MemoryPlanner.history_ceiling: the size's
ollama.context_caps, <=14B 64k, never above the model's own; ContextBuilder.history_budget), so a compaction happens
only near it, and this step grows the loaded context when the prompt built on that budget does not fit it:

  fit(loop, model, options, messages, reserved, reply)   the options of the step, num_ctx grown to the prompt (a reload
                                                         of the model, at most up to the ceiling; inside a turn the pin
                                                         keeps it), num_predict re-capped to the new context

When it grows (performance.grow_when_needed, forensics 2026-12-21, docs/research/2026-12-21-ca0-new3arm-forensics.md):
every growth reloads the model and reads the whole prompt again (17.6-23.1 s each on qwen3.5:9b, 8 GB GPU; 4 of the
12 night-trial tasks paid one or two). The old trigger asked for the WORKING ROOM (5,000 tokens of future history) on
top of prompt + whole reply, and counted the turn's extra reply reserve twice (once in `reserved`, once in the whole
reply of required_context): qwen3.5:9b grew at 18,945 real prompt tokens of 32,768. Now a step grows only when prompt +
tools + the whole expected reply do not fit (the truncation guard), and when it grows it grows to the size with the
working room, so the next steps do not each reload. Replayed on the 143 recorded steps of the trial: 4 growths -> 0.
  ring_window(loop, model, options)                      the maximum the context ring shows: the ceiling (the most CarlEgid
                                                         allows before compacting), else the context of the request
"""

from __future__ import annotations

import logging
from typing import Any

from engine.agents.loop.common import WORKING_ROOM_TOKENS, required_context
from engine.llm.context.context_builder import estimate_tokens
from engine.llm.context.context_builder.reserve import reply_limit

logger = logging.getLogger(__name__)


def ceiling(loop: Any, model: Any) -> int:
    """The model's recommended maximum (0 = off, or a context fixed by the caller's options)."""
    if "num_ctx" in (getattr(loop._config, "options", None) or {}):
        return 0
    ceiling_of = getattr(getattr(loop._services, "memory_planner", None), "history_ceiling", None)
    try:
        return int(ceiling_of(model) or 0) if callable(ceiling_of) else 0
    except Exception as exc:                          # a help: the loaded context stays the budget
        logger.debug("History ceiling not known: %s", exc)
        return 0


def ring_window(loop: Any, model: Any, options: dict) -> int:
    return max(ceiling(loop, model), int(options.get("num_ctx") or 0))


def when_needed(loop: Any) -> bool:
    """performance.grow_when_needed (default on): grow only when prompt + whole reply would not fit."""
    performance = getattr(getattr(getattr(loop, "_services", None), "settings", None), "performance", None)
    return getattr(performance, "grow_when_needed", True) is not False


def needed(fixed_tokens: int, current: int, reply_tokens: int, reply_reserved: int = 0, *,
           only_when_needed: bool = True) -> int:
    """
    The context the step needs (<= current = no growth). fixed_tokens: prompt + tools + what the caller appends;
    reply_reserved: the part of fixed_tokens that is the turn's reply reserve, already counted by the whole reply of
    required_context. only_when_needed False: the trigger of before (working room on top, reserve counted twice).
    """
    if not only_when_needed:
        return required_context(fixed_tokens, reply_tokens=reply_tokens)
    fixed = max(0, int(fixed_tokens) - max(0, int(reply_reserved or 0)))
    if required_context(fixed, room=0, reply_tokens=reply_tokens) <= current:
        return current                               # prompt + whole reply fit the loaded context: no reload
    return required_context(fixed, room=WORKING_ROOM_TOKENS, reply_tokens=reply_tokens)


async def fit(loop: Any, model: Any, options: dict, messages: list[dict], reserved: int, reply_tokens: int,
              reply_reserved: int = 0) -> dict:
    top = ceiling(loop, model)
    current = int(options.get("num_ctx") or 0)
    if not top or current >= top:
        return options
    need = needed(sum(estimate_tokens(m) for m in messages) + int(reserved or 0), current, reply_tokens,
                  reply_reserved, only_when_needed=when_needed(loop))
    if need <= current:
        return options
    planner, builder = loop._services.memory_planner, loop._services.context_builder
    grown = {**options, **await planner.options_for(model, builder.context_window(model), min_ctx=min(need, top))}
    grown.update(loop._config.options or {})
    if "num_predict" not in (loop._config.options or {}):
        grown.pop("num_predict", None)             # the cap of the smaller context: decided again for the new one
    limit = reply_limit(int(grown.get("num_ctx") or 0), reply_tokens)
    if limit and not 0 < int(grown.get("num_predict") or 0) <= limit:
        grown["num_predict"] = limit
    if int(grown.get("num_ctx") or 0) > current:
        loop._trace.event("context_grown", f"{current} -> {grown['num_ctx']} tokens for the history "
                                           f"(needed {need}, recommended maximum {top})", problem=False)
    return grown


__all__ = ["ceiling", "fit", "needed", "ring_window", "when_needed"]
