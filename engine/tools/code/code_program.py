"""
Programs in code mode (agent.code_mode_programs, off by default; TODO A63-09): the code_mode interpreter
(engine/tools/code/code_mode.py) running a script as a small PROGRAM that chains selected calls, filters what they
return and runs a bounded fan-out. It extends code mode; there is no second executor and no new tool schema.

    uses("file_outline", "search_code")                 # first: every tool the program calls
    outlines = parallel(file_outline(path=f) for f in ["a.py", "b.py", "c.py"])
    for f, text in zip(["a.py", "b.py", "c.py"], outlines):
        if text.ok and "class " in text:
            print(f, len(text.splitlines()))

  declared tools    uses("name", ...) statements open the script (string literals only). The whole script is read
                    before anything runs: a call to a tool it did not declare, a declaration of a tool code mode may
                    not call in this turn, or a script without uses(...) is refused with every name in the message,
                    and no call has started. Each call is checked again when it starts.
  parallel(...)     a list of tool calls, or one tool call over a comprehension; at most MAX_PARALLEL at once
                    (limit=1..MAX_PARALLEL); the results come back in the order of the list. The calls are planned
                    first: more than the script's call bound refuses the batch before any of them starts.
  one door          every call is the turn's ordinary inner call (engine/agents/loop/turn_tools.py run_inner_call):
                    the tools offered in this turn, the read / search / test limit, the loop's _run_tool_safely with
                    its restrictions, path rules and permission dialog, the audit log and the turn trace.
  resources         a call that is not read-only (run_tests today) holds one lock per resource it writes, taken in
                    a fixed order: the tool itself (its own files: run_tests' report of the chat) and each target
                    path. Two such calls on the same resource run one after the other, in the order of the script.
  wall clock        max_seconds (agent.code_mode_max_seconds) for the whole program; the time an approval dialog of
                    the chat is open does not count (the person's time, as for the chat budget). Past it, the calls
                    in flight are cancelled and awaited, and the result says which ones they were.
  filtered output   the model gets the call list and what the program printed, never the intermediate outputs.

Approval waits stay inspectable: an inner call that needs a dialog is the normal permission request of the chat
(PermissionManager.waiting lists it), and the result reports how long the program waited for answers.
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import time
from typing import Any, Awaitable, Callable

from engine.tools.code.code_mode import BUILTINS, UNFINISHED, InnerCallRefused, ScriptError, ToolOutput

USES, PARALLEL = "uses", "parallel"
MAX_PARALLEL = 4
DEFAULT_MAX_SECONDS = 900.0                  # as long as one run_tests may take (TEST_TIMEOUT_S)
TICK_S = 0.1
FORM = ("a program starts with uses('tool_a', 'tool_b', ...) naming every tool it calls: put e.g. "
        "uses('read_file', 'search_code') on its first line")
PARALLEL_FORM = ("parallel() takes a list of tool calls or one tool call over a comprehension, e.g. "
                 "parallel(read_file(path=f) for f in files) or parallel([read_file(path='a'), search_code(pattern='x')], "
                 f"limit=2) (limit 1..{MAX_PARALLEL})")
PROGRAM_NOTE = (
    "[Code mode programs] A code_mode script starts with uses('tool', ...) naming every tool it calls (any other call "
    "is refused before anything runs); parallel(tool(arg=x) for x in items) runs up to " + str(MAX_PARALLEL) + " calls "
    "at once, results in order; only what the script prints comes back; it stops after {seconds:g} s (approval waits "
    "not counted)."
)


def program_for(door: Any, settings: Any) -> "Program":
    """The program of one code_mode call: the door's checks (turn_tools.InnerCalls) and the agent settings' bound."""
    return Program(refusal=getattr(door, "refusal", None), resources=getattr(door, "resources", None),
                   waiting=getattr(door, "waiting", None), max_seconds=max_seconds(settings))


def max_seconds(settings: Any) -> float:
    try:
        value = float(getattr(settings, "code_mode_max_seconds", DEFAULT_MAX_SECONDS) or DEFAULT_MAX_SECONDS)
    except (TypeError, ValueError):
        value = DEFAULT_MAX_SECONDS
    return max(1.0, value)


def _tool_call(node: ast.AST, builtins: dict) -> str:
    """The tool name of a call node ("" when it is not a tool call: a builtin, a method, uses / parallel)."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id not in builtins \
            and node.func.id not in (USES, PARALLEL):
        return node.func.id
    return ""


