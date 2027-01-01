"""
Small helpers of OllamaClient's calls (engine/llm/backends/ollama_client.py), kept apart so the client stays within
its size: which optional backend takes a structured-output `format`, the context an Ollama fallback can serve, and
the context held at the model's one size (held_options).
"""

from __future__ import annotations

import logging
from typing import Any

# Option of a call whose num_predict only stops an answer that never ends (agent.step_output_ceiling): far above what
# the call writes, so the context is never enlarged, nor the model reloaded, to hold it. Never sent to an engine.
LIMIT_ONLY = "num_predict_is_limit"

logger = logging.getLogger("engine.llm.backends.ollama_client")


def _format_argument(method, format: dict | str | None) -> dict[str, Any]:
    """{"format": format} when it is set and the optional backend's method accepts it, else {} (ignored there)."""
    if format is None:
        return {}
    try:
        import inspect
        parameters = inspect.signature(method).parameters
    except (TypeError, ValueError):
        return {}
    accepts = "format" in parameters or any(p.kind is p.VAR_KEYWORD for p in parameters.values())
    return {"format": format} if accepts else {}


def _capped_context(options: dict, max_context: int | None) -> dict:
    """
    Options whose num_ctx is at most max_context: a call planned for a YaRN-extended context that falls back to
    Ollama gets the context Ollama can serve (the model's native one), not the extended one.
    """
    if not max_context or int(options.get("num_ctx") or 0) <= max_context:
        return options
    logger.info("num_ctx %s lowered to %d for Ollama (the extended context is served by llama-server only)",
                options["num_ctx"], max_context)
    return {**options, "num_ctx": max_context}


async def held_options(client, model: str, options: dict) -> dict:
    """
    The options of a call that reaches Ollama with num_ctx held at the model's one context (performance.
    one_context_per_model, engine/llm/context/context_hold.py); the options as they are while the rule is off.
    """
    if getattr(client, "context_floor", None) is None:
        return options
    from engine.llm.context.context_hold import held_options as hold
    return await hold(client, model, options)
