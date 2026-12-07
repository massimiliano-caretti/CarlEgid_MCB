"""
Model-card sampling per model family for CHAT turns (agent.family_sampling_chat: off | on; UNS-13 d). Off by default:
it changes the replies, so it goes on only after an A/B.

With it on, a conversation turn (not coding: agent.family_sampling covers those) gets the sampling the vendor's model
card recommends for the model, ONLY for the keys nobody set:
  - a key of the turn's options (the behaviour profile, the persona, a custom agent) is never replaced;
  - a key the model's own Modelfile sets (ModelInfo.sampling_defaults: Ollama packages the vendor's values there) is
    not sent when Ollama serves the turn, so the package keeps it; when llama-server serves the Ollama model's GGUF
    (llamacpp.models) the Modelfile is never read, so its keys get the card's values like any other (measured
    2026-12-01: the Modelfile-skip left llama.cpp turns of qwen3.5:9b with llama-server's generic defaults and only
    min_p added, docs/research/2026-12-01-chat_memory-live-checks.md);
  - what is left is filled from the row below: a GGUF imported without PARAMETER lines, or one llama.cpp serves
    (whose built-in defaults are generic), gets the vendor's values instead of the backend's.
The values depend on whether the turn thinks (the hybrid Qwen3 models have one set for each mode); a model without a
row keeps the backend's defaults. Off = the options object returned unchanged: the request is byte-identical.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from engine.llm.catalogue import model_families

logger = logging.getLogger(__name__)

# Thinking-mode rows where a model card gives a second set (the first pattern found in the name wins); the other
# families and the non-thinking turns use model_families.SAMPLING
THINKING: dict[str, tuple[tuple[str, dict[str, Any], str], ...]] = {
    "qwen": (
        (r"qwen3\.[5-9]", {"temperature": 1.0, "top_p": 0.95, "top_k": 20, "min_p": 0.0, "presence_penalty": 1.5},
         "Qwen3.5 model card, thinking mode (general tasks)"),
        (r"qwen3(?!-coder)", {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "min_p": 0.0},
         "Qwen3 model card, Best Practices (thinking mode)"),
    ),
}
# Non-thinking rows that differ from the coding table of model_families.SAMPLING
NON_THINKING: dict[str, tuple[tuple[str, dict[str, Any], str], ...]] = {
    "qwen": (
        (r"qwen3\.[5-9]", {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0, "presence_penalty": 1.5},
         "Qwen3.5 model card, non-thinking mode (general tasks)"),
    ),
}


def chat_enabled(settings: Any) -> bool:
    agent = getattr(settings, "agent", settings)
    value = getattr(agent, "family_sampling_chat", "off")
    if isinstance(value, bool):                   # YAML reads an unquoted on / off as a boolean
        return value
    return str(value or "off").strip().lower() in ("on", "true", "1", "yes")


def _row(table: dict, family: str, base: str) -> tuple[dict[str, Any], str] | None:
    for pattern, options, source in table.get(family, ()):
        if re.search(pattern, base):
            return dict(options), source
    return None


def card_sampling(model: Any, think: bool) -> tuple[dict[str, Any], str]:
    """(options, source) the model card recommends for a chat turn of this model ({} and "" without a row)."""
    family = model_families.family_of(model)
    base = str(getattr(model, "name", "") or "").lower().rsplit("/", 1)[-1]
    for table in ((THINKING, NON_THINKING) if think else (NON_THINKING,)):
        found = _row(table, family, base)
        if found is not None:
            return found
    return _row(model_families.SAMPLING, family, base) or ({}, "")


def fill(options: dict, model: Any, settings: Any, think: bool, modelfile_applied: bool = True) -> dict:
    """The turn's options with the card's values for the keys nobody set (the same object when off or nothing to add).
    modelfile_applied False: the backend of the turn (llama-server) does not apply the model's Modelfile, so its keys
    are not "set" by anybody."""
    try:
        if settings is None or not chat_enabled(settings):
            return options
        recommended, source = card_sampling(model, think)
        own = (getattr(model, "sampling_defaults", None) or {}) if modelfile_applied else {}
        added = {key: value for key, value in recommended.items() if key not in options and key not in own}
    except Exception as exc:                      # a help: never breaks the turn
        logger.debug("Chat family sampling not computed: %s", exc)
        return options
    if not added:
        return options
    logger.info("Chat family sampling for %s: %s (%s)", getattr(model, "name", "?"), added, source)
    return {**options, **added}


def panel_view(model: Any, settings: Any) -> dict[str, Any]:
    """What the model panel shows: the switch, the card's values per mode and the keys the Modelfile keeps."""
    thinking, thinking_source = card_sampling(model, True)
    plain, plain_source = card_sampling(model, False)
    return {"enabled": chat_enabled(settings), "family": model_families.family_of(model),
            "thinking": thinking, "thinking_source": thinking_source, "non_thinking": plain,
            "non_thinking_source": plain_source, "model_own": dict(getattr(model, "sampling_defaults", None) or {})}


__all__ = ["NON_THINKING", "THINKING", "card_sampling", "chat_enabled", "fill", "panel_view"]