class Program:
    def __init__(self, refusal: Callable[[str], str] | None = None,
                 resources: Callable[[str, dict], "list[str] | None"] | None = None,
                 waiting: Callable[[], int] | None = None, max_seconds: float = DEFAULT_MAX_SECONDS,
                 clock: Callable[[], float] = time.monotonic):
        self._refusal = refusal                  # name -> "" or why code mode may not call it in this turn
        self._resources = resources              # (name, arguments) -> what it writes (None = a read)
        self._waiting = waiting                  # () -> approval dialogs of the chat open now
        self._clock = clock
        self.max_seconds = float(max_seconds)
        self.declared: tuple[str, ...] = ()
        self.in_flight: dict[int, str] = {}      # slot of interpreter.calls -> tool name
        self.waited_s = 0.0                      # time spent with an approval dialog open (not counted)
        self.max_concurrent = 0
        self._locks: dict[str, asyncio.Lock] = {}

    # ------------------------------------------------------------------ before anything runs
    def check(self, tree: ast.Module, builtins: dict) -> int:
        """The declared tools (the leading uses(...) statements); refuses the script before any call. -> first statement"""
        declared: list[str] = []
        start = 0
        for statement in tree.body:
            call = statement.value if isinstance(statement, ast.Expr) else None
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == USES):
                break
            if call.keywords or not call.args or not all(isinstance(a, ast.Constant) and isinstance(a.value, str)
                                                         for a in call.args):
                raise ScriptError("uses() takes the tool names as plain strings, e.g. uses('read_file', 'search_code')")
            declared += [a.value for a in call.args]
            start += 1
        if not declared:
            raise ScriptError(FORM)
        problems = []
        for node in ast.walk(ast.Module(body=tree.body[start:], type_ignores=[])):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == USES:
                problems.append(f"uses() at line {node.lineno} (declarations come first)")
            elif (name := _tool_call(node, builtins)) and name not in declared:
                problems.append(f"{name} at line {node.lineno} is not declared in uses(...)")
        for name in dict.fromkeys(declared):
            reason = self._refusal(name) if self._refusal is not None else ""
            if reason:
                problems.append(reason)
        if problems:
            raise ScriptError("program refused before any call: " + "; ".join(dict.fromkeys(problems)))
        self.declared = tuple(dict.fromkeys(declared))
        return start

    # ------------------------------------------------------------------ one call
    def reserve(self, interpreter: Any, name: str, arguments: dict) -> int:
        """The slot of a call in interpreter.calls (taken in the order of the script, before it starts)."""
        if name not in self.declared:
            raise ScriptError(f"{name} is not declared in uses(...): the program may call only "
                              f"{', '.join(self.declared)}")
        if interpreter.started >= interpreter.max_calls:
            raise ScriptError(f"at most {interpreter.max_calls} tool calls per script")
        interpreter.started += 1
        interpreter.calls.append((name, arguments, UNFINISHED))
        return len(interpreter.calls) - 1

    async def call(self, interpreter: Any, name: str, arguments: dict, slot: int | None = None) -> ToolOutput:
        slot = self.reserve(interpreter, name, arguments) if slot is None else slot
        self.in_flight[slot] = name
        self.max_concurrent = max(self.max_concurrent, len(self.in_flight))
        try:
            async with self._holding(name, arguments):
                result = await interpreter.call_tool(name, arguments)
        except InnerCallRefused as exc:
            interpreter.calls[slot] = (name, arguments, ToolOutput(f"refused: {exc}", False))
            raise ScriptError(str(exc)) from None
        finally:
            self.in_flight.pop(slot, None)
        output = ToolOutput(result.output or "", bool(result.ok))
        interpreter.calls[slot] = (name, arguments, output)
        return output

    @contextlib.asynccontextmanager
    async def _holding(self, name: str, arguments: dict):
        """The locks of what the call writes, in a fixed order (two writers of one resource: one after the other)."""
        keys = self._resources(name, arguments) if self._resources is not None else None
        async with contextlib.AsyncExitStack() as stack:
            for key in sorted(set(keys or ())):
                await stack.enter_async_context(self._locks.setdefault(key, asyncio.Lock()))
            yield

    # ------------------------------------------------------------------ parallel(...)
    async def parallel(self, interpreter: Any, node: ast.Call) -> list[ToolOutput]:
        if len(node.args) != 1 or any(keyword.arg != "limit" for keyword in node.keywords):
            raise ScriptError(PARALLEL_FORM)
        limit = MAX_PARALLEL
        for keyword in node.keywords:
            value = await interpreter._eval(keyword.value)
            if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= MAX_PARALLEL:
                raise ScriptError(PARALLEL_FORM)
            limit = value
        source = node.args[0]
        planned: list[tuple[str, dict]] = []

        async def plan(element: ast.expr) -> tuple[str, dict]:
            name = _tool_call(element, BUILTINS)
            if not name:
                raise ScriptError(PARALLEL_FORM)
            return name, await interpreter.tool_arguments(element)

        if isinstance(source, (ast.List, ast.Tuple)):
            planned = [await plan(element) for element in source.elts]
        elif isinstance(source, (ast.ListComp, ast.GeneratorExp)):
            await interpreter._comprehension(source.elt, source.generators, 0, planned, leaf=plan)
        else:
            raise ScriptError(PARALLEL_FORM)
        if interpreter.started + len(planned) > interpreter.max_calls:
            raise ScriptError(f"parallel() plans {len(planned)} calls: at most {interpreter.max_calls} tool calls per "
                              f"script ({interpreter.started} already made)")
        slots = [self.reserve(interpreter, name, arguments) for name, arguments in planned]
        gate = asyncio.Semaphore(limit)

        async def bounded(slot: int, name: str, arguments: dict) -> ToolOutput:
            async with gate:
                return await self.call(interpreter, name, arguments, slot)

        tasks = [asyncio.ensure_future(bounded(slot, *item)) for slot, item in zip(slots, planned)]
        try:
            return list(await asyncio.gather(*tasks))
        except BaseException:                    # a refused call or the clock: the others are cancelled and awaited
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise

    # ------------------------------------------------------------------ the wall clock
    async def run(self, work: Awaitable[None]) -> None:
        """Runs the interpreter; past max_seconds (approval waits excluded) cancels it and raises ScriptError."""
        task = asyncio.ensure_future(work)
        spent, last = 0.0, self._clock()
        try:
            while True:
                await asyncio.wait({task}, timeout=TICK_S)
                now = self._clock()
                if self._waiting is not None and self._waiting():
                    self.waited_s += now - last
                else:
                    spent += now - last
                last = now
                if task.done():
                    task.result()                # the script's own ScriptError, if any
                    return
                if spent > self.max_seconds:
                    running = sorted(set(self.in_flight.values()))
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                    cancelled = f"; cancelled in flight: {', '.join(running)}" if running else ""
                    raise ScriptError(f"the program ran past its {self.max_seconds:g} s (approval waits not counted) "
                                      f"and was stopped{cancelled}")
        except asyncio.CancelledError:           # the turn stopped: nothing of the program goes on
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            raise

    def summary_lines(self) -> list[str]:
        if self.waited_s >= 0.05:
            return [f"Approval dialogs open during the program: {self.waited_s:.1f} s (not counted in its time)."]
        return []
