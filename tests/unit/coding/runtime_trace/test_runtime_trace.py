"""
Runtime execution trace for debugging (engine/coding/runtime_trace, trace_execution tool):

  - the standalone tracer (sys.monitoring and sys.settrace backends) on small buggy projects: the wrong value of an
    off-by-one appears at the right block, loops are collapsed, big objects summarised, exceptions come with their
    frame, the standard library / site-packages are never traced, event and time caps hold
  - the tool: pytest-id and module:function targets, run through the sandbox (purpose "tests", network off),
    unsupported languages, JavaScript best effort (skipped without node)
  - the debugging protocol records the traces in its state and suggests the tool at the instrument stage
  - a MULTI-TURN chat through chat_runner with a fake model that traces, fixes, verifies; turn 2 continues
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from engine.coding.runtime_trace import PY_TRACER, parse_focus, parse_target, render_trace
from engine.coding.runtime_trace.targets import JAVASCRIPT, PYTHON, UNSUPPORTED

PY312 = sys.version_info >= (3, 12)
BACKENDS = ["settrace"] + (["monitoring"] if PY312 else [])

DURATIONS = textwrap.dedent('''\
    UNITS = {"h": 3600, "m": 60, "s": 1}


    def parse_duration(text):
        total = 0
        number = ""
        for ch in text:
            if ch.isdigit():
                number += ch
            else:
                total += int(number) * UNITS[ch]
                number = ""
        return total


    def window_sums(values, size):
        sums = []
        for start in range(len(values) - size):
            sums.append(sum(values[start:start + size]))
        return sums


    def ratio(data):
        count = len(data)
        share = 10 / (count - 3)
        return share
    ''')
TESTS = textwrap.dedent('''\
    from durations import parse_duration, window_sums, ratio


    def test_windows():
        got = window_sums(list(range(10)), 3)
        assert len(got) == 8


    def test_parse():
        assert parse_duration("1h30m") == 5400


    def test_ratio():
        assert ratio([1, 2, 3]) == 1
    ''')


def make_project(root: Path) -> Path:
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "durations.py").write_text(DURATIONS, encoding="utf-8")
    (root / "tests" / "test_durations.py").write_text(TESTS, encoding="utf-8")
    return root


def trace_direct(tmp_path: Path, root: Path, *, kind: str, backend: str = "auto", max_events: int = 400,
                 max_seconds: float = 30, focus_files=(), focus_functions=(), **extra) -> tuple[dict, str, float]:
    """Runs the standalone tracer like the tool does (without the sandbox) and renders the result."""
    job = tmp_path / f"job-{time.monotonic_ns()}"
    job.mkdir()
    tracer = job / "py_tracer.py"
    shutil.copyfile(PY_TRACER, tracer)
    config = {"root": str(root), "kind": kind, "label": extra.pop("label", kind), "output": str(job / "trace.json"),
              "max_events": max_events, "max_seconds": max_seconds, "backend": backend, "exclude": [str(job)],
              "focus_files": [str(p) for p in focus_files], "focus_functions": list(focus_functions), **extra}
    (job / "config.json").write_text(json.dumps(config), encoding="utf-8")
    started = time.monotonic()
    process = subprocess.run([sys.executable, str(tracer), str(job / "config.json")], cwd=root, capture_output=True,
                             text=True, timeout=max_seconds + 30, env={"PYTHONHASHSEED": "0", "PATH": "/usr/bin:/bin",
                                                                       "PYTHONPATH": str(root)})
    elapsed = time.monotonic() - started
    data = json.loads((job / "trace.json").read_text(encoding="utf-8"))
    text = render_trace(data, max_chars=20000, output_tail=process.stdout + process.stderr).text
    return data, text, elapsed


def pytest_args(test_id: str) -> list[str]:
    return ["-q", "--tb=short", "-p", "no:cacheprovider", test_id]


# --------------------------------------------------------------------------- #
# The tracer
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("backend", BACKENDS)
def test_off_by_one_shows_the_wrong_value_at_the_right_block(tmp_path, backend):
    root = make_project(tmp_path / "proj")
    data, text, _ = trace_direct(tmp_path, root, kind="pytest", backend=backend,
                                 pytest_args=pytest_args("tests/test_durations.py::test_windows"))
    assert data["backend"] == ("sys.monitoring" if backend == "monitoring" else "settrace")
    assert "Outcome: tests FAILED" in text and "assert 7 == 8" in text
    # The loop stops one window early: the last iteration starts at 6 (the window starting at 7 is missing)
    assert "L18 for (it=7): start=6" in text
    assert "L18 for → done (7 iterations)" in text
    assert "L19 (loop L18 it=7): sums=list(len=7)[3, 6, 9, 12, …, 18, 21]" in text
    # Middle iterations collapsed, first ones kept
    assert "L18 for (it=1): start=0" in text and "iterations 3-5 collapsed" in text
    assert "L18 for (it=4)" not in text
    call = next(c for c in data["calls"] if c["func"] == "window_sums")
    assert call["args"]["size"] == "3" and call["return"].startswith("list(len=7)")


@pytest.mark.parametrize("backend", BACKENDS)
def test_branches_exceptions_with_their_frame(tmp_path, backend):
    root = make_project(tmp_path / "proj")
    data, text, _ = trace_direct(tmp_path, root, kind="pytest", backend=backend,
                                 pytest_args=pytest_args("tests/test_durations.py"))
    assert "L8 if (loop L7 it=1) → True" in text and "L8 if (loop L7 it=2) → False" in text            # branch decisions
    assert "L25 raises ZeroDivisionError: division by zero | locals: data=[1, 2, 3] count=3" in text
    ratio_call = next(c for c in data["calls"] if c["func"] == "ratio")
    assert ratio_call["raised"]["type"] == "ZeroDivisionError" and ratio_call["raised"]["line"] == 25
    assert "→ raised ZeroDivisionError: division by zero (at L25)" in text
    parse_call = next(c for c in data["calls"] if c["func"] == "parse_duration")
    assert parse_call["return"] == "5400" and "… loop L7: iteration 3 collapsed" in text


def test_loops_are_collapsed_and_big_objects_summarised(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "heavy.py").write_text(textwrap.dedent('''\
        class Frame:
            def __init__(self):
                self.shape = (1000, 3)
                self.dtype = "float64"


        def crunch(n):
            values = list(range(n))
            table = {i: str(i) for i in range(5000)}
            text = "x" * 10000
            frame = Frame()
            total = 0
            for v in values:
                total += v
            return total, len(table), len(text), frame
        '''), encoding="utf-8")
    # 20000 iterations (about 1.5 s of tracing; 100000 took 6.5 s idle and passed the 30 s watchdog at load 70), and
    # a watchdog far away: the time cap has its own test, this one checks the collapsing and the summaries
    data, text, _ = trace_direct(tmp_path, root, kind="call", module="heavy", call="crunch(20000)", max_seconds=120)
    assert "list(len=20000)[0, 1, 2, 3, …, 19998, 19999]" in text
    assert "dict(len=5000)" in text and "'xxxxxxxx" in text and "(len=10000)" in text
    assert "Frame(shape=(1000, 3), dtype=float64)" in text
    assert "iterations 3-19998 collapsed" in text and "done (20000 iterations)" in text
    crunch = data["calls"][0]
    assert len(crunch["entries"]) < 20 and len(text) < 3000
    assert data["outcome"]["status"] == "returned"


def test_numpy_and_pandas_are_summarised_by_shape(tmp_path):
    numpy = pytest.importorskip("numpy")
    root = tmp_path / "proj"
    root.mkdir()
    (root / "arrays.py").write_text("import numpy as np\n\n\ndef make():\n    grid = np.zeros((400, 3))\n"
                                    "    grid[0, 0] = 1\n    return grid.sum()\n", encoding="utf-8")
    data, text, _ = trace_direct(tmp_path, root, kind="call", module="arrays", call="make()")
    assert "grid=ndarray(shape=(400, 3), dtype=float64)" in text, text
    assert numpy.__name__ == "numpy"


def test_standard_library_and_site_packages_are_never_traced(tmp_path):
    root = tmp_path / "proj"
    vendored = root / ".venv" / "lib" / "site-packages"
    vendored.mkdir(parents=True)
    (vendored / "vendored_lib.py").write_text("def helper(x):\n    y = x * 2\n    return y\n", encoding="utf-8")
    (root / "app.py").write_text(textwrap.dedent('''\
        import json
        import sys


        def main(n):
            sys.path.insert(0, ".venv/lib/site-packages")
            import vendored_lib
            text = json.dumps({"n": n})
            doubled = vendored_lib.helper(n)
            return json.loads(text)["n"] + doubled
        '''), encoding="utf-8")
    data, text, _ = trace_direct(tmp_path, root, kind="call", module="app", call="main(4)")
    assert [c["func"] for c in data["calls"]] == ["main"]
    assert all(not c["file"].startswith(("/", "..")) for c in data["calls"])
    assert "helper" not in [c["func"] for c in data["calls"]] and "dumps" not in text
    assert "→ return 12" in text


def test_event_cap_and_time_cap_are_respected(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "busy.py").write_text(textwrap.dedent('''\
        def step(i):
            a = i * 2
            if a % 3:
                b = a + 1
            else:
                b = a - 1
            return b


        def many(n):
            total = 0
            for i in range(n):
                total += step(i)
            return total


        def forever():
            k = 0
            while True:
                k += 1
        '''), encoding="utf-8")
    data, text, _ = trace_direct(tmp_path, root, kind="call", module="busy", call="many(50)", max_events=20)
    assert data["events"] <= 25 and "event cap reached" in data["stopped"]
    assert "Trace stopped early: event cap reached" in text
    # Only the first calls of a function are detailed
    data, text, _ = trace_direct(tmp_path, root, kind="call", module="busy", call="many(30)", max_events=2000)
    assert data["dropped_calls"] == {"busy.py:step": 26} and "step ×26" in text
    # Time cap: an endless loop is stopped by the watchdog, with a partial trace
    data, text, elapsed = trace_direct(tmp_path, root, kind="call", module="busy", call="forever()", max_seconds=2)
    assert elapsed < 15 and data["outcome"]["status"] == "timeout"
    assert "time limit reached" in data["stopped"] and "FAILED: time limit reached" in text
    assert data["calls"] and data["calls"][0]["func"] == "forever"


def test_focus_restricts_the_traced_functions(tmp_path):
    root = make_project(tmp_path / "proj")
    data, _, _ = trace_direct(tmp_path, root, kind="pytest", focus_functions=["parse_duration"],
                              focus_files=[root / "tests" / "test_durations.py"],
                              pytest_args=pytest_args("tests/test_durations.py"))
    assert {c["func"] for c in data["calls"]} == {"parse_duration", "test_windows", "test_parse", "test_ratio"}


def test_script_target_traces_the_module_code(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "run.py").write_text("import sys\n\nlimit = int(sys.argv[1])\nsquares = [i * i for i in range(limit)]\n"
                                 "if limit > 2:\n    print(squares[-1])\n", encoding="utf-8")
    data, text, _ = trace_direct(tmp_path, root, kind="script", script=str(root / "run.py"), argv=["4"])
    assert "limit=4" in text and "squares=[0, 1, 4, 9]" in text and "L5 if → True" in text
    assert data["outcome"]["status"] == "passed"


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_generator_is_traced_after_it_resumes(tmp_path, backend):
    # review 2026-10-29: no PY_RESUME callback is needed, the first LINE after a resume restarts the frame
    root = tmp_path / "proj"
    root.mkdir()
    (root / "gen.py").write_text("def pairs():\n    first = 1\n    yield first\n    second = 22\n    yield second\n\n\n"
                                 "print(list(pairs()))\n", encoding="utf-8")
    data, text, _ = trace_direct(tmp_path, root, kind="script", backend=backend, script=str(root / "gen.py"))
    assert "first=1" in text and "second=22" in text


# --------------------------------------------------------------------------- #
# Targets
# --------------------------------------------------------------------------- #

def test_target_parsing(tmp_path):
    root = make_project(tmp_path / "proj")
    (root / "lib.js").write_text("module.exports = {}\n", encoding="utf-8")
    (root / "main.go").write_text("package main\n", encoding="utf-8")
    test_id = parse_target("tests/test_durations.py::test_parse", root)
    assert (test_id.language, test_id.kind, test_id.pytest_args) == (PYTHON, "pytest", ["tests/test_durations.py::test_parse"])
    call = parse_target("durations:parse_duration('1h30m')", root)
    assert (call.language, call.kind, call.module) == (PYTHON, "call", "durations")
    assert parse_target("durations.py:parse_duration('1h')", root).module == "durations"
    assert parse_target("durations:parse_duration(open('x'))", root).error.startswith("arguments must be literals")
    assert parse_target("lib.js:sum(1, 2)", root).language == JAVASCRIPT
    unsupported = parse_target("main.go", root)
    assert unsupported.language == UNSUPPORTED and "not support Go" in unsupported.error and "DEBUG" in unsupported.error
    assert "inside the project" in parse_target("../outside.py", root).error or \
        "not found" in parse_target("../outside.py", root).error
    focus = parse_focus(["durations.py", "Parser.feed", "tests/test_durations.py:test_parse"], root)
    assert focus.files == [root / "durations.py", (root / "tests" / "test_durations.py")]
    assert focus.functions == ["Parser.feed", "feed", "test_parse"]


# --------------------------------------------------------------------------- #
# The tool (sandbox)
# --------------------------------------------------------------------------- #

def _context(services, conversation_id="trace-chat"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None
    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


@pytest.fixture()
def spy_sandbox(monkeypatch):
    from engine.sandbox import core as sandbox

    plans, runs = [], []
    real_plan, real_run = sandbox.plan_for, sandbox.run_sandboxed

    def plan_for(context, **kwargs):
        plan = real_plan(context, **kwargs)
        plans.append((kwargs, plan))
        return plan

    async def run_sandboxed(plan, command, cwd, timeout_s, **kwargs):
        runs.append((plan, command, timeout_s))
        return await real_run(plan, command, cwd, timeout_s, **kwargs)

    monkeypatch.setattr(sandbox.plan, "plan_for", plan_for)
    monkeypatch.setattr(sandbox.runner, "run_sandboxed", run_sandboxed)
    return plans, runs


def _tool_setup(services):
    services.settings.agent.python_executable = sys.executable       # the test interpreter has pytest
    context = _context(services)
    make_project(context.workspace)
    return context


def test_tool_traces_a_pytest_id_in_the_sandbox(services, spy_sandbox):
    from engine.tools.code.trace import TraceExecutionTool

    plans, runs = spy_sandbox
    context = _tool_setup(services)
    result = asyncio.run(TraceExecutionTool().run({"target": "tests/test_durations.py::test_windows"}, context))
    assert result.ok, result.output
    assert "L18 for (it=7): start=6" in result.output and "Outcome: tests FAILED" in result.output
    assert result.trace_failed and "FAILED" in result.trace_outcome
    assert "Focus: all project files (automatic)" in result.output
    (kwargs, plan), = plans
    assert kwargs["purpose"] == "tests" and kwargs["network"] is False and plan.network is False or not plan.isolated
    (_, command, timeout), = runs
    assert command[0] == sys.executable and command[1].endswith("py_tracer.py") and timeout <= 60 + 30
    # The job folder lives in the chat's scratch area and is never traced itself
    assert "/trace/run-" in command[1] and "py_tracer" not in result.output.split("Outcome")[1]


def test_tool_traces_a_module_function_call(services, spy_sandbox):
    from engine.tools.code.trace import TraceExecutionTool

    context = _tool_setup(services)
    result = asyncio.run(TraceExecutionTool().run({"target": "durations:parse_duration('1h30m')",
                                                   "focus": ["parse_duration"]}, context))
    assert result.ok, result.output
    assert "Outcome: returned 5400" in result.output and not result.trace_failed
    assert "parse_duration(text='1h30m')" in result.output and "L11-12 (loop L7 it=2): total=3600 number=''" in result.output
    assert "Focus: parse_duration" in result.output


def test_tool_output_respects_the_character_cap(services, spy_sandbox):
    from engine.tools.code.trace import TraceExecutionTool

    context = _tool_setup(services)
    services.settings.agent.trace_max_chars = 900
    result = asyncio.run(TraceExecutionTool().run({"target": "tests/test_durations.py"}, context))
    assert result.ok and len(result.output) <= 1100, len(result.output)
    assert "Full trace:" in result.output                                 # the rest is in a file
    full = next(line for line in result.output.splitlines() if line.startswith("Full trace:"))
    path = full.split("Full trace: ", 1)[1].split(" (read_file", 1)[0]
    assert (context.workspace / path).is_file() or Path(path).is_file()


def test_tool_path_given_as_a_file_traces_from_the_project_with_that_file_in_focus(services, spy_sandbox):
    """Live 2026-12-12 (task 12): path="planner/recurrence.py" answered "folder not found" and lost the step."""
    from engine.tools.code.trace import TraceExecutionTool

    context = _tool_setup(services)
    result = asyncio.run(TraceExecutionTool().run({"target": "tests/test_durations.py::test_windows",
                                                   "path": "durations.py"}, context))
    assert result.ok, result.output
    assert "folder not found" not in result.output
    assert "Focus:" in result.output and "durations.py" in result.output.split("Focus:", 1)[1].splitlines()[0]
    assert "path is a file" in result.output
    result = asyncio.run(TraceExecutionTool().run({"target": "tests/test_durations.py::test_windows",
                                                   "path": "no_such_folder"}, context))
    assert not result.ok and "folder not found" in result.output and "focus" in result.output


def test_tool_unsupported_language_and_bad_target(services):
    from engine.tools.code.trace import TraceExecutionTool

    context = _context(services)
    (context.workspace / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
    result = asyncio.run(TraceExecutionTool().run({"target": "main.rs"}, context))
    assert not result.ok and "does not support Rust" in result.output and "DEBUG" in result.output
    result = asyncio.run(TraceExecutionTool().run({"target": "missing.py::test_x"}, context))
    assert not result.ok and "not found" in result.output


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_javascript_best_effort_wrapper(services, spy_sandbox):
    from engine.tools.code.trace import TraceExecutionTool

    context = _context(services)
    (context.workspace / "mathlib.js").write_text(textwrap.dedent('''\
        function add(a, b) { return a + b; }
        function mean(values) { return values.reduce(add, 0) / (values.length - 1); }
        class Counter { constructor() { this.n = 0; } bump(k) { this.n += k; return this.n; } }
        function fail(x) { throw new RangeError(`bad ${x}`); }
        module.exports = { add, mean, Counter, fail };
        '''), encoding="utf-8")
    (context.workspace / "main.js").write_text(textwrap.dedent('''\
        const { mean, Counter, fail } = require('./mathlib');
        console.log(mean([2, 4, 6]));
        const c = new Counter(); c.bump(2); c.bump(3);
        try { fail(7); } catch (e) { console.log('caught'); }
        '''), encoding="utf-8")
    result = asyncio.run(TraceExecutionTool().run({"target": "mathlib.js:mean([2, 4, 6])"}, context))
    assert result.ok, result.output
    assert "LOWER PRECISION" in result.output and "Outcome: returned 6" in result.output
    assert "mean([ 2, 4, 6 ])" in result.output and "→ return 6" in result.output
    result = asyncio.run(TraceExecutionTool().run({"target": "main.js"}, context))
    assert result.ok, result.output
    assert "Counter.bump(2)" in result.output and "→ return 5" in result.output
    assert "→ raised RangeError: bad 7" in result.output


# --------------------------------------------------------------------------- #
# Debugging protocol
# --------------------------------------------------------------------------- #

def test_protocol_records_traces_and_suggests_the_tool():
    from engine.agents.modes import debug_mode as dm

    protocol = dm.DebugProtocol()
    protocol.activate("windows are missing")
    protocol.observe_run("run_tests", "run_tests: tests/test_durations.py::test_windows", False,
                         "FAILED tests/test_durations.py::test_windows - assert 7 == 8")
    notes = protocol.record_hypotheses(["the range stops one window early", "the window size is wrong"])
    assert notes and "trace_execution" in notes[0]
    assert 'Suggested: trace_execution(target="tests/test_durations.py::test_windows")' in notes[0]
    assert protocol.observe_trace("trace_execution: tests/test_durations.py::test_windows", True,
                                  "Outcome: tests FAILED (exit code 1)", True,
                                  "Outcome: tests FAILED\n    L25 raises ZeroDivisionError: x") == []
    assert protocol.instrumented and protocol.stage == dm.INSTRUMENT
    state = protocol.to_state()
    assert state["traces"][0]["target"].endswith("test_windows") and state["traces"][0]["failed"]
    assert "raises ZeroDivisionError" in state["traces"][0]["excerpt"]
    restored = dm.DebugProtocol()
    restored.restore(json.loads(json.dumps(state)))
    assert restored.traces == state["traces"]
    # A failing trace in stage 1 is the reproduction
    fresh = dm.DebugProtocol()
    fresh.activate()
    notes = fresh.observe_trace("trace_execution: durations:f()", True, "Outcome: FAILED: raised KeyError: 'd'", True, "")
    assert fresh.stage == dm.HYPOTHESIZE and "KeyError" in fresh.failure and notes


def test_policy_registry_and_selector():
    from engine.agents.tool_choice.tool_selector import KEYWORD_TOOLS
    from engine.core.settings import get_settings
    from engine.tools.framework.registry import ToolRegistry

    tool = ToolRegistry().get("trace_execution")
    assert tool is not None and tool.group == "code"
    assert get_settings().agent.permissions.get("trace_execution") == "auto"
    assert any("trace_execution" in tools and "start_debugging" in tools for _, tools in KEYWORD_TOOLS)
    agent = get_settings().agent
    assert agent.trace_max_chars > 0 and agent.trace_max_events > 0 and agent.trace_max_seconds > 0


# --------------------------------------------------------------------------- #
# Multi-turn chat through chat_runner
# --------------------------------------------------------------------------- #

def test_multi_turn_chat_traces_then_fixes(services, monkeypatch):
    from engine.agents.chat import turn_phases
    from engine.agents.chat.runner import ChatRunner
    from engine.agents.modes import debug_mode as dm
    from tests.unit.agents.specialists.test_explorer_debug import call_chunk, drain, offline, request, text_chunk, tool_context

    monkeypatch.setattr(turn_phases.loop_run, "FAST_MAX_STEPS", 20)
    services.settings.agent.python_executable = sys.executable
    cid = services.conversations.create_conversation()["id"]
    workspace = tool_context(services, cid).workspace
    make_project(workspace)
    tools = [services.tools.get(name) for name in ("start_debugging", "trace_execution", "read_file", "edit_file")]
    test_id = "tests/test_durations.py::test_windows"
    routed = offline(services, tools, main=[
        call_chunk("start_debugging", {"symptom": "window_sums misses the last window"}),
        call_chunk("trace_execution", {"target": test_id}),
        call_chunk("read_file", {"path": "durations.py"},
                   content="Hypotheses:\n1. the range in window_sums stops one window early\n"
                           "2. the slice end is computed wrongly"),
        call_chunk("trace_execution", {"target": test_id, "focus": ["window_sums"]}),
        call_chunk("edit_file", {"path": "durations.py", "old_text": "range(len(values) - size)",
                                 "new_text": "range(len(values) - size + 1)"}),
        call_chunk("trace_execution", {"target": test_id}),
        text_chunk("Fixed: the loop now includes the last window (start=7)."),
        # turn 2
        text_chunk("The range stopped one window early."),
    ])
    runner = ChatRunner(services)

    async def scenario():
        first = await drain(runner.stream_turn(request(cid, "window_sums in durations.py misses the last window: "
                                                            "test_windows fails, fix the bug")))
        await asyncio.sleep(0)
        session = getattr(services, dm.REGISTRY_ATTRIBUTE)[cid]
        second = await drain(runner.stream_turn(request(cid, "Thanks. In one sentence, what was the cause?")))
        await asyncio.sleep(0)
        return first, second, session

    first, second, session = asyncio.run(scenario())
    for events in (first, second):
        assert not [e for e in events if e["type"] == "error"], events
        assert events[-1]["type"] == "done"
    assert "range(len(values) - size + 1)" in (workspace / "durations.py").read_text(encoding="utf-8")

    protocol = session.protocol
    assert len(protocol.traces) == 3
    assert protocol.traces[0]["failed"] and not protocol.traces[-1]["failed"]
    assert protocol.reproduction_tool == "trace_execution" and protocol.verified
    sent = json.dumps(routed.main_calls)
    assert "L18 for (it=7): start=6" in sent                          # the model saw the runtime values
    assert "trace_execution on the failing reproduction" in sent       # instrument-stage note
    assert "Outcome: tests passed" in sent                            # the verification trace

    # The trace results are stored with the tool messages and the second turn's history rebuilds fine
    stored = services.conversations.list_messages(cid)
    assert "The range stopped one window early." in stored[-1]["content"]
    turn2 = json.dumps(routed.main_calls[-1])
    assert "trace_execution" in turn2
    assert getattr(services, dm.REGISTRY_ATTRIBUTE)[cid].protocol.active is False
