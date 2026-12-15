"""
A63-09 — programs in code mode (agent.code_mode_programs, off by default): the code_mode interpreter extended, never a
second executor (engine/tools/code/code_program.py). Fake tools only: declared calls, refusal before any call, the
bounded parallel fan-out, one lock per written resource, the wall clock (approval waits not counted), the filtered
result, and the door of the loop (engine/agents/loop/turn_tools.py InnerCalls). The multi-turn ChatRunner checks
(schema unchanged, the note once, off = unchanged) are in tests/unit/agents/loop/test_tools_turns.py.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from engine.tools.code.code_mode import CodeModeTool, InnerCallRefused, Interpreter, ScriptError, compose
from engine.tools.code.code_program import MAX_PARALLEL, Program
from engine.tools.framework.base import ToolResult

READS = {"read_file", "search_code", "file_outline"}
CALLABLE = READS | {"run_tests", "stamp"}


class Door:
    """A fake of turn_tools.InnerCalls: what ran, how many at once, and the write locks' order."""

    def __init__(self, delay: float = 0.0, waiting=lambda: 0):
        self.seen: list[tuple[str, dict]] = []
        self.active = 0
        self.peak = 0
        self.log: list[str] = []
        self.cancelled: list[str] = []
        self.delay = delay
        self.waiting = waiting

    async def __call__(self, name, arguments):
        if name not in CALLABLE:
            raise InnerCallRefused(f"{name} cannot be called inside code mode")
        self.seen.append((name, arguments))
        self.active += 1
        self.peak = max(self.peak, self.active)
        self.log.append(f"start {name} {arguments.get('path', arguments.get('target', ''))}")
        try:
            await asyncio.sleep(float(arguments.get("sleep", self.delay)))
        except asyncio.CancelledError:
            self.cancelled.append(name)
            raise
        finally:
            self.active -= 1
        self.log.append(f"end {name} {arguments.get('path', arguments.get('target', ''))}")
        if name == "read_file":
            return ToolResult(f"# {arguments['path']}\nclass A:\n    pass\n" if arguments["path"] != "b.py"
                              else "def f():\n    return 1\n")
        return ToolResult(f"{name} ok {arguments}")

    def refusal(self, name):
        return "" if name in CALLABLE else f"{name} cannot be called inside code mode (only read / search / test tools)"

    def resources(self, name, arguments):
        if name in READS:
            return None
        return [f"tool:{name}"] if name == "run_tests" else [f"path:{arguments.get('path', '?')}"]


def run(coro):
    return asyncio.run(coro)


def program_run(script, door=None, max_calls=12, max_seconds=30.0):
    door = door or Door()
    program = Program(refusal=door.refusal, resources=door.resources, waiting=door.waiting, max_seconds=max_seconds)
    interpreter = Interpreter(door, max_calls, program)
    error = ""
    try:
        run(program.run(interpreter.run(script)))
    except ScriptError as exc:
        error = str(exc)
    return interpreter, door, error


REFERENCE = ("uses('read_file', 'search_code')\n"
             "files = ['a.py', 'b.py', 'c.py']\n"
             "texts = parallel(read_file(path=f) for f in files)\n"
             "classes = [f for f, t in zip(files, texts) if t.ok and 'class ' in t]\n"
             "hits = search_code(pattern='TODO')\n"
             "print('classes:', ', '.join(classes), '| search ok:', hits.ok)\n")


def test_the_same_program_yields_the_reference_result_and_only_its_print():
    first, door, error = program_run(REFERENCE, Door(delay=0.01))
    assert error == "" and door.peak == 3                                   # the three reads at once
    text = compose(first)
    assert text == ("Code mode: 4 tool call(s), 0 failed.\n"
                    "  1. read_file(path='a.py') -> ok, 25 chars\n"
                    "  2. read_file(path='b.py') -> ok, 22 chars\n"
                    "  3. read_file(path='c.py') -> ok, 25 chars\n"
                    "  4. search_code(pattern='TODO') -> ok, 34 chars\n"
                    "--- printed ---\n"
                    "classes: a.py, c.py | search ok: True")
    assert "class A" not in text                                            # intermediate outputs filtered
    again, _, _ = program_run(REFERENCE, Door(delay=0.01))
    assert compose(again) == text
    quiet, _, _ = program_run("uses('read_file')\nx = read_file(path='a.py')")
    assert "Nothing printed" in compose(quiet) and "class A" not in compose(quiet)


