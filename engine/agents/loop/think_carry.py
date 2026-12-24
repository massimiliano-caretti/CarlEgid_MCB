"""
The reasoning of a step stopped by the thinking budget, carried into its retry (agent.think_budget_carry: off | auto =
size class small | on; off until a GPU run).

agent.coding_thinking_budget (thinking_budget.py) stops a coding step whose thinking passes its tokens and asks the same
request again with thinking off: the reasoning written so far is thrown away. Dev runs of 2026-12-23/24 (five nights of
qwen3.5:9b on the 19 v2 tasks, docs/research/2026-12-24-coding-failure-analysis.md): 20 such stops, 663 s of generation
lost (19-118 s each, 530 s of it in failed tasks); 11 of the 20 retries re-read a file the turn had already read, and
v2/03 lost 106-129 s to four stops in one turn. With the setting on:

  - the retry gets the END of that reasoning (agent.think_budget_carry_chars, from a line or sentence start) as one
    user note, kept as a step note (as stable_prefix.py does) so every later request of the turn still extends the
    previous one: about 400 prompt tokens read once (~0.3 s at the measured 1,700 tokens/s), no model call added;
  - after agent.think_budget_carry_stops stops in one turn its later steps do not think (each further stop cost
    19-44 s with nothing kept).

No tool schema, order or other message changes. Off (or a model the setting does not cover): nothing is counted and
the retry is exactly as before.

  wanted(loop)                         the setting for this loop (decided once; never raises)
  before_retry(loop, turn, messages)   counts the stop and appends the note to `messages` when wanted; True if it did
  spent(loop)                          the turn's later steps think no more
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

NOTE = ("[Your reasoning so far, stopped at the thinking limit (its end)]\n{tail}\n"
        "[Do not reason again from the start: act on it now with the next tool call.]")
DEFAULT_CHARS = 1600
DEFAULT_STOPS = 2
MIN_CHARS = 80                                  # less than this is no reasoning worth carrying
_START = re.compile(r"(?<=[.!?:])\s+|\n+")      # a sentence or a line starts after these


def _agent(loop: Any) -> Any:
    return getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)


def wanted(loop: Any) -> bool:
    """agent.think_budget_carry for this loop: a coding loop and the setting on for its model (cached on the loop)."""
    cached = loop.__dict__.get("_think_carry") if hasattr(loop, "__dict__") else None
    if cached is not None:
        return cached
    value = False
    try:
        from engine.llm.catalogue.model_profile import on_for_size
        config = getattr(loop, "_config", None)
        value = bool(getattr(config, "coding", False)) and on_for_size(_agent(loop), "think_budget_carry",
                                                                       getattr(config, "model", None), "off")
    except Exception as exc:                    # a help: off on any doubt
        logger.debug("think_budget_carry not read: %s", exc)
    try:
        loop._think_carry = value
    except Exception:
        pass
    return value


def _number(loop: Any, name: str, default: int) -> int:
    try:
        return int(getattr(_agent(loop), name, default))
    except (TypeError, ValueError):
        return default


def tail(text: str, chars: int) -> str:
    """The last `chars` characters of the reasoning, from the first sentence or line start inside them."""
    text = (text or "").strip()
    if len(text) <= chars:
        return text
    piece = text[-chars:]
    match = _START.search(piece)
    if match and match.end() < len(piece) // 2:
        piece = piece[match.end():]
    return piece.strip()


def before_retry(loop: Any, turn: Any, messages: list[dict]) -> bool:
    """A step stopped by the thinking budget, before its retry: the stop is counted and the end of the reasoning is
    appended to `messages` (and kept as a step note). Never raises; False when nothing was added."""
    try:
        if not wanted(loop):
            return False
        loop._think_budget_stops = getattr(loop, "_think_budget_stops", 0) + 1
        carried = tail(getattr(turn, "thinking", "") or "", max(MIN_CHARS, _number(loop, "think_budget_carry_chars",
                                                                                   DEFAULT_CHARS)))
        if len(carried) < MIN_CHARS or getattr(getattr(loop, "_transcript", None), "add_step_note", None) is None:
            return False                         # a note sent once and dropped next step would break the prefix
        note = NOTE.format(tail=carried)
        messages.append({"role": "user", "content": note})
        loop._persist_note(note)
        loop._trace.event("think_carry", f"stop {loop._think_budget_stops}: the end of the reasoning ({len(carried)} "
                                         "characters) carried into the retry", problem=False)
        return True
    except Exception as exc:                     # a help, never a reason to fail the step
        logger.debug("think_budget_carry note not added: %s", exc)
        return False


def spent(loop: Any) -> bool:
    """True once the turn's steps were stopped by the thinking budget think_budget_carry_stops times (setting on)."""
    stops = getattr(loop, "_think_budget_stops", 0)
    if not stops or not wanted(loop):
        return False
    limit = _number(loop, "think_budget_carry_stops", DEFAULT_STOPS)
    return limit > 0 and stops >= limit


__all__ = ["NOTE", "before_retry", "spent", "tail", "wanted"]
