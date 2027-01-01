"""
Model access of the pipeline: one structured question at a time (a system prompt, a user message, a JSON schema).

  OllamaGateway(client, model, ...)  CarlEgid's Ollama client (services.ollama in a chat; a new OllamaClient in the
                                     standalone MCP server): Ollama's `format` constrains decoding to the schema,
                                     then engine/coding/assist/structured.py ask_json validates and retries once
  StubGateway(answer)                tests: answer(kind, system, user, schema) -> dict | None, no model at all

Every call is timed and counted per pass (`calls`), so the report's `method` can show where the time went.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol


@dataclass
class CallLog:
    kind: str
    seconds: float
    ok: bool


class Gateway(Protocol):
    model: str
    calls: list[CallLog]

    async def ask(self, kind: str, system: str, user: str, schema: dict, *, max_tokens: int = 1200) -> dict | None:
        ...


@dataclass
class OllamaGateway:
    client: Any
    model: str
    num_ctx: int = 8192
    temperature: float = 0.1
    retries: int = 1
    seed: int | None = 7
    calls: list[CallLog] = field(default_factory=list)

    async def ask(self, kind: str, system: str, user: str, schema: dict, *, max_tokens: int = 1200) -> dict | None:
        from engine.coding.assist.structured import ask_json

        options: dict = {"temperature": self.temperature, "num_predict": max_tokens, "num_ctx": self.num_ctx}
        if self.seed is not None:
            options["seed"] = self.seed                    # repeatable analyses of the same text
        started = time.monotonic()
        data = await ask_json(self.client, self.model, [{"role": "system", "content": system},
                                                        {"role": "user", "content": user}],
                              schema, options, retries=self.retries, think=False)
        self.calls.append(CallLog(kind, time.monotonic() - started, data is not None))
        return data


@dataclass
class StubGateway:
    answer: Callable[[str, str, str, dict], dict | None]
    model: str = "stub"
    calls: list[CallLog] = field(default_factory=list)

    async def ask(self, kind: str, system: str, user: str, schema: dict, *, max_tokens: int = 1200) -> dict | None:
        data = self.answer(kind, system, user, schema)
        self.calls.append(CallLog(kind, 0.0, data is not None))
        return data


def timings(gateway: Gateway | None) -> dict[str, dict[str, float]]:
    """kind -> {calls, failed, seconds} of the gateway's calls so far."""
    summary: dict[str, dict[str, float]] = {}
    for call in getattr(gateway, "calls", None) or []:
        row = summary.setdefault(call.kind, {"calls": 0, "failed": 0, "seconds": 0.0})
        row["calls"] += 1
        row["failed"] += 0 if call.ok else 1
        row["seconds"] = round(row["seconds"] + call.seconds, 2)
    return summary