@pytest.mark.parametrize("script, fragment", [
    ("print(read_file(path='a.py'))", "starts with uses("),
    ("uses('read_file')\nprint(search_code(pattern='x'))", "search_code at line 2 is not declared"),
    ("uses('read_file')\nif False:\n    run_tests()", "run_tests at line 3 is not declared"),
    ("uses('read_file')\nx = parallel([read_file(path='a'), file_outline(path='b')])", "file_outline at line 2"),
    ("uses('read_file', 'write_file')\nread_file(path='a')", "write_file cannot be called inside code mode"),
    ("uses(name)\nread_file(path='a')", "plain strings"),
    ("uses('read_file')\nread_file(path='a')\nuses('search_code')", "declarations come first"),
])
def test_undeclared_or_refused_calls_stop_the_program_before_any_call(script, fragment):
    interpreter, door, error = program_run(script)
    assert fragment in error and door.seen == [] and interpreter.calls == []


@pytest.mark.parametrize("script, fragment", [
    ("uses('read_file')\nparallel(read_file(path=f) for f in ['a', 'b'])\nparallel(len(x) for x in ['a'])",
     "parallel() takes"),
    ("uses('read_file')\nparallel([read_file(path='a')], limit=9)", "limit 1..4"),
    ("uses('read_file')\nparallel(read_file(path=str(i)) for i in range(13))", "plans 13 calls"),
])
def test_parallel_forms_and_the_call_bound(script, fragment):
    interpreter, door, error = program_run(script)
    assert fragment in error
    assert len(door.seen) <= 2                                              # a refused batch starts nothing


def test_parallel_is_bounded_and_keeps_the_order_of_the_list():
    script = ("uses('file_outline')\n"
              "out = parallel((file_outline(path=str(i)) for i in range(8)), limit=2)\n"
              "print([o[-8:] for o in out])\n")
    interpreter, door, error = program_run(script, Door(delay=0.02))
    assert error == "" and door.peak == 2 and len(door.seen) == 8
    assert [args["path"] for _, args in [(c[0], c[1]) for c in interpreter.calls]] == [str(i) for i in range(8)]
    _, wide, _ = program_run(script.replace(", limit=2", ""), Door(delay=0.02))
    assert wide.peak == MAX_PARALLEL


def test_writers_of_one_resource_run_one_after_the_other_in_script_order():
    script = ("uses('stamp', 'read_file')\n"
              "parallel([stamp(path='x', sleep=0.05), stamp(path='y', sleep=0.05), stamp(path='x', sleep=0.01), "
              "read_file(path='x')])\n")
    _, door, error = program_run(script)
    assert error == ""
    first_end, second_start = door.log.index("end stamp x"), door.log.index("start stamp x", door.log.index("start stamp x") + 1)
    assert first_end < second_start                                         # the two writers of x never overlap
    assert door.log.index("start stamp y") < first_end                      # another resource does not wait
    assert door.log.index("start read_file x") < first_end                  # nor does a read
    tests = "uses('run_tests')\nparallel([run_tests(target='a', sleep=0.02), run_tests(target='b', sleep=0.02)])\n"
    _, tested, _ = program_run(tests)
    assert tested.peak == 1                                                 # one test report per chat: in turn


def test_the_wall_clock_cancels_the_calls_in_flight_cleanly():
    script = ("uses('read_file', 'run_tests')\n"
              "x = read_file(path='a.py')\n"
              "parallel([run_tests(target='slow', sleep=30), read_file(path='b.py', sleep=30)])\n"
              "print('never')\n")
    started = time.monotonic()
    interpreter, door, error = program_run(script, max_seconds=0.3)
    assert time.monotonic() - started < 5
    assert "ran past its 0.3 s" in error and "cancelled in flight: read_file, run_tests" in error
    assert sorted(door.cancelled) == ["read_file", "run_tests"] and door.active == 0
    text = compose(interpreter, error)
    assert "1. read_file(path='a.py') -> ok" in text and "2. run_tests(target='slow', sleep=30) -> not finished" in text
    assert "never" not in text and interpreter.program.in_flight == {}


def test_approval_waits_do_not_count_and_are_reported():
    asking = {"open": True}

    async def answer_later():
        await asyncio.sleep(0.5)
        asking["open"] = False

    door = Door(waiting=lambda: 1 if asking["open"] else 0)

    async def main():
        program = Program(refusal=door.refusal, resources=door.resources, waiting=door.waiting, max_seconds=0.3)
        interpreter = Interpreter(door, 12, program)
        answered = asyncio.ensure_future(answer_later())
        await program.run(interpreter.run("uses('read_file')\nprint(read_file(path='a.py', sleep=0.6)[:6])"))
        await answered
        return interpreter

    interpreter = run(main())
    assert interpreter.printed == ["# a.py"] and interpreter.program.waited_s >= 0.4
    assert "Approval dialogs open during the program" in compose(interpreter)


