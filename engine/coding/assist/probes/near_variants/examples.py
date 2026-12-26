"""
The examples a changed function already has: the calls of the request ("slugify('Café') should give 'cafe'",
engine/agents/intent/detectors.py) and the calls of the project's tests, read with ast. Only plain values
(values.evaluate) are read: a call that needs a fixture or an object of the project is left out.

    from_tests(targets, tests)       tests: [(relative path, text)]; targets: qualname -> dotted module
    from_request(targets, text)      the request's own calls; "with input X returns Y" when one function can take it

A call belongs to a target when the test file imports it: `from pkg.mod import f`, `from pkg import f` (re-exported),
`import pkg.mod as m; m.f(...)`, or `Class.method(...)` with the class imported. Names are resolved from literal
assignments, the rows of @pytest.mark.parametrize and `for a, b in [(...), ...]`. A call inside pytest.raises /
assertRaises is kept apart (raises=True): it says that this input must fail, so it is never a variant to report.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import Any, Iterator

from engine.coding.assist.probes.near_variants.values import Unsupported, evaluate, show

UNKNOWN = object()                       # the expected value is not stated, or is not a plain value
MAX_ROWS = 12
REQUEST, TEST = "request", "test"
_RAISES = {"raises", "assertRaises", "assertRaisesRegex", "warns", "assertWarns"}


@dataclass
class Example:
    function: str                        # qualname of the target
    args: list
    kwargs: dict[str, Any] = field(default_factory=dict)
    expected: Any = UNKNOWN
    source: str = TEST
    test: str = ""                       # name of the test function
    path: str = ""
    raises: bool = False

    @property
    def label(self) -> str:
        parts = [show(arg) for arg in self.args] + [f"{name}={show(value)}" for name, value in self.kwargs.items()]
        return f"{self.function}({', '.join(parts)})"


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #

def _related(module: str, target: str) -> bool:
    """`from module import f`: the target's own module, a package that re-exports it, or another root for it."""
    return bool(module and target) and (module == target or target.startswith(module + ".")
                                        or module.endswith("." + target) or target.endswith("." + module))


def _imports(tree: ast.Module, targets: dict[str, str]) -> dict[str, str]:
    """Name used in the file ("slugify", "m.slugify", "Parser.parse") -> qualname of the target."""
    found: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = node.module or ""
            for alias in node.names:
                used, full = alias.asname or alias.name, f"{base}.{alias.name}".strip(".")
                for qualname, module in targets.items():
                    head, _, rest = qualname.partition(".")
                    if head == alias.name and (_related(base, module) or node.level):
                        found[f"{used}.{rest}" if rest else used] = qualname
                    elif _related(full, module):              # from pkg import mod
                        found[f"{used}.{qualname}"] = qualname
        elif isinstance(node, ast.Import):
            for alias in node.names:
                for qualname, module in targets.items():
                    if _related(alias.name, module):
                        found[f"{alias.asname or alias.name}.{qualname}"] = qualname
    return found


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else ""
    return ""


def _bind(target: ast.AST, value: Any, names: dict[str, Any]) -> dict[str, Any] | None:
    if isinstance(target, ast.Name):
        return {**names, target.id: value}
    if isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (tuple, list)) and len(target.elts) == len(value):
        for part, item in zip(target.elts, value):
            bound = _bind(part, item, names)
            if bound is None:
                return None
            names = bound
        return names
    return None


