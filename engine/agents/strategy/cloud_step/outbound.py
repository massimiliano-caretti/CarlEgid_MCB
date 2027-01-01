"""
Every request of the cloud step, as it leaves (the remote backend's `watch`, engine/llm/backends/openai_compatible/
backend.py): the budget checked first, the messages masked, then, once the provider answered, the tokens it reported
counted and priced, the call shown on a card, logged and added to the turn's badge.

  CloudWatch.outgoing(model, messages, tools, options)  -> (the messages to send, a ticket or None)
  CloudWatch.finished(ticket, final)                    -> the fields added to the final chunk (cloud_cost...)
  CloudWatch.failed(ticket, error)                      the call failed after leaving: card, log, cost estimated
Only a request of the turn's ACTIVE cloud step to its own model is touched; any other request (a remote model the
owner picked for a chat) passes unchanged, as before.

Masking (the expert calls' Scrubber, engine/agents/strategy/expert_call/payload.py): secrets masked and the home
folder written "~" in every text of every message (contents, reasoning, tool-call arguments); in a chat that read
health / legal / financial files the personal identifiers are masked too. The card of a call shows what is new since
the previous call (a step extends the previous request), the first call's card the whole request.

Counting: the provider's usage (prompt_eval_count / eval_count of the final chunk); when it reported none the tokens
are estimated (the request's estimated prompt, the most the answer could hold: never under-counted) and the card says
so. A call that failed after leaving is counted with its estimated input.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any

from engine.core import stream_events
from engine.core.ids import new_id, utc_now_iso

from engine.agents.strategy.cloud_step import config, ledger

logger = logging.getLogger(__name__)

LOG_FILE = "expert_calls.jsonl"          # the one log of what left this computer (expert calls and the cloud step)
MAX_CACHED_TEXTS = 2048
MAX_CARD_TEXT = 6000                     # characters of one message shown on a card (the count says the whole size)


def _active_step(model: str) -> Any:
    from engine.agents.loop.remote_gate import current_turn
    from engine.agents.strategy.cloud_step.step import STEP_ATTRIBUTE

    step = getattr(current_turn(), STEP_ATTRIBUTE, None)
    return step if step is not None and step.owns(model) else None


class CloudWatch:
    """Injected into the remote backend (engine/app/container.py): see the module docstring."""

    async def outgoing(self, model: str, messages: list[dict], tools: list[dict] | None = None,
                       options: dict | None = None) -> tuple[list[dict], Any]:
        step = _active_step(model)
        if step is None:
            return messages, None
        return await step.calls.outgoing(messages, tools, options)

    async def finished(self, ticket: Any, final: dict) -> dict:
        if ticket is None:
            return {}
        return await ticket.calls.finished(ticket, final)

    async def failed(self, ticket: Any, error: BaseException) -> None:
        if ticket is not None:
            await ticket.calls.failed(ticket, error)


class Ticket:
    """One call of the cloud step on its way: what was sent and the card it will get."""

    __slots__ = ("calls", "card", "estimated_input", "output_limit")

    def __init__(self, calls: "CloudCalls", card: dict, estimated_input: int, output_limit: int):
        self.calls, self.card, self.estimated_input, self.output_limit = calls, card, estimated_input, output_limit


class CloudCalls:
    """The calls of one turn's cloud step (owned by the CloudStep): masking cache, previous request, totals."""

    def __init__(self, step: Any):
        self.step = step
        self.sent: list[dict] = []                    # the masked messages of the previous call
        self.count = 0
        self.main_steps = 0                           # calls of the agent loop itself (not side calls)
        self.input_tokens = self.output_tokens = 0
        self.cost = 0.0
        self.estimated = False
        self.last_bound = 0.0                         # the most the last call could cost (the next one costs more)
        self.spent_today: float | None = None         # today's spend after the last call (the badge's meter)
        self._masked: dict[str, tuple[str, int]] = {}

    # ------------------------------------------------------------------ masking
    def _text(self, value: str, scrubber: Any) -> str:
        cached = self._masked.get(value)
        if cached is None:
            from engine.security.privacy.sensitive import mask_identifiers

            before = scrubber.hits
            text = scrubber.text(value)
            if self.step.categories:
                masked = mask_identifiers(text)
                text, scrubber.hits = masked.text, scrubber.hits + masked.total
            cached = (text, scrubber.hits - before)
            if len(self._masked) >= MAX_CACHED_TEXTS:
                self._masked.clear()
            self._masked[value] = cached
        else:
            scrubber.hits += cached[1]
        return cached[0]

    def _value(self, value: Any, scrubber: Any) -> Any:
        if isinstance(value, str):
            return self._text(value, scrubber)
        if isinstance(value, dict):
            return {key: self._value(item, scrubber) for key, item in value.items()}
        if isinstance(value, list):
            return [self._value(item, scrubber) for item in value]
        return value

    def mask(self, messages: list[dict]) -> tuple[list[dict], int]:
        """The messages as they may leave (images and ids untouched) and how many things were masked."""
        from engine.agents.strategy.expert_call.payload import Scrubber

        scrubber = Scrubber(extra_secrets=self.step.secrets())
        masked = []
        for message in messages:
            copy = dict(message)
            for key in ("content", "thinking"):
                if isinstance(copy.get(key), str):
                    copy[key] = self._text(copy[key], scrubber)
            if copy.get("tool_calls"):
                copy["tool_calls"] = self._value(copy["tool_calls"], scrubber)
            masked.append(copy)
        return masked, scrubber.hits

    # ------------------------------------------------------------------ one call
    async def outgoing(self, messages: list[dict], tools: list[dict] | None,
                       options: dict | None) -> tuple[list[dict], Ticket]:
        from engine.llm.context.call_context import estimated_prompt_tokens
        from engine.llm.residency import warm_state

        step = self.step
        estimate = estimated_prompt_tokens(messages, tools)
        limit = int((options or {}).get("num_predict") or 0) or config.OUTPUT_ALLOWANCE
        bound = config.cost(step.price, estimate, limit)
        await step.check_budget(bound)                                         # raises: nothing is sent
        self.last_bound = bound
        masked, hits = self.mask(messages)
        new = masked[len(self.sent):] if self.sent and masked[:len(self.sent)] == self.sent else masked
        self.sent = masked
        self.count += 1
        main = warm_state.is_main_call()
        self.main_steps += int(main)
        texts = [(str(m.get("role") or ""), _shown_text(m)) for m in new]
        shown = [{"role": role, "content": _cut(text)} for role, text in texts]
        card = {"id": f"cloud-{new_id()}", "kind": "expert_call", "role": "cloud_step", "trigger": "cloud",
                "detail": step.reason, "endpoint": step.destination, "model": step.model, "messages": shown,
                "chars_sent": sum(len(text) for _, text in texts), "secrets_masked": hits, "at": utc_now_iso(),
                "call": self.count, "main_step": main, "whole_request": new is masked, "reply": "", "error": ""}
        return masked, Ticket(self, card, estimate, limit)

    async def finished(self, ticket: Ticket, final: dict) -> dict:
        reported_in, reported_out = int(final.get("prompt_eval_count") or 0), int(final.get("eval_count") or 0)
        estimated = not reported_in or not reported_out
        input_tokens = reported_in or ticket.estimated_input
        output_tokens = reported_out or ticket.output_limit      # not reported: the most it could have written
        cost = await self._count(ticket, input_tokens, output_tokens, estimated)
        return {"cloud_step": True, "cloud_cost": cost, "cloud_currency": self.step.currency}

    async def failed(self, ticket: Ticket, error: BaseException) -> None:
        if isinstance(error, (GeneratorExit, asyncio.CancelledError)):
            ticket.card["error"] = "stopped"
        else:
            ticket.card["error"] = f"{type(error).__name__}: {error}"[:500]
        await self._count(ticket, ticket.estimated_input, 0, True)

    async def _count(self, ticket: Ticket, input_tokens: int, output_tokens: int, estimated: bool) -> float:
        step = self.step
        cost = config.cost(step.price, input_tokens, output_tokens)
        day = await asyncio.to_thread(ledger.add, step.data_dir, model=step.model, currency=step.currency,
                                      input_tokens=input_tokens, output_tokens=output_tokens, cost=cost,
                                      new_turn=self.count == 1 and not self.input_tokens, estimated=estimated)
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.cost = round(self.cost + cost, 6)
        self.estimated = self.estimated or estimated
        self.spent_today = day.get("spent")
        ticket.card.update({"input_tokens": input_tokens, "output_tokens": output_tokens, "cost": cost,
                            "currency": step.currency, "estimated": estimated, "spent_today": day.get("spent"),
                            "budget": step.budget})
        self.log(ticket.card)
        step.badge()
        try:
            await step.context.emit(stream_events.attachment(dict(ticket.card)))
        except Exception as exc:
            logger.debug("Cloud call card not shown: %s", exc)
        return cost

    def log(self, record: dict) -> None:
        """data/expert_calls.jsonl (owner-only file): what was sent (already masked), the tokens and the cost."""
        try:
            path = Path(str(self.step.data_dir)) / LOG_FILE
            path.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(descriptor, "a", encoding="utf-8") as handle:
                handle.write(json.dumps({**record, "conversation_id": self.step.conversation_id},
                                        ensure_ascii=False) + "\n")
        except OSError as exc:
            logger.warning("Cloud call not logged: %s", exc)


def _cut(text: str) -> str:
    if len(text) <= MAX_CARD_TEXT:
        return text
    return f"{text[:MAX_CARD_TEXT]}\n[... {len(text) - MAX_CARD_TEXT} more characters]"


def _shown_text(message: dict) -> str:
    """A message's text for the card: its content, then its tool calls as name(arguments)."""
    parts = [str(message.get("content") or "")] if message.get("content") else []
    for call in message.get("tool_calls") or []:
        function = (call or {}).get("function") or call or {}
        arguments = function.get("arguments")
        text = arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False, default=str)
        parts.append(f"{function.get('name') or '?'}({text})")
    return "\n".join(parts)


__all__ = ["CloudCalls", "CloudWatch", "LOG_FILE", "Ticket"]
