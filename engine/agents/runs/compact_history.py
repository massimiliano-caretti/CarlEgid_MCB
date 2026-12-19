"""
A compact history for a program request (agent.program_request_compact_context, off until the owner's A/B).

Live 2026-11-25 (a person's chat): "draw a snowy mountain by writing it in python" was sent with the chat's whole
window, 157 messages of personal talk (34k prompt tokens, the context grown to 61k and a reload) that a program does not
need. For a PROGRAM request (engine/coding/turn/program_request.py) in a chat without a code folder the turn's requests
carry only:

  - the request of the turn and everything after it (the turn's own steps, notes and tool results), and
  - before it, at most `turns` earlier exchanges (an exchange starts at a user message), the newest first, while their
    messages stay within `tokens` (estimated): enough for "like the one before, but bluer";

through the same ContextBuilder conversion and block policy, on a window of the TURN's own (WindowState kept here, so
the steps of the turn stay byte-exact prefix extensions of one another). The chat's own window state is never read
or moved: the next ordinary turn sees its history exactly as before. NOTE goes in the turn note (recall_context brings
back what was left out).

  anchor_seq(history, request_id, turns, tokens)   pure: the seq of the first message kept
  CompactHistory                                   the turn's choice: limits, the fixed anchor, its own window
  build(transcript, compact, system, model, ...)   the messages of one request
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from engine.llm.context.context_builder import WindowState, estimate_text_tokens

NOTE = ("[Only the last exchanges of this chat are in this request, the rest is left out: it asks for a program. "
        "recall_context brings back an earlier part if you need it.]")


# --------------------------------------------------------------------------- #
# Where the compact history starts
# --------------------------------------------------------------------------- #

def _tokens(stored: dict) -> int:
    calls = stored.get("tool_calls")
    return estimate_text_tokens(str(stored.get("content") or "")) + (
        estimate_text_tokens(json.dumps(calls, ensure_ascii=False, default=str)) if calls else 0)


def anchor_seq(history: list[dict], request_id: str | None, turns: int, tokens: int) -> float | None:
    """The seq of the first message kept (None: an empty history). The request is the message `request_id`, else the
    last user message that is not a step note; earlier exchanges are added whole while they fit `tokens`."""
    asked = [index for index, stored in enumerate(history) if stored.get("role") == "user" and not stored.get("step_note")]
    if not history or not asked:
        return history[0]["seq"] if history else None
    start = next((index for index in asked if history[index].get("id") == request_id), asked[-1])
    earlier = [index for index in asked if index < start][::-1][:max(0, int(turns))]
    used, kept = 0, start
    for index in earlier:
        size = sum(_tokens(stored) for stored in history[index:kept])
        if used + size > max(0, int(tokens)):
            break
        used, kept = used + size, index
    return history[kept]["seq"]


# --------------------------------------------------------------------------- #
# The turn's compact window
# --------------------------------------------------------------------------- #

@dataclass
class CompactHistory:
    turns: int
    tokens: int
    anchor: float | None = None                       # fixed at the first build of the turn
    state: WindowState = field(default_factory=WindowState)


def for_turn(settings: Any, program: bool, project_open: bool, plan: bool) -> CompactHistory | None:
    """The turn's CompactHistory when the switch is on and the turn is a program request outside a code folder."""
    agent = getattr(settings, "agent", None)
    if not (program and not project_open and not plan and getattr(agent, "program_request_compact_context", False)):
        return None
    return CompactHistory(int(getattr(agent, "program_request_compact_turns", 3)),
                          int(getattr(agent, "program_request_compact_tokens", 6000)))


async def build(transcript: Any, compact: CompactHistory, system_prompt: str, model: Any, num_ctx: int | None,
                reserved_tokens: int, turn_start: bool) -> list[dict]:
    """The request's messages: the system prompt, then the compact history through the context builder."""
    history = transcript._history()
    if compact.anchor is None:
        compact.anchor = anchor_seq(history, getattr(transcript, "_request_message_id", None), compact.turns,
                                    compact.tokens)
    recent = [stored for stored in history if compact.anchor is None or stored["seq"] >= compact.anchor]
    builder = transcript._services.context_builder
    budget = builder.history_budget(model, system_prompt, num_ctx,
                                    cap=int(getattr(transcript, "context_cap", 0) or 0)) - reserved_tokens
    split = await builder.convert_and_split(recent, model, budget, turn_start=turn_start, window=compact.state,
                                            **transcript.reasoning_argument())
    return [{"role": "system", "content": system_prompt}, *split.kept]


__all__ = ["NOTE", "CompactHistory", "anchor_seq", "for_turn", "build"]
