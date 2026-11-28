"""
I16 — code mode (experiment, agent.code_mode off by default): the whitelisted script interpreter
(engine/tools/code/code_mode.py), its bounds, and the inner-call door of the loop (engine/agents/loop/turn_tools.py):
only read / search / test tools offered in the turn, every call through the loop's normal permission path.
The multi-turn ChatRunner tests (on / off = unchanged prompts) are in tests/unit/agents/loop/test_tools_turns.py.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.tools.framework.base import ToolResult
from engine.tools.code.code_mode import CodeModeTool, InnerCallRefused, Interpreter, ScriptError, compose


def run(coro):
    return asyncio.run(coro)


class Calls:
    def __init__(self, answers=None):
        self.seen: list[tuple[str, dict]] = []
        self.answers = answers or {}

    async def __call__(self, name, arguments):
        self.seen.append((name, arguments))
        if name == "write_file":
            raise InnerCallRefused("write_file cannot be called inside code mode")
        answer = self.answers.get(name, f"{name} says {arguments}")
        return ToolResult(answer, ok=not answer.startswith("ERROR"))


def interpret(script, calls=None, max_calls=12):
    calls = calls or Calls()
    interpreter = Interpreter(calls, max_calls)
    run(interpreter.run(script))
    return interpreter, calls


def test_loops_fstrings_comprehensions_and_one_result():
    script = ("files = ['a.py', 'b.py']\n"
              "for f in files:\n"
              "    out = file_outline(path=f)\n"
              "    if out.ok:\n"
              "        print(f'{f}: {len(out)} chars')\n"
              "hits = search_code(pattern='TODO')\n"
              "lines = [l.strip() for l in hits.splitlines() if 'TODO' in l]\n"
              "print(len(lines), sorted(lines)[0][:10])\n")
    interpreter, calls = interpret(script, Calls({"search_code": "x.py:1: # TODO a\ny.py:2: # TODO b\nz"}))
    assert [name for name, _ in calls.seen] == ["file_outline", "file_outline", "search_code"]
    assert calls.seen[0][1] == {"path": "a.py"}
    assert interpreter.printed[-1] == "2 x.py:1: # "
    text = compose(interpreter)
    assert text.startswith("Code mode: 3 tool call(s), 0 failed.") and "--- printed ---" in text
    # Nothing printed: every call's output, in order
    quiet, _ = interpret("read_file(path='a.py')\nread_file(path='b.py')")
    body = compose(quiet)
    assert "--- [1] read_file(path='a.py') ---" in body and "read_file says {'path': 'b.py'}" in body


@pytest.mark.parametrize("script, fragment", [
    ("import os", "Import is not allowed"),
    ("def f():\n    pass", "FunctionDef is not allowed"),
    ("while True:\n    pass", "While is not allowed"),
    ("x = (1).__class__", "attribute .__class__ is not available"),
    ("f = lambda: 1", "Lambda is not allowed"),
    ("open(file='x')", "no tool named"),                                    # unknown names go to the call door
    ("print(read_file('a.py'))", "keyword arguments only"),
    ("x = 'a'.format(1)", "method .format() is not available"),
    ("x = 1\nx.real", "attribute .real is not available"),
    ("y = undefined_name", "not defined"),
    ("for i in range(5000):\n    pass", "range too long"),
    ("x = 2\nfor i in range(20):\n    x = x * x", "number too large"),
    ("s = 'a' * 900000\nt = s.replace('a', 'bb')", "value too large"),
    ("s = 'ab' * 600000", "value too large"),
    ("x = f'{1:>99999999}'", "format width too large"),
    ("print = 3", "is a builtin"),
    ("write_file(path='a', content='b')", "cannot be called inside code mode"),
    ("x = '%s' % 1", "f-string"),
    ("try:\n    pass\nexcept Exception:\n    pass", "Try is not allowed"),
])
def test_everything_outside_the_subset_stops_the_script(script, fragment):
    async def door(name, arguments):
        if name == "write_file":
            raise InnerCallRefused("write_file cannot be called inside code mode")
        raise InnerCallRefused(f"no tool named {name!r}")
    interpreter = Interpreter(door)
    with pytest.raises(ScriptError) as error:
        run(interpreter.run(script))
    assert fragment in str(error.value)


def test_bounds_on_calls_steps_and_iterations():
    with pytest.raises(ScriptError, match="at most 3 tool calls"):
        interpret("for i in range(10):\n    read_file(path=str(i))", max_calls=3)
    with pytest.raises(ScriptError, match="loop iterations"):
        interpret("for a in range(100):\n    for b in range(100):\n        pass")
    with pytest.raises(ScriptError, match="syntax error"):
        interpret("for x in")


def test_tool_runs_the_script_and_reports_the_stopping_line(services):
    async def emit(event):
        pass
    calls = Calls()
    context = SimpleNamespace(call_tool=calls, services=services)
    ok = run(CodeModeTool().run({"script": "print(read_file(path='a'))"}, context))
    assert ok.ok and "read_file says" in ok.output
    stopped = run(CodeModeTool().run({"script": "read_file(path='a')\n\nimport os"}, context))
    assert not stopped.ok and "Script stopped at line 3" in stopped.output and "1. read_file(path='a') -> ok" in stopped.output
    off = run(CodeModeTool().run({"script": "print(1)"}, SimpleNamespace(call_tool=None, services=services)))
    assert not off.ok and "not active" in off.output
    assert not run(CodeModeTool().run({"script": "x" * 5000}, context)).ok


# --------------------------------------------------------------------------- #
# The inner-call door of the loop
# --------------------------------------------------------------------------- #

class FakeTool:
    def __init__(self, name, read_only):
        self.name, self.read_only = name, read_only


class FakeLoop:
    """The parts of AgentLoop the door uses; _run_tool_safely records that the normal path was taken."""

    def __init__(self, denied=()):
        self._tools = {name: FakeTool(name, ro) for name, ro in [
            ("read_file", True), ("search_code", True), ("run_tests", False), ("run_shell", False),
            ("write_file", False), ("find_tools", True), ("explore", True), ("code_mode", False)]}
        self.safely: list[str] = []
        self.audited: list[tuple[str, bool]] = []
        self.denied = set(denied)
        self.verification = None
        self._trace = SimpleNamespace(tool=lambda *a, **k: None)

        async def status(text):
            pass
        self._ctx = SimpleNamespace(status=status)

    async def _run_tool_safely(self, call):
        self.safely.append(call["name"])
        if call["name"] in self.denied:
            return ToolResult.failure("the user DENIED the permission for this action."), True
        return ToolResult(f"{call['name']} ran; token=ghp_abcdefghijklmnopqrstuvwxyz0123456789"), False

    def _record_audit(self, call, result, denied):
        self.audited.append((call["name"], denied))

    def _public_arguments(self, call):
        return call["arguments"]


def test_inner_calls_take_the_normal_permission_path_and_never_bypass_it():
    from engine.agents.loop.turn_tools import run_inner_call

    loop = FakeLoop(denied={"search_code"})
    result = run(run_inner_call(loop, "read_file", {"path": "a.py"}))
    assert loop.safely == ["read_file"] and result.ok and loop.audited == [("read_file", False)]
    assert "ghp_abcdefghij" not in result.output                       # secrets masked like a direct call
    denied = run(run_inner_call(loop, "search_code", {"pattern": "x"}))
    assert not denied.ok and "DENIED" in denied.output and loop.audited[-1] == ("search_code", True)
    run(run_inner_call(loop, "run_tests", {}))                          # the test tool is allowed
    for name in ("run_shell", "write_file", "find_tools", "explore", "code_mode", "not_offered_tool"):
        with pytest.raises(InnerCallRefused):
            run(run_inner_call(loop, name, {}))
    assert loop.safely == ["read_file", "search_code", "run_tests"]     # refused calls never reached any tool


def test_inner_run_tests_record_is_evidence_but_script_text_is_not(monkeypatch):
    from engine.agents.loop import turn_tools
    from engine.coding.verification import loop_hooks

    observed = []
    monkeypatch.setattr(loop_hooks, "observe", lambda loop, call, result: observed.append(call["name"]))
    loop = FakeLoop()
    loop.verification = object()
    run(turn_tools.run_inner_call(loop, "run_tests", {}))
    run(turn_tools.run_inner_call(loop, "read_file", {"path": "a"}))
    assert observed == ["run_tests"]
    # The code_mode result itself is not a test / shell run: printing "5 passed" proves nothing
    session = SimpleNamespace(note_run=lambda record: observed.append("note_run"), note_edit=lambda p: None,
                              measure_requested=False)
    monkeypatch.undo()
    loop_hooks.observe(SimpleNamespace(verification=session), {"name": "code_mode", "arguments": {"script": "print(1)"}},
                       ToolResult("===== 5 passed in 0.1s =====\nExit code: 0"))
    assert "note_run" not in observed
