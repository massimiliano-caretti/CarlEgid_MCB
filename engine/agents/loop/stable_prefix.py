"""
Stable prompt prefix across the thinking switch (agent.stable_prefix: off | auto = coding turns | on; off until a GPU run).

Adaptive thinking (adaptive_thinking.py) switches `think` per step. CarlEgid never sends the thinking text back, and the
messages of a step are a byte-exact extension of the previous step's (turn_trace: shared_prefix equals the previous
message count on all 143 recorded steps of the night trial ca0-new3arm-r1). The PROMPT TEXT, however, is not: Ollama's
qwen3.5 renderer (model/renderers/qwen35.go) draws `<think>\\n\\n</think>\\n\\n` before every assistant message after the
last user message ONLY when the current request thinks. So a switch of the flag, or a user-role note (CarlEgid's step
notes) appended in a thinking step, rewrites every assistant message since the last user message, and the backend reads
the prompt again from there. On qwen3.5 (hybrid: most layers are recurrent) the cache can only go back to a checkpoint
taken at the end of an earlier prompt, and after a model reload there is none: the whole prompt is read again.
Measured (docs/research/2026-12-22-prefix-reuse.md, scripts/bench/prefix_reuse.py): 23 of the 143 steps of the 12
tuning tasks re-read 24,800 tokens they had in cache (the renderer rule predicts each one to within a few hundred
tokens), plus one full re-read of 19,300 tokens after a context reload.

With the setting on, a step that THINKS and whose request does not end with a user message gets one short user note
appended (NOTE, kept as a step note so every later request renders it in the same place). The last user message is
then the request's last message, no assistant message follows it, and the renderer draws no think block on the
history whatever the flag: every assistant message is always rendered the same way, and each step re-reads only what
is new since the previous one. Nothing else changes: no tool schema, no order, no other message. The note is about 25
prompt tokens, read once.

  wanted(loop)                 the setting for this turn (decided once per loop; never raises)
  before_call(loop, messages, think)   appends NOTE to `messages` (and keeps it) when needed; True when it did
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

NOTE = "[Next step] Decide what to do next: another action, or the final answer if the task is done."


def wanted(loop: Any) -> bool:
    """agent.stable_prefix for this turn: on = every turn, auto = coding turns, off = never (cached on the loop)."""
    cached = loop.__dict__.get("_stable_prefix") if hasattr(loop, "__dict__") else None
    if cached is not None:
        return cached
    value = False
    try:
        from engine.llm.catalogue.model_profile import AUTO, ON, mode_setting
        agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
        mode = mode_setting(agent, "stable_prefix", "off")
        value = mode == ON or (mode == AUTO and bool(getattr(getattr(loop, "_config", None), "coding", False)))
    except Exception as exc:                               # a help: off on any doubt
        logger.debug("stable_prefix not read: %s", exc)
    try:
        loop._stable_prefix = value
    except Exception:
        pass
    return value


def needs_note(messages: list[dict], think: Any) -> bool:
    """A thinking request with an assistant message after its last user message (the renderer would draw think
    blocks on the history that the next non-thinking request does not)."""
    if think is not True or not messages:
        return False
    last_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=-1)
    return any(m.get("role") == "assistant" for m in messages[last_user + 1:])


def before_call(loop: Any, messages: list[dict], think: Any) -> bool:
    """Before a step's model call: NOTE appended to `messages` and kept as a step note when the setting is on and the
    request thinks with assistant messages after its last user message. Never raises."""
    try:
        if not needs_note(messages, think) or not wanted(loop):
            return False
        if getattr(getattr(loop, "_transcript", None), "add_step_note", None) is None:
            return False                                   # sent once and dropped next step: worse than nothing
        messages.append({"role": "user", "content": NOTE})
        loop._persist_note(NOTE)
        loop._trace.event("stable_prefix", "thinking step: a note closes the request, so the history renders the same "
                                           "with thinking on and off", problem=False)
        return True
    except Exception as exc:                               # a help, never a reason to fail the step
        logger.debug("stable_prefix note not added: %s", exc)
        return False


__all__ = ["NOTE", "before_call", "needs_note", "wanted"]
