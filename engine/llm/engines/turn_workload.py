"""
What a chat turn asks of an engine, for the total-time selector (RT-6, engines.total_time_selector; imported by the
chat turn's preparation only with the switch on): the kind of task, the prompt's tokens, the tokens it will write and
the model calls it will make, the capabilities it needs, and how many turns the chat is likely to stay on the model.

  task      agents (a custom agent's turn), coding, rag (documents, attachments), reasoning (thinking, deep effort),
            tools (a multi-step task) or chat, from what the preparation already decided (no model call)
  prompt    the request the chat last sent to its model (agents/chat/context_usage.py, handed in by the chat turn:
            system, memories, documents,
            history, the tools' size) plus the new message, by the context builder's own estimate (the per-model
            correction learned from the engine's real counts applied); a chat with no such request (a new chat, a
            restart): its stored messages plus the leanest prompt this model was recently sent (system + tools),
            BASE_TOKENS when none. "fresh" is the part an engine holding the chat's prefix must still read: the new
            message, its attachments and the last answer
  output    the median tokens written per turn (every model call of the turn) by the last turns of the same kind in
            the live metrics (each record carries its turn and kind, turn_route.attribution), with the median number
            of calls; TURN_TOKENS (400) and one call while fewer than MIN_TURNS such turns were seen
  turns     k of total_time.py: 1 for a new chat, then 1 + the turns before, up to total_time.AMORTISE_TURNS (the same
            chat keeps the same model: the next turn finds the engine warm)

Cost: the estimate of the last request's messages is kept per chat until that request changes (the long texts'
character counts are cached by the context builder too); the rest is a pass over at most 200 records.
"""

from __future__ import annotations

import statistics
import time
from typing import Any, Iterable

from engine.llm.engines import total_time as tt


TURN_TOKENS = 400                       # proposals.TURN_TOKENS: the fallback without history
MIN_TURNS = 3
MAX_TURNS = 30                          # the most recent turns of a kind read
BASE_TOKENS = 3000                      # system prompt + tools of a chat never measured (no request, no record)
TOKENS_PER_ATTACHMENT = 800             # context_builder.TOKENS_PER_IMAGE: a picture, or a document's excerpts
_SIZES: dict[str, tuple[int, int]] = {}  # chat -> (id of its last request, its estimate)
MAX_CHATS = 64


def task_kind(request: Any, *, agent: Any = None, coding: bool = False, complex_task: bool = False) -> str:
    if agent is not None:
        return tt.AGENTS
    if coding or getattr(request, "turn_kind", None) == "coding":
        return tt.CODING
    if (getattr(request, "attachment_ids", None) or getattr(request, "documents_only", False)
            or getattr(request, "knowledge_collection", None) is not None):
        return tt.RAG
    if getattr(request, "think", False) or getattr(request, "effort", "") in ("deep", "heavy"):
        return tt.REASONING
    return tt.TOOLS if complex_task else tt.CHAT


def needs(request: Any, info: Any) -> tuple[str, ...]:
    """The capabilities of the turn's model that the turn will use (an engine lacking one cannot serve it)."""
    have = set(getattr(info, "capabilities", None) or [])
    found = ["tools"] if "tools" in have and getattr(request, "fixed_tools", None) != [] else []
    if getattr(request, "attachment_ids", None) and "vision" in have:
        found.append("vision")
    if "thinking" in have and (getattr(request, "think", False) or getattr(request, "effort", "") in ("deep", "heavy")):
        found.append("thinking")
    return tuple(found)


# ---------------------------------------------------------------------------------------------- the prompt
def _estimate(messages: Iterable[dict]) -> int:
    from engine.llm.context.context_builder import estimate_tokens

    return sum(estimate_tokens(message) for message in messages)


def _last_request(conversation: str, snapshot: Any) -> tuple[int, str]:
    """(tokens, "") of the chat's last request to its model (`snapshot`: context_usage.latest, the chat turn reads
    it); (0, why) when there is none."""
    if snapshot is None or not conversation:
        return 0, "no request of this chat yet"
    key = id(snapshot)
    cached = _SIZES.get(conversation)
    if cached is None or cached[0] != key:
        cached = (key, _estimate(snapshot.messages) + int(getattr(snapshot, "tools_tokens", 0) or 0))
        _SIZES.pop(conversation, None)
        _SIZES[conversation] = cached
        while len(_SIZES) > MAX_CHATS:
            _SIZES.pop(next(iter(_SIZES)))
    return cached[1], ""


