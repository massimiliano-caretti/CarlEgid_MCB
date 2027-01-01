"""
code_mode: several read / search / test calls batched in ONE short script (agent.code_mode, an EXPERIMENT, off by
default). [goose's own Terminal-Bench 2 runs: 50.6% -> 57.3% with code mode, same model; not an official submission:
CarlEgid keeps it off until its own A/B on the bench (TODO.md, Test list).]

The model writes a few lines of a small Python SUBSET in which the tools of the turn are functions:

    for name in ["parse", "render"]:
        print(code_graph(relation="callers", symbol=name, hops=2))
    hits = search_code(pattern="TODO")
    if hits.ok:
        print(len(hits.splitlines()), "lines")

and gets back ONE tool result (what it printed, or every call's output when it printed nothing).

The script is never executed by Python: Interpreter walks its syntax tree and evaluates only a whitelist (literals,
names, assignments, for / if / break / continue, comprehensions, arithmetic and comparisons, f-strings, subscripts, a
few builtins and string / list / dict methods), with bounds on steps, loop iterations, value sizes and tool calls. No
import, no attribute access beyond the whitelist, no def / class / while / try / with: nothing reaches the engine, the
file system or the network except through the tool functions.

Every tool function call goes through ToolContext.call_tool, i.e. the agent loop's normal path for one call
(engine/agents/loop/turn_tools.py -> _run_tool_safely): plan mode, network-user restrictions, injection caution, path
rules, the permission dialog and the destructive guard inside the tools. Only the read-only tools offered in the turn
and run_tests are callable inside; edits, commands, sub-agents and meta tools are refused (the model calls them
directly). Code mode is therefore never a way around a permission or a confirmation.

Prompt-cache contract: one tool with a fixed description, added at the first request of a coding turn when the
setting is on (the list of callable tools is in its error results, not in the schema). Off: prompts unchanged.

Programs (agent.code_mode_programs, off by default; engine/tools/code/code_program.py): the same interpreter, with a
script that declares its tools first (uses(...); any other call refused before anything runs), parallel(...) for a
bounded fan-out, a wall-clock bound that cancels the calls in flight, one lock per written resource, and only what
the script prints given back. Off: nothing here changes.
"""

from __future__ import annotations

import ast
import re
from typing import Any, Awaitable, Callable

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.core.service_views import SettingsView

MAX_SCRIPT_CHARS = 4000
MAX_STEPS = 20_000                 # evaluated nodes per script
MAX_ITERATIONS = 2_000             # loop / comprehension iterations per script
MAX_VALUE_CHARS = 1_000_000        # longest string / list a script may build
MAX_INT_BITS = 4096                # largest integer (repeated multiplication cannot exhaust memory / CPU)
DEFAULT_MAX_CALLS = 12


class ScriptError(Exception):
    """The script cannot go on (syntax outside the subset, a bound reached, an inner call refused)."""


class InnerCallRefused(Exception):
    """Raised by the call runner for a tool that may not be called inside code mode."""


class ToolOutput(str):
    """The text of an inner call's result; .ok tells whether the tool succeeded."""

    ok: bool

    def __new__(cls, text: str, ok: bool) -> "ToolOutput":
        value = super().__new__(cls, text)
        value.ok = ok
        return value


UNFINISHED = ToolOutput("(not finished: the script stopped first)", False)   # a program's call still in flight


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


def _bounded_range(*args):
    values = range(*[int(a) for a in args])
    if len(values) > MAX_ITERATIONS:
        raise ScriptError(f"range too long ({len(values)} items, max {MAX_ITERATIONS})")
    return list(values)


def _print_placeholder(*args):                     # replaced per interpreter (collects the printed text)
    return None


BUILTINS: dict[str, Callable] = {
    "print": _print_placeholder, "len": len, "str": str, "int": int, "float": float, "bool": bool, "range": _bounded_range,
    "sorted": sorted, "min": min, "max": max, "sum": sum, "list": list, "dict": dict, "enumerate": lambda x: list(enumerate(x)),
    "zip": lambda *x: list(zip(*x)), "any": any, "all": all, "abs": abs, "round": round,
}
METHODS: dict[type, set[str]] = {
    str: {"splitlines", "split", "strip", "lstrip", "rstrip", "lower", "upper", "startswith", "endswith", "replace",
          "count", "find", "join", "partition", "rpartition", "isdigit"},
    list: {"append", "count", "index"},
    dict: {"get", "keys", "values", "items"},
}
BIN_OPS = {
    ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b, ast.FloorDiv: lambda a, b: a // b, ast.Mod: lambda a, b: a % b,
}
COMPARE_OPS = {
    ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b, ast.Lt: lambda a, b: a < b,
    ast.LtE: lambda a, b: a <= b, ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b,
    ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b, ast.Is: lambda a, b: a is b,
    ast.IsNot: lambda a, b: a is not b,
}


