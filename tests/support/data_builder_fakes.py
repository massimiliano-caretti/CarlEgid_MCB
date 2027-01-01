"""
Fakes of the synthetic data builder's ports (engine/domains/science/mlresearch/data_builder): a scripted model that
never calls a server (its answers follow the request: a judge's JSON, a schema's object, a text that differs per row
seed), a sandbox runner that checks Python in this process ONLY in tests, and a recipe builder.
"""

from __future__ import annotations

import asyncio
import json
from typing import Callable

from engine.domains.science.mlresearch.data_builder.model_port import ModelReply


def _object_for(schema: dict, seed: int) -> dict:
    properties = schema.get("properties") or {}
    if set(properties) == {"score", "reason"}:
        return {"score": properties["score"].get("maximum", 5), "reason": "faithful"}
    return {name: (seed % 97 if spec.get("type") in ("number", "integer") else f"{name} {seed}")
            for name, spec in properties.items()}


class FakeModels:
    """ModelPort without a server: answers made from the request, every call recorded."""

    def __init__(self, answer: Callable[[list[dict], dict | None, dict], str] | None = None, slots: int = 1,
                 delay_s: float = 0.0) -> None:
        self.answer, self.slots, self.delay_s = answer, slots, delay_s
        self.calls: list[dict] = []
        self.waiting = False
        self.in_flight = self.most_in_flight = 0

    def resolve(self, name: str, allow_remote: bool) -> str:
        return name or "fake-model"

    def concurrency(self, model: str) -> int:
        return self.slots

    async def chat(self, model: str, messages: list[dict], options: dict, schema: dict | None = None) -> ModelReply:
        self.calls.append({"model": model, "messages": messages, "options": options, "schema": schema})
        self.in_flight += 1
        self.most_in_flight = max(self.most_in_flight, self.in_flight)
        try:
            if self.delay_s:
                await asyncio.sleep(self.delay_s)
            if self.answer is not None:
                text = self.answer(messages, schema, options)
            elif schema is not None:
                text = json.dumps(_object_for(schema, int(options.get("seed") or 0)))
            else:
                text = f"answer {int(options.get('seed') or 0) % 1_000_003} to {messages[-1]['content'][:60]}"
        finally:
            self.in_flight -= 1
        return ModelReply(text, 10, 5, self.delay_s)


class InProcessChecks:
    """CheckBatcher stand-in for the unit tests of the pipeline (the real sandboxed one has its own tests)."""

    def __init__(self) -> None:
        self.batches = 0

    async def check(self, language: str, code: str, timeout_s: float, value, row: dict) -> dict:
        namespace: dict = {}
        exec(compile(code, "<check>", "exec"), namespace)      # noqa: S102 - test-only stand-in
        verdict = namespace["check"](value, row)
        ok, reason = verdict if isinstance(verdict, tuple) else (verdict, "")
        return {"ok": bool(ok), "reason": str(reason)}


def recipe(blocks: list[dict], output: dict | None = None, **top) -> dict:
    return {"name": top.pop("name", "test_recipe"), "rows": top.pop("rows", 6), "seed": top.pop("seed", 1),
            "blocks": blocks, "output": output or {"format": "messages", "user": "{{ q }}", "assistant": "{{ a }}"},
            **top}