def _leanest(model: str, records: list[dict]) -> int:
    found = [int(r["prompt_tokens"]) for r in records if r.get("client") == "chat" and r.get("prompt_tokens")
             and model in (r.get("model"), r.get("requested_model"))]
    return min(found) if found else 0


def prompt(conversation: str, model: str, messages: list, text: str, attachments: int,
           records: list[dict], last_request: Any = None) -> tuple[int, int, str]:
    """(prompt tokens, fresh tokens, source) of this turn (module docstring)."""
    from engine.llm.context.context_builder import estimate_text_tokens, scaled_tokens

    new = estimate_text_tokens(text or "") + TOKENS_PER_ATTACHMENT * max(0, attachments)
    answer = next((m for m in reversed(messages or []) if m.get("role") == "assistant"), None)
    fresh = new + (_estimate([answer]) if answer is not None else 0)
    last, _ = _last_request(conversation, last_request)
    if last:
        total, source = last + fresh, "the chat's last request + the new message"
    else:
        base = _leanest(model, records)
        stored = _estimate(m for m in messages or [] if m.get("role") in ("user", "assistant"))
        total = (base or BASE_TOKENS) + max(stored, new)
        source = "stored messages + " + ("the model's leanest recent prompt" if base else f"{BASE_TOKENS} assumed")
    return scaled_tokens(total, model), scaled_tokens(fresh, model), source


# ---------------------------------------------------------------------------------------------- the output
def output(task: str, records: Iterable[dict]) -> tuple[int, int, str]:
    """(tokens written per turn, model calls per turn, source) for a turn of `task` (module docstring)."""
    turns: dict[Any, list[int]] = {}
    for record in records:
        if record.get("task_kind") != task or record.get("client") != "chat" or not record.get("turn"):
            continue
        found = turns.setdefault(record["turn"], [0, 0])
        found[0] += int(record.get("generated_tokens") or 0)
        found[1] += 1
    recent = [row for row in list(turns.values())[-MAX_TURNS:] if row[0] > 0]
    if len(recent) < MIN_TURNS:
        return TURN_TOKENS, 1, f"{TURN_TOKENS} assumed ({len(recent)} {task} turns seen)"
    return (int(statistics.median(row[0] for row in recent)), max(1, round(statistics.median(row[1] for row in recent))),
            f"median of the last {len(recent)} {task} turns")


def records() -> list[dict]:
    """The live metrics' records, oldest first (none when the module was never loaded: nothing measured yet)."""
    import sys

    module = sys.modules.get("engine.llm.speeds.inference_metrics")
    return list(module.metrics().records) if module is not None else []


def of_turn(turn: Any, request: Any, messages: list, *, coding: bool = False, last_request: Any = None
            ) -> tt.Workload:
    """The workload of the chat turn being prepared: engine/agents/chat/turn_phases/prepare.py hands in the chat's
    messages, its coding detection and the chat's last request (agents/chat/context_usage.latest); this layer imports
    none of them."""
    started = time.perf_counter()
    conversation = str(getattr(turn, "conversation_id", "") or "")
    found = records()
    task = task_kind(request, agent=getattr(turn, "agent_def", None), coding=coding,
                     complex_task=bool(getattr(turn, "complex_task", False)))
    model = getattr(turn.model, "name", "")
    tokens, fresh, prompt_source = prompt(conversation, model, messages, getattr(turn, "user_text", "") or "",
                                          len(getattr(request, "attachment_ids", None) or ()), found, last_request)
    written, calls, output_source = output(task, found)
    before = max(0, sum(1 for m in messages if m.get("role") == "user") - 1)
    work = tt.Workload(task=task, conversation=conversation, prompt_tokens=tokens, fresh_tokens=fresh,
                       output_tokens=written, calls=calls, turns=min(tt.AMORTISE_TURNS, 1 + before),
                       needs=needs(request, turn.model),
                       sources={"prompt": prompt_source, "output": output_source,
                                "turns": f"{before} turns before in this chat"})
    work.sources["cost_us"] = f"{(time.perf_counter() - started) * 1e6:.0f}"
    return work


__all__ = ["BASE_TOKENS", "MIN_TURNS", "TURN_TOKENS", "needs", "of_turn", "output", "prompt", "records", "task_kind"]
