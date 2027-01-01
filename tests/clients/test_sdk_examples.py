"""
The runnable examples of carlegid-sdk (integrations/python-client/examples, page EXAMPLES.md) against the in-memory
engine of the clients' tests (no server, no socket, no model):
  - every example compiles, has its docstring and a main(argv, transport) and is named on EXAMPLES.md;
  - run_task: one turn, its answer and numbers, exit code 0 (1 on an error event);
  - stream_events: the messages as text, two turns in ONE chat (the second turn sent with the first one's id);
  - approve_step: the callback allows reads and the listed test commands, denies the rest, never approves a
    destructive request (left to the owner; denied when unattended), and the engine gets exactly those answers;
  - batch: every task its own chat, never more than `parallel` running at once, a failing task does not stop the
    others, the report file;
  - every request the examples send is a declared route of the SDK (tests/clients/test_sdk_public_api.py ROUTES);
  - the page's own fake engine ("Testing your own script without CarlEgid") runs as written.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import py_compile
import sys
import threading
import time
from pathlib import Path

import pytest

from tests.clients.test_sdk_public_api import route_of
from tests.support.in_memory_engine import InMemoryEngine

from carlegid_sdk import (AssistantMessage, CarlEgidOptions, ErrorMessage, PermissionRequest, RawEvent,
                          ResultMessage, StatusMessage, SystemMessage, TextDelta, ToolResult, ToolUse, Usage)

EXAMPLES = Path(__file__).resolve().parents[2] / "integrations" / "python-client" / "examples"
NAMES = ("run_task", "stream_events", "approve_step", "batch")
TOOL_TURN = [{"type": "message_start", "model": "qwen3"},
             {"type": "status", "text": "Reading"},
             {"type": "tool_call", "call_id": "t1", "name": "read_file", "arguments": {"path": "a.txt"}},
             {"type": "tool_result", "call_id": "t1", "name": "read_file", "ok": True, "output": "hello\nworld"},
             {"type": "token", "text": "It says "}, {"type": "token", "text": "hello."},
             {"type": "message_end", "message": {"id": "m1", "content": "It says hello.", "model": "qwen3"}},
             {"type": "activity", "phase": "done", "turn": {"elapsed_s": 2.0, "output_tokens": 9, "steps": 2}}]


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"carlegid_sdk_example_{name}", EXAMPLES / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module                      # dataclasses look their module up while it loads
    spec.loader.exec_module(module)
    return module


class Engine(InMemoryEngine):
    """The in-memory engine with one new chat id per new turn, a little latency and a count of parallel turns."""

    def __init__(self, delay_s: float = 0.0, fail_on: str = ""):
        super().__init__()
        self.delay_s, self.fail_on = delay_s, fail_on
        self.lock = threading.Lock()
        self.running = self.most = self.made = 0

    def stream_chat(self, body, path="/api/chat"):
        with self.lock:
            self.chats.append(body)
            self.running += 1
            self.most = max(self.most, self.running)
            self.made += 0 if body.get("conversation_id") else 1
            chat = body.get("conversation_id") or f"c-new-{self.made}"
        try:
            if self.fail_on and self.fail_on in body["message"]:
                raise ConnectionError("the engine went away")
            yield {"type": "conversation", "conversation": {"id": chat, "title": "x"}}
            for event in self.script:
                time.sleep(self.delay_s)
                yield dict(event)
            yield {"type": "done"}
        finally:
            with self.lock:
                self.running -= 1

    def routes(self) -> set:
        sent = [(method, path) for method, path, _ in self.requests] + [("POST", "/api/chat")] * len(self.chats)
        assert all(route_of(method, path) for method, path in sent), sent
        return {route_of(method, path) for method, path in sent}


def test_every_example_compiles_and_is_on_the_page():
    page = (EXAMPLES.parent / "EXAMPLES.md").read_text(encoding="utf-8")
    for name in NAMES:
        py_compile.compile(str(EXAMPLES / f"{name}.py"), doraise=True)
        module = load(name)
        assert module.__doc__ and callable(module.main) and f"examples/{name}.py" in page
    assert sorted(path.stem for path in EXAMPLES.glob("*.py")) == sorted(NAMES)


def test_run_task(capsys):
    engine = Engine()
    engine.script = list(TOOL_TURN)
    assert load("run_task").main(["What is in a.txt?"], transport=engine) == 0
    out = capsys.readouterr().out
    assert "It says hello." in out and "[chat c-new-1: 2 steps, 9 tokens, 2.0 s]" in out
    engine.script = [{"type": "error", "text": "Model not available"}]
    assert load("run_task").main(["again"], transport=engine) == 1
    assert "Model not available" in capsys.readouterr().err
    assert ("POST", "/api/chat") in engine.routes() and ("GET", "/api/version") in engine.routes()


def test_stream_events_two_turns_in_one_chat():
    module, engine, written = load("stream_events"), Engine(), []
    engine.script = list(TOOL_TURN)
    results = asyncio.run(module.stream(["Read a.txt", "Again"], transport=engine, write=written.append))
    assert [r.conversation_id for r in results] == ["c-new-1", "c-new-1"] and engine.made == 1
    assert engine.chats[0]["conversation_id"] is None and engine.chats[1]["conversation_id"] == "c-new-1"
    text = "".join(written)
    assert "[chat c-new-1]" in text and "-> read_file {'path': 'a.txt'}" in text and "<- read_file: ok hello" in text
    assert "It says hello." in text and "[Reading]" in text and "[done: 2 steps, 9 tokens, 2.0 s]" in text
    engine.routes()


def test_stream_events_describes_every_message():
    describe = load("stream_events").describe
    assert describe(TextDelta(text="hi")) == "hi"
    assert describe(ToolUse(name="run_shell", input={"command": "ls"}, agent="tester")) == \
        "\n-> run_shell (tester) {'command': 'ls'}\n"
    assert describe(ToolResult(name="run_shell", ok=False, output="")) == "<- run_shell: failed \n"
    assert "left to you" in describe(PermissionRequest(summary="Run ls"))
    assert "allow_once" in describe(PermissionRequest(summary="Run ls", decision="allow_once"))
    assert describe(StatusMessage(text="Loading")) == "[Loading]\n" and "boom" in describe(ErrorMessage(text="boom"))
    assert "interrupted" in describe(ResultMessage(interrupted=True, is_error=True, usage=Usage()))
    assert describe(SystemMessage(conversation_id="c1")) == "[chat c1]\n"
    assert describe(AssistantMessage(text="x")) is None and describe(RawEvent(raw={"type": "new"})) is None


def permission(request_id: str, tool: str, command: str = "", **extra) -> dict:
    return {"type": "permission_request", "request_id": request_id, "tool": tool, "arguments": {"command": command},
            "summary": f"{tool} {command}".strip(), "warning": "", "folder": "", **extra}


DIALOGS = [permission("r1", "read_file"), permission("r2", "run_shell", "pytest -q tests/test_calc.py"),
           permission("r3", "run_shell", "pytest-evil"), permission("r4", "run_shell", "curl example.com"),
           permission("r5", "write_file", destructive={"files": ["a.txt"]}), {"type": "token", "text": "Done."}]


def test_approve_step_answers_the_dialogs(capsys):
    module, engine = load("approve_step"), Engine()
    engine.script = list(DIALOGS)
    assert module.main(["Run the tests"], transport=engine) == 0
    assert engine.decisions() == {"r1": "allow_once", "r2": "allow_once", "r3": "deny", "r4": "deny"}
    out = capsys.readouterr().out
    assert "[write_file: write_file -> left to you]" in out and "[5 dialogs; refused: run_shell, run_shell]" in out
    unattended = Engine()
    unattended.script = list(DIALOGS)
    asked, result = asyncio.run(module.approve("Run the tests", CarlEgidOptions(), unattended, unattended=True))
    assert unattended.decisions()["r5"] == "deny" and len(asked) == 5 and "write_file" in result.denied
    assert ("POST", "/api/permissions/{request_id}") in unattended.routes()


@pytest.mark.parametrize("parallel", [1, 2, 3])
def test_batch_runs_each_task_in_its_own_chat(parallel):
    module, engine = load("batch"), Engine(delay_s=0.01)
    engine.script = list(TOOL_TURN)
    prompts = [f"Task {n}" for n in range(6)]
    outcomes = asyncio.run(module.run_batch(prompts, parallel=parallel, transport=engine))
    assert [o.prompt for o in outcomes] == prompts and all(o.ok for o in outcomes)
    assert len({o.conversation_id for o in outcomes}) == 6 and engine.made == 6
    assert engine.most <= parallel and (parallel == 1 or engine.most > 1)
    assert all(body["conversation_id"] is None for body in engine.chats)
    assert outcomes[0].answer == "It says hello." and outcomes[0].steps == 2 and outcomes[0].output_tokens == 9
    with pytest.raises(ValueError):
        asyncio.run(module.run_batch(prompts, parallel=0, transport=engine))
    engine.routes()


def test_batch_command_with_a_failing_task(tmp_path, capsys):
    module, engine = load("batch"), Engine(fail_on="explode")
    engine.script = list(TOOL_TURN)
    tasks = tmp_path / "tasks.txt"
    tasks.write_text("# my tasks\nSummarise a.txt\n\nexplode now\nList the files\n", encoding="utf-8")
    report = tmp_path / "report.json"
    assert module.main([str(tasks), "--parallel", "2", "--allow", "Bash(pytest:*)", "--report", str(report)],
                       transport=engine) == 1
    outcomes = json.loads(report.read_text(encoding="utf-8"))
    assert [o["ok"] for o in outcomes] == [True, False, True]
    assert "ConnectionError: the engine went away" in outcomes[1]["error"]
    assert "2 done, 1 failed" in capsys.readouterr().out
    body = engine.chats[0]
    assert body["permission_rules"] == {"allow": ["Bash(pytest:*)"], "deny": []}


def test_the_pages_fake_engine_runs_as_written():
    page = (EXAMPLES.parent / "EXAMPLES.md").read_text(encoding="utf-8")
    section = page.split("## Testing your own script without CarlEgid", 1)[1]
    code = section.split("```python\n", 1)[1].split("```", 1)[0]
    namespace = {"asyncio": asyncio, "run_task": load("run_task").run_task}
    exec(compile(code, "EXAMPLES.md", "exec"), namespace)                 # noqa: S102 (the page's own snippet)
    assert namespace["result"].result == "42"