class Interpreter:
    """Evaluates the whitelisted subset (see the module docstring); tool functions are awaited through call_tool."""

    def __init__(self, call_tool: Callable[[str, dict], Awaitable[ToolResult]], max_calls: int = DEFAULT_MAX_CALLS,
                 program: Any = None):
        self.call_tool = call_tool
        self.max_calls = max(1, int(max_calls or DEFAULT_MAX_CALLS))
        self.program = program                 # code_program.Program (agent.code_mode_programs), None = plain code mode
        self.started = 0                       # tool calls started (a program's parallel calls finish in any order)
        self.vars: dict[str, Any] = {}
        self.printed: list[str] = []
        self.calls: list[tuple[str, dict, ToolOutput]] = []
        self._steps = 0
        self._iterations = 0
        self.line = 0

    # ------------------------------------------------------------------ bounds
    def _step(self, node: ast.AST) -> None:
        self._steps += 1
        if self._steps > MAX_STEPS:
            raise ScriptError(f"the script is too long to evaluate (more than {MAX_STEPS} steps)")
        self.line = getattr(node, "lineno", self.line)

    def _iterate(self) -> None:
        self._iterations += 1
        if self._iterations > MAX_ITERATIONS:
            raise ScriptError(f"more than {MAX_ITERATIONS} loop iterations")

    @staticmethod
    def _sized(value: Any) -> Any:
        if isinstance(value, (str, list, tuple, dict)) and len(value) > MAX_VALUE_CHARS:
            raise ScriptError(f"value too large ({len(value)} items / characters)")
        if isinstance(value, int) and not isinstance(value, bool) and value.bit_length() > MAX_INT_BITS:
            raise ScriptError("number too large")
        return value

    # ------------------------------------------------------------------ statements
    async def run(self, source: str) -> None:
        try:
            tree = ast.parse(source, mode="exec")
        except SyntaxError as exc:
            self.line = exc.lineno or 0
            raise ScriptError(f"syntax error: {exc.msg}") from None
        body = tree.body if self.program is None else tree.body[self.program.check(tree, BUILTINS):]
        try:
            await self._block(body)
        except (_Break, _Continue):
            raise ScriptError("break / continue outside a loop") from None

    async def _block(self, body: list[ast.stmt]) -> None:
        for statement in body:
            await self._statement(statement)

    async def _statement(self, node: ast.stmt) -> None:
        self._step(node)
        if isinstance(node, ast.Expr):
            await self._eval(node.value)
        elif isinstance(node, ast.Assign):
            if len(node.targets) != 1:
                raise ScriptError("one assignment target at a time")
            self._assign(node.targets[0], await self._eval(node.value))
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
            operation = BIN_OPS.get(type(node.op))
            if operation is None or node.target.id not in self.vars:
                raise ScriptError("only +=, -=, *= ... on an existing variable")
            self.vars[node.target.id] = self._sized(operation(self.vars[node.target.id], await self._eval(node.value)))
        elif isinstance(node, ast.For):
            if node.orelse:
                raise ScriptError("for ... else is not supported")
            for item in self._iterable(await self._eval(node.iter)):
                self._iterate()
                self._assign(node.target, item)
                try:
                    await self._block(node.body)
                except _Continue:
                    continue
                except _Break:
                    break
        elif isinstance(node, ast.If):
            await self._block(node.body if await self._eval(node.test) else node.orelse)
        elif isinstance(node, ast.Pass):
            pass
        elif isinstance(node, ast.Break):
            raise _Break()
        elif isinstance(node, ast.Continue):
            raise _Continue()
        else:
            raise ScriptError(f"{type(node).__name__} is not allowed in code mode (allowed: assignments, for, if, "
                              "tool calls, print)")

    def _assign(self, target: ast.expr, value: Any) -> None:
        if isinstance(target, ast.Name):
            if target.id in BUILTINS:
                raise ScriptError(f"{target.id!r} is a builtin: pick another variable name")
            self.vars[target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)) and all(isinstance(e, ast.Name) for e in target.elts):
            values = list(self._iterable(value))
            if len(values) != len(target.elts):
                raise ScriptError(f"cannot unpack {len(values)} values into {len(target.elts)} names")
            for element, item in zip(target.elts, values):
                self._assign(element, item)
        else:
            raise ScriptError("assign to plain names only")

    @staticmethod
    def _iterable(value: Any):
        if isinstance(value, dict):
            return list(value)
        if isinstance(value, (list, tuple, str)):
            return value
        raise ScriptError(f"cannot iterate over {type(value).__name__}")

    # ------------------------------------------------------------------ expressions
    async def _eval(self, node: ast.expr) -> Any:
        self._step(node)
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in self.vars:
                return self.vars[node.id]
            raise ScriptError(f"name {node.id!r} is not defined")
        if isinstance(node, (ast.List, ast.Tuple)):
            values = [await self._eval(e) for e in node.elts if not isinstance(e, ast.Starred)]
            if len(values) != len(node.elts):
                raise ScriptError("starred expressions are not supported")
            return self._sized(values if isinstance(node, ast.List) else tuple(values))
        if isinstance(node, ast.Dict):
            if any(key is None for key in node.keys):
                raise ScriptError("** in a dict literal is not supported")
            return {await self._eval(k): await self._eval(v) for k, v in zip(node.keys, node.values)}
        if isinstance(node, ast.BinOp):
            operation = BIN_OPS.get(type(node.op))
            if operation is None:
                raise ScriptError(f"operator {type(node.op).__name__} is not supported")
            left, right = await self._eval(node.left), await self._eval(node.right)
            if isinstance(node.op, ast.Mult):
                # checked BEFORE multiplying, in both orders: 10**8 * [1] would allocate the list first
                sequence, times = (left, right) if isinstance(left, (str, list, tuple)) else (right, left)
                if isinstance(sequence, (str, list, tuple)) and isinstance(times, int) \
                        and len(sequence) * times > MAX_VALUE_CHARS:
                    raise ScriptError("value too large")
            if isinstance(node.op, ast.Mod) and isinstance(left, str):
                raise ScriptError("use an f-string instead of % formatting")
            try:
                return self._sized(operation(left, right))
            except (TypeError, ZeroDivisionError, ValueError) as exc:
                raise ScriptError(f"{type(exc).__name__}: {exc}") from None
        if isinstance(node, ast.UnaryOp):
            value = await self._eval(node.operand)
            if isinstance(node.op, ast.Not):
                return not value
            if isinstance(node.op, ast.USub):
                return -value
            if isinstance(node.op, ast.UAdd):
                return +value
            raise ScriptError("operator not supported")
        if isinstance(node, ast.BoolOp):
            value = None
            for operand in node.values:
                value = await self._eval(operand)
                if isinstance(node.op, ast.And) and not value:
                    return value
                if isinstance(node.op, ast.Or) and value:
                    return value
            return value
        if isinstance(node, ast.Compare):
            left = await self._eval(node.left)
            for op, comparator in zip(node.ops, node.comparators):
                right = await self._eval(comparator)
                try:
                    if not COMPARE_OPS[type(op)](left, right):
                        return False
                except TypeError as exc:
                    raise ScriptError(f"TypeError: {exc}") from None
                left = right
            return True
        if isinstance(node, ast.IfExp):
            return await self._eval(node.body if await self._eval(node.test) else node.orelse)
        if isinstance(node, ast.JoinedStr):
            parts = []
            for value in node.values:
                if isinstance(value, ast.FormattedValue):
                    item = await self._eval(value.value)
                    item = repr(item) if value.conversion == ord("r") else item
                    spec = await self._eval(value.format_spec) if value.format_spec is not None else ""
                    if any(len(number) > 4 for number in re.findall(r"\d+", str(spec))):
                        raise ScriptError("format width too large")
                    try:
                        parts.append(format(item, spec))
                    except (TypeError, ValueError) as exc:
                        raise ScriptError(f"format: {exc}") from None
                else:
                    parts.append(str(await self._eval(value)))
            return self._sized("".join(parts))
        if isinstance(node, ast.Subscript):
            value = await self._eval(node.value)
            if not isinstance(value, (str, list, tuple, dict)):
                raise ScriptError(f"cannot index {type(value).__name__}")
            if isinstance(node.slice, ast.Slice):
                bounds = [await self._eval(part) if part is not None else None
                          for part in (node.slice.lower, node.slice.upper, node.slice.step)]
                return value[slice(*bounds)]
            key = await self._eval(node.slice)
            try:
                return value[key]
            except (KeyError, IndexError, TypeError) as exc:
                raise ScriptError(f"{type(exc).__name__}: {exc}") from None
        if isinstance(node, ast.Attribute):
            value = await self._eval(node.value)
            if node.attr == "ok" and isinstance(value, ToolOutput):
                return value.ok
            raise ScriptError(f"attribute .{node.attr} is not available (tool results have .ok)")
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            items: list = []
            await self._comprehension(node.elt, node.generators, 0, items)
            return items
        if isinstance(node, ast.Call):
            return await self._call(node)
        raise ScriptError(f"{type(node).__name__} is not allowed in code mode")

    async def _comprehension(self, element: ast.expr, generators: list[ast.comprehension], level: int, out: list,
                             leaf: Callable[[ast.expr], Awaitable[Any]] | None = None) -> None:
        if level == len(generators):
            out.append(await (leaf or self._eval)(element))
            self._sized(out)
            return
        generator = generators[level]
        if generator.is_async:
            raise ScriptError("async comprehensions are not supported")
        for item in self._iterable(await self._eval(generator.iter)):
            self._iterate()
            self._assign(generator.target, item)
            if all([await self._eval(condition) for condition in generator.ifs]):
                await self._comprehension(element, generators, level + 1, out, leaf)

    async def _call(self, node: ast.Call) -> Any:
        if any(isinstance(a, ast.Starred) for a in node.args):
            raise ScriptError("*args is not supported")
        func = node.func
        if isinstance(func, ast.Name) and func.id in BUILTINS:
            args = [await self._eval(a) for a in node.args]
            if func.id == "print":
                if node.keywords:
                    raise ScriptError("print takes no keyword arguments here")
                self.printed.append(" ".join(str(a) for a in args))
                self._sized("\n".join(self.printed))
                return None
            kwargs = {}
            for keyword in node.keywords:
                if keyword.arg not in ("reverse",):
                    raise ScriptError(f"{func.id}() keyword {keyword.arg!r} is not supported")
                kwargs[keyword.arg] = await self._eval(keyword.value)
            try:
                return self._sized(BUILTINS[func.id](*args, **kwargs))
            except ScriptError:
                raise
            except Exception as exc:
                raise ScriptError(f"{func.id}(): {type(exc).__name__}: {exc}") from None
        if isinstance(func, ast.Name) and self.program is not None and func.id == "parallel":
            return await self.program.parallel(self, node)
        if isinstance(func, ast.Name):
            return await self._tool(func.id, await self.tool_arguments(node))
        if isinstance(func, ast.Attribute):
            owner = await self._eval(func.value)
            kind = next((t for t in METHODS if isinstance(owner, t)), None)
            if kind is None or func.attr not in METHODS[kind]:
                raise ScriptError(f"method .{func.attr}() is not available here")
            if node.keywords:
                raise ScriptError(f".{func.attr}() takes positional arguments only here")
            args = [await self._eval(a) for a in node.args]
            _check_growth(owner, func.attr, args)
            try:
                result = getattr(owner, func.attr)(*args)
            except Exception as exc:
                raise ScriptError(f".{func.attr}(): {type(exc).__name__}: {exc}") from None
            if func.attr in ("keys", "values", "items"):
                result = list(result)
            return self._sized(result)
        raise ScriptError("only tool functions, builtins and string / list / dict methods can be called")

    async def tool_arguments(self, node: ast.Call) -> dict:
        """The keyword arguments of a tool call, evaluated (a program's parallel() plans its calls with them)."""
        if node.args:
            raise ScriptError(f"call tools with keyword arguments only, e.g. {getattr(node.func, 'id', 'tool')}(path='...')")
        arguments: dict = {}
        for keyword in node.keywords:
            value = await self._eval(keyword.value)
            if keyword.arg is None:
                if not isinstance(value, dict):
                    raise ScriptError("** needs a dict")
                arguments.update(value)
            else:
                arguments[keyword.arg] = value
        return arguments

    async def _tool(self, name: str, arguments: dict) -> ToolOutput:
        if self.started >= self.max_calls:
            raise ScriptError(f"at most {self.max_calls} tool calls per script")
        if self.program is not None:
            return await self.program.call(self, name, arguments)
        self.started += 1
        try:
            result = await self.call_tool(name, arguments)
        except InnerCallRefused as exc:
            raise ScriptError(str(exc)) from None
        output = ToolOutput(result.output or "", bool(result.ok))
        self.calls.append((name, arguments, output))
        return output


