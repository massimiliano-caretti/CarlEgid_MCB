"""
Fast mode on the SAME model: a per-chat switch ("/fast", conversations.fast_mode) that keeps the chat's chosen model
and makes its turns answer sooner, instead of moving to a smaller model.

What a fast-mode turn changes (and nothing else):
  - no thinking: the request's think is off and the thinking mode of the turn is NEVER (adaptive_thinking.think_mode),
    so the reply reserve has no room for thinking either (context_builder.reserve: THINKING_REPLY_TOKENS less);
  - coding turns use the lean harness profile (engine/agents/strategy/harness_profile.py: short prompt, few model
    calls, context prepared by code) unless the request names a profile;
  - verification at most "light" (diagnostics, tests, one fix round) unless the request names a level; a project's
    own verification override still wins (review/levels.py);
  - a short conversation turn may take a parallel request slot of the busy model when the beside lane is on
    (server.light_lane_beside: slot; engine/llm/residency/beside_lane.py), without the light turn's word limit.

The "fast" EFFORT is different and stays as it is: it may route the turn to the router's fast (smaller) model, caps the
steps and skips the initial analysis; fast mode never changes the model, the effort or the step limit. Both can be on.
Off (the default) the request is left untouched: turns are byte-identical to before.
"""

from __future__ import annotations

from typing import Any

from engine.agents.strategy import harness_profile

FAST_VERIFICATION = "light"


def enabled(request: Any, conversation: dict | None) -> bool:
    """The chat's switch (or a request that asks for it, e.g. a client without the chat switch)."""
    return bool(getattr(request, "fast_mode", False) or (conversation or {}).get("fast_mode"))


def apply(request: Any, conversation: dict | None) -> bool:
    """Sets the fast-mode options of the turn on the request (see the module docstring); False: nothing changed."""
    if not enabled(request, conversation):
        return False
    request.fast_mode = True
    request.think = False
    if not request.harness:
        request.harness = harness_profile.LEAN
    if request.verification is None:
        request.verification = FAST_VERIFICATION
    else:
        request.verification = harness_profile.capped_level(request.verification)
    return True
