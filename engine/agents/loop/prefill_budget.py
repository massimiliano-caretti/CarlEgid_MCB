"""
Time to first token, estimated BEFORE a chat turn's request is sent, from the model's measured prefill speed (the owner,
2026-12-19).

Found live: Inkling-2-Mini with its experts in RAM reads ~35-48 prompt tokens/s on the owner's machine (12,421 tokens in
259 s; the speed store's cold_prefill_tps 35.5). A 55k-token prompt needs ~19 minutes before the first token: the stall
guard aborted it at 600 s and the step went to a smaller model, ten minutes lost at every turn.

  speed     prefill_speed(): the prefill speed measured on this engine run's real calls (MemoryPlanner.prefill_speed),
            else the one kept for the model's identity on this machine (data/strategy_speeds.json, cold_prefill_tps
            with MIN_SAMPLES samples or more). Unknown: nothing is estimated, the turn runs as before.
  to read   the whole prompt when the chat is cold on the model (its cache holds another request, or the model is not
            loaded), else only what follows the part its cache holds.
  budget    agent.first_token_budget_s (0 = off); a request is planned within PLAN_SHARE of it (the estimate's error).
  review    at the turn's first request only (nothing sent yet: no prompt cache of the turn is lost):
              1. over the budget: the history is compacted (Transcript.context_cap) to what the model reads in time,
                 never below the fixed part (system prompt, tool definitions) plus MIN_HISTORY_TOKENS; the newest
                 messages stay whole (the context builder's block policy); the request is built again;
              2. still over, or even the fixed part is over: the turn goes to the fast / default model (the stall
                 retry's choice, model_stall.lighter_model) when its own estimate fits or is not measured; CarlEgid's
                 own copy of the slow model is freed first (model_stall.free_own_memory), and the request is built
                 again on the new model. No such model: the request goes as it is.
            Every request records its estimate (loop.prefill_estimate_s): the stall guard waits at least for it.
Each decision is logged and kept in the turn trace; the person sees a status line. A turn whose estimate fits changes
nothing: the same request, byte for byte.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from engine.core.i18n import msg
from engine.llm.context.context_builder import estimate_tokens, reply_reserve, scaled_tokens

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

PLAN_SHARE = 0.8                  # a request is planned to be read within this share of the budget
MIN_SAMPLES = 3                   # stored measurements before a speed is trusted
MIN_HISTORY_TOKENS = 4096         # a compaction never leaves less history than this
IMAGE_TOKENS = 2048               # an image's share in the cheap upper bound of a prompt (upper_bound)
FIRST, COMPACTED, DONE = 0, 1, 2  # the review's stages within a turn


# --------------------------------------------------------------------------- #
# Speed, tokens to read, estimate
# --------------------------------------------------------------------------- #

async def prefill_speed(services: ModelAccess, model: str) -> float | None:
    """Prompt tokens per second the model reads on this machine (None = not measured enough)."""
    speed = getattr(getattr(services, "memory_planner", None), "prefill_speed", None)
    measured = speed(model) if callable(speed) else None
    if measured:
        return float(measured)
    try:
        from engine.llm.speeds.identity import identity
        from engine.llm.speeds.machine import cold_prefill_stats, current_machine
        from engine.llm.speeds.store import store_for

        entry = store_for(services).entry(await identity(services, model), await current_machine(services))
        cold = cold_prefill_stats(getattr(services, "settings", None))
    except Exception as exc:                          # a help: the turn runs as before
        logger.debug("Prefill speed of %s not read: %s", model, exc)
        return None
    key, samples = ("cold_prefill_tps", "cold_prefill_samples") if cold else ("prefill_tps", "prefill_samples")
    if not entry or int(entry.get(samples) or 0) < MIN_SAMPLES or not entry.get(key):
        return None
    return float(entry[key])


async def _loaded(ollama: Any, model: str) -> bool:
    """The model is loaded (CarlEgid's own llama-server holds it, or Ollama lists it)."""
    from engine.llm.residency.warm_state import own_server_entry

    if own_server_entry(ollama, model, time.time()) is not None:
        return True
    try:
        rows = await ollama.loaded_models()
    except Exception:
        return False
    return any(model in (row.get("name"), row.get("model")) for row in rows or [])


async def tokens_to_read(ollama: Any, conversation: str | None, model: str, prompt: int) -> int:
    """What the model reads before its first token: the whole prompt when cold, else what follows its cached part."""
    warm = getattr(ollama, "warm", None)
    if warm is None or not conversation or not warm.is_warm(conversation, model) or not await _loaded(ollama, model):
        return prompt
    last = warm.last_main(conversation)
    cached = (last.prompt_tokens + last.output_tokens) if last is not None else 0
    return max(0, prompt - cached)


def upper_bound(messages: list[dict], tools: int) -> int:
    """A cheap upper bound of a prompt's tokens (a token is at least one character): most requests stop here."""
    return tools + sum(len(m.get("content") or "") + len(str(m.get("tool_calls") or "")) + len(m.get("thinking") or "")
                       + IMAGE_TOKENS * len(m.get("images") or ()) for m in messages)


def budget_s(loop: Any) -> float:
    return float(loop._agent_setting("first_token_budget_s", 0) or 0)


# --------------------------------------------------------------------------- #
# The review of a turn's first request
# --------------------------------------------------------------------------- #

async def review(loop: Any, messages: list[dict]) -> bool:
    """The request's estimate (loop.prefill_estimate_s); True when it must be built again (compacted or routed)."""
    loop.prefill_estimate_s = 0.0
    budget = budget_s(loop)
    if budget <= 0 or not loop._config.stream_to_user:
        return False
    model = loop._config.model
    speeds = loop.__dict__.setdefault("_prefill_speeds", {})
    if model.name not in speeds:                      # once per model and turn
        speeds[model.name] = await prefill_speed(loop._services, model.name)
    tps = speeds[model.name]
    if not tps:
        return False
    from engine.llm.residency.warm_state import current_conversation

    tools = loop._tools_tokens()
    stage = loop.__dict__.get("_prefill_stage", FIRST)
    readable = int(tps * budget * PLAN_SHARE)
    bound = scaled_tokens(upper_bound(messages, tools), model.name)
    if bound <= readable:                             # read in time even whole and cold: nothing more to estimate
        loop.prefill_estimate_s, loop._prefill_stage = bound / tps, DONE
        return False
    prompt = scaled_tokens(sum(estimate_tokens(m) for m in messages) + tools, model.name)
    to_read = await tokens_to_read(loop._services.ollama, current_conversation(), model.name, prompt)
    loop.prefill_estimate_s = to_read / tps
    if stage == DONE or to_read <= readable:
        loop._prefill_stage = DONE
        return False
    fixed = scaled_tokens((estimate_tokens(messages[0]) if messages else 0) + tools, model.name)
    detail = (f"{model.name} would read {to_read} prompt tokens at {tps:.0f} tokens/s: ~{int(to_read / tps)} s before "
              f"its first token, over the budget of {int(budget)} s")
    if stage == FIRST and fixed + MIN_HISTORY_TOKENS <= readable:
        return await _compacted(loop, model, readable, detail)
    loop._prefill_stage = DONE
    return await _routed(loop, model, prompt, readable, budget, detail)


async def _compacted(loop: Any, model: Any, readable: int, detail: str) -> bool:
    """The history compacted to what the model reads in time (its window, the reply's room on top)."""
    loop._prefill_stage = COMPACTED
    cap = readable + reply_reserve(readable, loop._reply_tokens())
    loop._transcript.context_cap = cap
    loop._window_started = False                      # built again as the turn's first request (a turn-start plan)
    logger.info("Prefill budget: %s; the history is compacted to a %d-token window", detail, cap)
    loop._trace.event("prefill_budget", f"{detail}: history compacted to a {cap}-token window", problem=True)
    if loop._config.stream_to_user:
        await loop._ctx.status(msg("Older messages folded into the summary"))
    return True


async def _routed(loop: Any, model: Any, prompt: int, readable: int, budget: float, detail: str) -> bool:
    """The turn goes to the fast / default model when its own estimate fits (or is not measured); False otherwise."""
    from engine.agents.loop import model_stall

    services = loop._services
    target = await model_stall.lighter_model(loop)
    if target is None:
        logger.info("Prefill budget: %s; no faster model to route to: sent as it is", detail)
        return False
    speed = await prefill_speed(services, target.name)
    if speed and prompt / speed > budget * PLAN_SHARE:
        logger.info("Prefill budget: %s; %s would not read it in time either (%.0f tokens/s): sent as it is", detail,
                    target.name, speed)
        return False
    await model_stall.free_own_memory(services, model.name)     # its own server's VRAM goes to the model that answers
    loop._transcript.context_cap = 0
    loop._adopt_model(target)
    reason = f"{detail}: routed to {target.name} ({f'{speed:.0f} tokens/s' if speed else 'speed not measured'})"
    logger.info("Prefill budget: %s", reason)
    loop._trace.event("prefill_budget", reason, problem=True)
    recorder = getattr(loop, "task_recorder", None)
    if recorder is not None:
        recorder.decision("prefill_route", reason)
    if loop._config.stream_to_user:
        line = msg("On this computer {model} reads only {context} tokens in time; this use needs {needed}.",
                   model=model.name, context=readable, needed=prompt)
        await loop._ctx.status(line)
    return True


__all__ = ["MIN_HISTORY_TOKENS", "PLAN_SHARE", "budget_s", "prefill_speed", "review", "tokens_to_read"]
