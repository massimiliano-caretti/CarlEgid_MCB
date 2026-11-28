"""
Scripted model, fake tools and the offline chat runner of the reliability-fix tests
(tests/unit/agents/review/test_reliability_*.py): tool outputs, a model that follows a script of chunks, a
sequence tool, a side-effecting deploy tool, the offline ChatRunner services and SSE readers.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.framework.base import Tool, ToolResult

MODEL = "m-test"
FAIL_OUTPUT = ("Tests (pytest): THERE ARE FAILURES - 0 passed, 1 failed, 0 errors, 0 skipped\nCommand: pytest\n\n"
               "[1] tests/test_calc.py::test_div\nE   ZeroDivisionError: division by zero")
PASS_OUTPUT = "Tests (pytest): ALL PASSED - 3 passed, 0 failed, 0 errors, 0 skipped\nCommand: pytest"
TARGETED_OUTPUT = ("Tests (pytest): ALL PASSED - 1 passed, 0 failed, 0 errors, 0 skipped\nCommand: pytest tests/test_a.py\n"
                   "Target: tests/test_a.py")
EMPTY_OUTPUT = "Tests (pytest): ALL PASSED - 0 passed, 0 failed, 0 errors, 0 skipped\nCommand: pytest"
SCRIPT = "import calc\n\nvalues = [1, 2, 3]\nfor v in values:\n    print(calc.div(v, 1))\nprint('ok')\n"


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# Helpers: scripted model, fake tools, offline chat runner
# --------------------------------------------------------------------------- #

class ScriptedModel:
    """Each call returns the next chunk list of the script; afterwards a plain final answer."""

    def __init__(self, scripts=None):
        self.scripts = list(scripts or [])
        self.calls: list[list[dict]] = []

    def __call__(self, model, messages, tools=None, think=None, options=None):
        self.calls.append([dict(m) for m in messages])
        script = self.scripts.pop(0) if self.scripts else [final_chunk("Done.")]

        async def stream():
            for chunk in script:
                if callable(chunk):
                    await chunk()
                else:
                    yield chunk
        return stream()


def call_chunk(name, arguments):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}, "done": True}


def final_chunk(text):
    return {"message": {"content": text}, "done": True, "prompt_eval_count": 100, "eval_count": 20, "done_reason": "stop"}


class SequenceTool(Tool):
    """A tool whose results follow a list (the last one repeats)."""
    group = "code"

    def __init__(self, name, results, read_only=False):
        self.name, self.results, self.read_only = name, list(results), read_only
        self.description = f"fake {name}"
        self.input_schema = {"type": "object", "properties": {}, "required": []}
        self.runs = 0

    async def run(self, arguments, context):
        output, ok = self.results[min(self.runs, len(self.results) - 1)]
        self.runs += 1
        return ToolResult(output=output, ok=ok)


class DeployTool(Tool):
    """A tool with side effects (not read-only)."""
    name = "deploy"
    description = "Deploys the app"
    input_schema = {"type": "object", "properties": {"target": {"type": "string"}}, "required": []}

    def __init__(self, block: asyncio.Event | None = None, started: asyncio.Event | None = None):
        self.runs, self.block, self.started = 0, block, started

    async def run(self, arguments, context):
        self.runs += 1
        if self.started is not None:
            self.started.set()
        if self.block is not None:
            await self.block.wait()                         # the power goes off here
        return ToolResult(output=f"deployed to {arguments.get('target')}")


def offline(services, scripts, tools):
    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192)
    scripted = ScriptedModel(scripts)

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def select(*args, **kwargs):
        return list(tools)

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    async def side_question(*args, **kwargs):
        return {"content": ""}

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.ollama.chat_stream = scripted
    services.ollama.chat = side_question
    services.ollama.embed = nothing
    return scripted


async def drain(stream, on_permission=None):
    events = []
    async for sse in stream:
        event = json.loads(sse[6:])
        events.append(event)
        if event["type"] == "permission_request" and on_permission is not None:
            on_permission(event)
    return events


async def read_until(stream, event_type):
    events = []
    while True:
        event = json.loads((await stream.__anext__())[6:])
        events.append(event)
        if event["type"] == event_type:
            return events


def user_texts(calls):
    return [str(m.get("content") or "") for messages in calls for m in messages]


def assert_clean(*turns):
    for events in turns:
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
