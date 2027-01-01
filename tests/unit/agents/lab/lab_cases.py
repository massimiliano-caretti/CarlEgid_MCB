"""Scripted lab cases and helpers shared by the lab's tests (LAB-1)."""

from __future__ import annotations

import asyncio
import copy

from engine.agents.chat.runner import ChatRunner
from engine.agents.lab import gate

TEXT_CASE = {"format": 1, "id": "text-answer", "title": "A plain answer", "expect": "not_worse",
             "source": {"request": "What is the capital of France?", "options": {"effort": "fast", "language": "en"}},
             "script": [{"content": "Paris is the capital of France."}]}
WRITE_CASE = {"format": 1, "id": "write-and-read", "title": "Write a file, then read it back", "expect": "not_worse",
              "source": {"request": "Write notes.txt with 'hello lab' and read it back",
                         "options": {"effort": "fast", "language": "en"}},
              "script": [{"tool_calls": [{"name": "write_file", "arguments": {"path": "notes.txt",
                                                                              "content": "hello lab\n"}}]},
                         {"tool_calls": [{"name": "read_file", "arguments": {"path": "notes.txt"}}]},
                         {"content": "notes.txt says: hello lab"}]}


def case(base: dict, **changes) -> dict:
    made = copy.deepcopy(base)
    made.update(changes)
    return made


def recorded(services, *cases: dict) -> list[dict]:
    """The cases with their baselines recorded on this engine (as `check_lab_gate.py --record` does)."""
    runner = ChatRunner(services)

    async def scenario():
        return [case(c, baseline=await gate.record_baseline(services, runner, c)) for c in cases]

    return asyncio.run(scenario())


def run_gate(services, cases: list[dict], previous: dict | None = None) -> list[dict]:
    runner = ChatRunner(services)
    return asyncio.run(gate.run(services, runner, cases, previous or {}, "g1"))