def test_a_turn_stopped_mid_program_cancels_everything():
    door = Door()

    async def main():
        program = Program(refusal=door.refusal, resources=door.resources, max_seconds=30)
        interpreter = Interpreter(door, 12, program)
        task = asyncio.ensure_future(program.run(interpreter.run(
            "uses('read_file')\nparallel([read_file(path='a', sleep=30), read_file(path='b', sleep=30)])")))
        await asyncio.sleep(0.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run(main())
    assert door.cancelled == ["read_file", "read_file"] and door.active == 0


def test_the_tool_uses_programs_only_with_the_setting_on(services):
    door = Door()
    context = SimpleNamespace(call_tool=door, services=services)
    assert services.settings.agent.code_mode_programs is False
    plain = run(CodeModeTool().run({"script": "x = read_file(path='a.py')"}, context))
    assert plain.ok and "class A" in plain.output                           # off: every output, as before
    assert not run(CodeModeTool().run({"script": "uses('read_file')"}, context)).ok   # off: uses is no builtin
    services.settings.agent.code_mode_programs = True
    services.settings.agent.code_mode_max_seconds = 5
    on = run(CodeModeTool().run({"script": "uses('read_file')\nx = read_file(path='a.py')\nprint(len(x))"}, context))
    assert on.ok and "class A" not in on.output and "--- printed ---\n25" in on.output
    refused = run(CodeModeTool().run({"script": "print(read_file(path='a.py'))"}, context))
    assert not refused.ok and "starts with uses(" in refused.output and len(door.seen) == 2


def test_the_loop_door_refuses_reports_resources_and_open_dialogs(tmp_path):
    from engine.agents.loop.turn_tools import InnerCalls
    from engine.security.permissions.permission_manager import PermissionManager

    tools = {"read_file": SimpleNamespace(name="read_file", read_only=True),
             "run_tests": SimpleNamespace(name="run_tests", read_only=False, path_scope=None),
             "run_shell": SimpleNamespace(name="run_shell", read_only=False)}
    permissions = PermissionManager({})
    loop = SimpleNamespace(_tools=tools, _ctx=SimpleNamespace(conversation_id="c1"),
                           _services=SimpleNamespace(permissions=permissions))
    door = InnerCalls(loop)
    assert door.refusal("read_file") == "" and "cannot be called inside code mode" in door.refusal("run_shell")
    assert "no tool named 'nope'" in door.refusal("nope")
    assert door.resources("read_file", {"path": "a"}) is None
    assert door.resources("run_tests", {"target": "a"}) == ["tool:run_tests"]

    async def main():
        future = asyncio.get_running_loop().create_future()
        from engine.security.permissions.permission_manager import PendingRequest
        permissions._pending["r1"] = PendingRequest("r1", "c1", "run_tests", future)
        permissions._pending["r2"] = PendingRequest("r2", "other", "read_file", future)
        return door.waiting(), [pending.tool_name for pending in permissions.waiting("c1")]

    assert run(main()) == (1, ["run_tests"])


def test_an_ordinary_turn_gets_nothing_new():
    """Programs on, code mode off (or a turn code mode never reaches): no tool, no note, no door, no import."""
    import sys

    from engine.agents.loop.turn_tools import forget_think_notes, offer_turn_tools

    forget_think_notes()
    loaded = sys.modules.pop("engine.tools.code.code_program", None)
    notes = []
    agent = SimpleNamespace(code_mode=False, code_mode_programs=True, helper_tools=False, think_tool="off")
    loop = SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=agent)),
                           _ctx=SimpleNamespace(plan_mode=False, computer_access=True, restricted=False, agent_label=None,
                                                active_tools=["read_file"], call_tool=None, conversation_id="c",
                                                tool_budget=None),
                           _config=SimpleNamespace(coding=True, model=SimpleNamespace(has_tools=True)),
                           _tools={"read_file": object()}, successful_scripts=[], add_note=notes.append)
    try:
        offer_turn_tools(loop)
        assert list(loop._tools) == ["read_file"] and loop._ctx.call_tool is None and notes == []
        assert "engine.tools.code.code_program" not in sys.modules
    finally:
        if loaded is not None:
            sys.modules["engine.tools.code.code_program"] = loaded