def _rows(node: ast.AST, names: dict[str, Any]) -> list[Any]:
    """The literal rows of a list (each on its own: one row with a fixture does not lose the others)."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "items":
        node = node.func.value
    elements: list[Any] = []
    if isinstance(node, ast.Dict):
        elements = [ast.Tuple(elts=[k, v]) for k, v in zip(node.keys, node.values) if k is not None]
    elif isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        elements = list(node.elts)
    elif isinstance(node, ast.Name) and node.id in names:
        value = names[node.id]
        return (list(value.items()) if isinstance(value, dict) else list(value))[:MAX_ROWS] \
            if isinstance(value, (list, tuple, dict)) else []
    rows = []
    for element in elements[:MAX_ROWS]:
        if isinstance(element, ast.Call) and _dotted(element.func).endswith("param"):       # pytest.param(a, b, id=...)
            element = ast.Tuple(elts=element.args) if len(element.args) != 1 else element.args[0]
        try:
            rows.append(evaluate(element, names))
        except Unsupported:
            continue
    return rows


def _parametrized(function: ast.AST, names: dict[str, Any]) -> list[dict[str, Any]]:
    """The name bindings of each parametrize row (one empty binding without parametrize)."""
    bindings = [dict(names)]
    for decorator in getattr(function, "decorator_list", []):
        if not (isinstance(decorator, ast.Call) and _dotted(decorator.func).endswith("parametrize")
                and len(decorator.args) >= 2):
            continue
        try:
            wanted = evaluate(decorator.args[0], names)
        except Unsupported:
            continue
        keys = [key.strip() for key in wanted.split(",")] if isinstance(wanted, str) else list(wanted)
        rows = _rows(decorator.args[1], names)
        grown = [{**binding, **(dict(zip(keys, row)) if len(keys) > 1 else {keys[0]: row})}
                 for binding in bindings for row in rows if len(keys) == 1 or (
                     isinstance(row, (tuple, list)) and len(row) == len(keys))]
        bindings = grown[:MAX_ROWS] or bindings
    return bindings


class _Reader:
    """The target calls of one test function, statement by statement (assignments bind, loops give one pass a row)."""

    def __init__(self, used: dict[str, str], test: str, path: str):
        self.used, self.test, self.path = used, test, path
        self.found: list[Example] = []

    def block(self, body: list[ast.stmt], names: dict[str, Any], raises: bool = False) -> dict[str, Any]:
        for statement in body:
            names = self.statement(statement, names, raises)
        return names

    def statement(self, node: ast.stmt, names: dict[str, Any], raises: bool) -> dict[str, Any]:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return names
        if isinstance(node, ast.For):
            for row in _rows(node.iter, names):
                bound = _bind(node.target, row, names)
                if bound is not None:
                    self.block(node.body, bound, raises)
            return names
        if isinstance(node, (ast.With, ast.AsyncWith)):
            fails = any(isinstance(item.context_expr, ast.Call)
                        and _dotted(item.context_expr.func).rsplit(".", 1)[-1] in _RAISES for item in node.items)
            return self.block(node.body, names, raises or fails)
        if isinstance(node, (ast.If, ast.While, ast.Try)):
            for part in ("body", "orelse", "finalbody"):
                names = self.block(getattr(node, part, []) or [], names, raises)
            return names
        self.calls(node, names, raises)
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            try:
                return _bind(node.targets[0], evaluate(node.value, names), names) or names
            except Unsupported:                           # the name holds something else from here on
                gone = {n.id for n in ast.walk(node.targets[0]) if isinstance(n, ast.Name)}
                return {name: value for name, value in names.items() if name not in gone}
        return names

    def calls(self, statement: ast.stmt, names: dict[str, Any], raises: bool) -> None:
        stated = dict(_stated(statement, names))
        for node in ast.walk(statement):
            if not isinstance(node, ast.Call):
                continue
            qualname = self.used.get(_dotted(node.func))
            if qualname is None or any(isinstance(arg, ast.Starred) for arg in node.args) \
                    or any(keyword.arg is None for keyword in node.keywords):
                continue
            try:
                args = [evaluate(arg, names) for arg in node.args]
                kwargs = {str(k.arg): evaluate(k.value, names) for k in node.keywords}
            except Unsupported:
                continue
            self.found.append(Example(qualname, args, kwargs, stated.get(id(node), UNKNOWN), TEST, self.test,
                                      self.path, raises))


def _stated(statement: ast.stmt, names: dict[str, Any]) -> Iterator[tuple[int, Any]]:
    """(id of the call, expected value) of `assert f(x) == y`, `assert f(x)`, assertEqual(f(x), y) and the like."""
    pairs: list[tuple[ast.AST, ast.AST]] = []
    if isinstance(statement, ast.Assert):
        test = statement.test
        if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], (ast.Eq, ast.Is)):
            pairs = [(test.left, test.comparators[0]), (test.comparators[0], test.left)]
        elif isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            return
    elif isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
        call = statement.value
        if _dotted(call.func).rsplit(".", 1)[-1] in ("assertEqual", "assertEquals", "assertIs") and len(call.args) >= 2:
            pairs = [(call.args[0], call.args[1]), (call.args[1], call.args[0])]
    for side, other in pairs:
        if isinstance(side, ast.Call):
            try:
                value = evaluate(other, names)
            except Unsupported:
                continue
            yield id(side), value
            if _dotted(side.func) == "list" and len(side.args) == 1:   # list(f(x)): the probe consumes a generator too
                yield id(side.args[0]), value


def from_tests(targets: dict[str, str], tests: list[tuple[str, str]]) -> list[Example]:
    found: list[Example] = []
    for path, text in tests:
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            continue
        used = _imports(tree, targets)
        if not used:
            continue
        module: dict[str, Any] = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                try:
                    module[node.targets[0].id] = evaluate(node.value, module)
                except Unsupported:
                    continue
        functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                     and node.name.startswith("test")]
        for function in functions:
            reader = _Reader(used, function.name, path)
            for names in _parametrized(function, module):
                reader.block(function.body, names)
            found += reader.found
    return found


# --------------------------------------------------------------------------- #
# The request
# --------------------------------------------------------------------------- #

def _value(text: str) -> Any:
    try:
        return evaluate(ast.parse(text.strip(), mode="eval").body)
    except (SyntaxError, ValueError):
        return UNKNOWN


def from_request(targets: dict[str, str], text: str, takes_one: dict[str, bool] | None = None) -> list[Example]:
    """The request's calls with their result. takes_one: the targets a single value can call ("with input X returns
    Y" is given to the only one)."""
    from engine.agents.intent.detectors import examples_of

    found: list[Example] = []
    single = [name for name, one in (takes_one or {}).items() if one]
    for item in examples_of(text):
        expected = _value(item["output"])
        try:
            node: ast.AST | None = ast.parse(item["input"].strip(), mode="eval").body
        except (SyntaxError, ValueError):
            continue
        if isinstance(node, ast.Call):
            name = _dotted(node.func)
            matches = [q for q in targets if name == q or name.endswith("." + q) or q.endswith("." + name)]
            if len(matches) != 1 or any(isinstance(arg, ast.Starred) for arg in node.args):
                continue
            try:
                args = [evaluate(arg) for arg in node.args]
                kwargs = {str(k.arg): evaluate(k.value) for k in node.keywords if k.arg}
            except Unsupported:
                continue
            found.append(Example(matches[0], args, kwargs, expected, REQUEST))
        elif len(single) == 1 and isinstance(node, (ast.Constant, ast.List, ast.Dict, ast.Tuple)):
            value = _value(item["input"])
            if value is not UNKNOWN:
                found.append(Example(single[0], [value], {}, expected, REQUEST))
    return found


__all__ = ["Example", "REQUEST", "TEST", "UNKNOWN", "from_request", "from_tests"]