def _check_growth(owner: Any, method: str, args: list) -> None:
    """Methods whose result can be far larger than their inputs are checked BEFORE they run."""
    if method == "replace" and isinstance(owner, str) and len(args) >= 2 and isinstance(args[0], str) \
            and isinstance(args[1], str):
        count = owner.count(args[0]) if args[0] else len(owner) + 1
        if len(owner) + count * len(args[1]) > MAX_VALUE_CHARS:
            raise ScriptError("value too large")
    if method == "join" and isinstance(owner, str) and args and isinstance(args[0], (list, tuple)):
        items = args[0]
        if len(owner) * len(items) + sum(len(str(item)) for item in items) > MAX_VALUE_CHARS:
            raise ScriptError("value too large")


def _call_label(name: str, arguments: dict) -> str:
    shown = ", ".join(f"{key}={value!r}"[:80] for key, value in list(arguments.items())[:4])
    return f"{name}({shown})"


class CodeModeTool(Tool):
    name = "code_mode"
    group = "files"
    description = (
        "Batches several read / search / test calls in one short script (a small Python subset: assignments, for, if, "
        "comprehensions, f-strings, print, len, sorted; no import / def / while). The turn's read-only tools and "
        "run_tests are functions with keyword arguments, e.g. for f in ['a.py', 'b.py']: print(file_outline(path=f)). "
        "Each returns its text (.ok = success) and keeps its own permissions. One result: what you print (else every "
        "output). Edits and commands: call them directly."
    )
    input_schema = {
        "type": "object",
        "properties": {"script": {"type": "string", "maxLength": MAX_SCRIPT_CHARS,
                                  "description": "The script (a few lines)"}},
        "required": ["script"],
    }

    def permission_summary(self, arguments: dict) -> str:
        return msg("Run a batch of read-only tool calls:\n\n{script}", script=str(arguments.get("script") or "")[:2000])

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        script = str(arguments.get("script") or "")
        if not script.strip():
            return ToolResult.failure("empty script")
        if len(script) > MAX_SCRIPT_CHARS:
            return ToolResult.failure(f"script too long ({len(script)} characters, max {MAX_SCRIPT_CHARS}): split it")
        if context.call_tool is None:
            return ToolResult.failure("code mode is not active in this turn: call the tools directly")
        services: SettingsView = context.services
        settings = services.settings.agent
        program = None
        if getattr(settings, "code_mode_programs", False) is True:      # off: the plain code mode, unchanged
            from engine.tools.code.code_program import program_for
            program = program_for(context.call_tool, settings)
        interpreter = Interpreter(context.call_tool, int(getattr(settings, "code_mode_max_calls", DEFAULT_MAX_CALLS) or 0),
                                  program)
        error = ""
        try:
            await (interpreter.run(script) if program is None else program.run(interpreter.run(script)))
        except ScriptError as exc:
            error = f"Script stopped at line {interpreter.line}: {exc}"
        return ToolResult(truncate(compose(interpreter, error), settings.max_tool_output_chars), ok=not error)


def compose(interpreter: Interpreter, error: str = "") -> str:
    """
    The single result of a script: the call list, then what it printed (or every call's output). A program gives back
    only what it printed: the intermediate outputs never reach the model.
    """
    failed = sum(1 for _, _, output in interpreter.calls if not output.ok)
    lines = [f"Code mode: {len(interpreter.calls)} tool call(s), {failed} failed."]
    lines += [f"  {i}. {_call_label(name, args)} -> "
              f"{'not finished' if out is UNFINISHED else 'ok' if out.ok else 'FAILED'}, {len(out)} chars"
              for i, (name, args, out) in enumerate(interpreter.calls, 1)]
    if interpreter.program is not None:
        lines += interpreter.program.summary_lines()
    if interpreter.printed:
        lines += ["--- printed ---", "\n".join(interpreter.printed)]
    elif interpreter.program is not None:
        lines.append("Nothing printed: a program gives back only what it prints.")
    else:
        for i, (name, args, out) in enumerate(interpreter.calls, 1):
            lines += [f"--- [{i}] {_call_label(name, args)} ---", str(out)]
    if error:
        lines.append(error)
    return "\n".join(lines)
