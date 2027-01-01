"""
What a Python module does with its inputs, read from the ast (agent.test_evidence), so the generated inputs reach
the places mutation testing changes:

  boundaries   every comparison of a parameter, a local derived from one (`kg = grams / 1000; if kg > 5` gives
               grams 5000), an attribute (`tariff.grace_minutes`, `self.limit`), a length, or an argument of min / max,
               with a number or a constant (folded: `24 * 60`; a dataclass / __init__ default: `hold_minutes = 10`)
  choices      the literals a value is compared with or looked up by (`zone in ZONES`, `kind == "dvd"`, RATES[tier])
  time         every duration the code writes or compares (timedelta(minutes=HOLD), total_seconds() / 60 <= 15,
               (b - a).days > 14) and every part it compares (d.hour >= 14, d.weekday() >= 5)
  temporal     the parameters used as dates / datetimes (annotation, the attributes read, arithmetic with timedelta)
  formats      the text a parameter holds when the code parses it (splitlines, split, partition, re.match, int(),
               date.fromisoformat, strptime): texts.py builds samples from it
  relations    `if a < b: raise ...` between two values: the inputs keep them in the allowed order, and the edges
               put them equal and one step apart
Nothing runs; everything is a best effort that never raises.
"""

from __future__ import annotations

import ast
from decimal import Decimal, InvalidOperation

from engine.coding.assist.test_evidence.temporal import DAY, TimeFacts
from engine.coding.assist.test_evidence.values import Boundary

TIME_UNITS = {"weeks": 7 * DAY, "days": DAY, "hours": 3600, "minutes": 60, "seconds": 1, "milliseconds": 0.001}
DATE_ATTRS = {"hour", "minute", "second", "year", "month", "day", "weekday", "isoweekday", "date", "time",
              "isoformat", "strftime", "timestamp", "replace", "astimezone", "toordinal", "isocalendar"}
PART_ATTRS = {"hour", "minute", "day", "month", "weekday", "isoweekday"}
TEXT_METHODS = {"strip", "lower", "upper", "casefold", "lstrip", "rstrip", "title", "replace", "removeprefix",
                "removesuffix"}
CONVERTERS = {"int": "int", "float": "float", "Decimal": "dec"}
COMPARE_SWAP = {ast.Lt: ast.Gt, ast.LtE: ast.GtE, ast.Gt: ast.Lt, ast.GtE: ast.LtE}


def fold(node: ast.AST | None, constants: dict) -> Decimal | None:
    """A number the expression always has (literals, constants, + - * / // of them)."""
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return Decimal(str(node.value))
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            return Decimal(node.value.strip()) if node.value.strip() else None
        except InvalidOperation:
            return None
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        inner = fold(node.operand, constants)
        return -inner if inner is not None else None
    if isinstance(node, (ast.Name, ast.Attribute)):
        text = constants.get(node.id if isinstance(node, ast.Name) else node.attr)
        try:
            return Decimal(text) if text not in (None, "") else None
        except InvalidOperation:
            return None
    if isinstance(node, ast.Call) and _call_name(node) in ("Decimal", "int", "float") and len(node.args) == 1:
        return fold(node.args[0], constants)
    if isinstance(node, ast.BinOp):
        left, right = fold(node.left, constants), fold(node.right, constants)
        if left is None or right is None:
            return None
        try:
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div) and right:
                return left / right
            if isinstance(node.op, ast.FloorDiv) and right:
                return left // right
        except InvalidOperation:
            return None
    return None


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Call):
        node = node.func
    return getattr(node, "id", getattr(node, "attr", ""))


def number_text(value: Decimal) -> str:
    value = value.normalize() if value == value.to_integral_value() else value
    text = format(value, "f")
    return text[:-2] if text.endswith(".0") else text


def collect_constants(tree: ast.Module) -> tuple[dict, dict, dict, dict]:
    """(numbers, collections, durations, tables): module / class constants, dataclass field and __init__ defaults (by
    name), the literal members of tuple / list / set / dict constants, timedelta constants (seconds, step), and the
    numbers of table constants (a dict's values: position 0; a list of tuples: per position)."""
    numbers: dict[str, str] = {}
    collections: dict[str, list] = {}
    durations: dict[str, tuple[float, float]] = {}
    tables: dict[str, dict[int, list[Decimal]]] = {}
    scopes = [tree.body] + [n.body for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
    for _ in range(2):                                             # constants defined from other constants
        for body in scopes:
            for node in body:
                targets = node.targets if isinstance(node, ast.Assign) else \
                    [node.target] if isinstance(node, ast.AnnAssign) else []
                value = getattr(node, "value", None)
                for target in targets:
                    if not isinstance(target, ast.Name) or value is None:
                        continue
                    number = fold(value, numbers)
                    if number is not None:
                        numbers[target.id] = number_text(number)
                    members = literal_members(value)
                    if members:
                        collections[target.id] = members
                    duration = timedelta_seconds(value, numbers)
                    if duration is not None:
                        durations[target.id] = duration
                    table = table_numbers(value, numbers)
                    if table:
                        tables[target.id] = table
    for node in ast.walk(tree):                                   # __init__(self, limit=10) / self.limit = limit
        if isinstance(node, ast.FunctionDef) and node.name == "__init__":
            args = node.args
            positional = args.args[len(args.args) - len(args.defaults):]
            for arg, default in list(zip(positional, args.defaults)) + list(zip(args.kwonlyargs, args.kw_defaults)):
                number = fold(default, numbers)
                if number is not None:
                    numbers.setdefault(arg.arg, number_text(number))
    return numbers, collections, durations, tables


def table_numbers(node: ast.AST, numbers: dict) -> dict[int, list[Decimal]]:
    """{position: numbers} of a dict's values (position 0) or of the rows of a list / tuple of tuples."""
    found: dict[int, list[Decimal]] = {}
    if isinstance(node, ast.Dict):
        rows = [[v] for v in node.values]
    elif isinstance(node, (ast.List, ast.Tuple)) and node.elts and all(isinstance(e, (ast.Tuple, ast.List))
                                                                       for e in node.elts):
        rows = [list(e.elts) for e in node.elts]
    else:
        return found
    for row in rows:
        for position, cell in enumerate(row):
            value = fold(cell, numbers)
            if value is not None:
                found.setdefault(position, []).append(value)
    return found


def literal_members(node: ast.AST) -> list:
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        items = node.elts
    elif isinstance(node, ast.Dict):
        items = [k for k in node.keys if k is not None]
    elif isinstance(node, ast.Call) and _call_name(node) in ("frozenset", "set", "tuple") and node.args:
        return literal_members(node.args[0])
    else:
        return []
    found = [i.value for i in items if isinstance(i, ast.Constant) and isinstance(i.value, (str, int, float))
             and not isinstance(i.value, bool)]
    return found if len(found) == len(items) else []


def timedelta_seconds(node: ast.AST, numbers: dict) -> tuple[float, float] | None:
    """timedelta(minutes=15) -> (900, 60); timedelta(days=LOAN_DAYS) with the constant folded."""
    if not (isinstance(node, ast.Call) and _call_name(node) == "timedelta"):
        return None
    total, step = Decimal(0), None
    for keyword in node.keywords:
        unit = TIME_UNITS.get(keyword.arg or "")
        value = fold(keyword.value, numbers)
        if unit is None or value is None:
            return None
        total += value * Decimal(str(unit))
        step = unit if step is None else min(step, unit)
    if node.args:
        value = fold(node.args[0], numbers)
        if value is None:
            return None
        total += value * DAY
        step = DAY if step is None else step
    return (float(total), float(step)) if step is not None else None


class FunctionFlow:
    """Data flow inside one function: which parameters each local comes from, and how."""

    def __init__(self, function: ast.FunctionDef | ast.AsyncFunctionDef):
        args = function.args
        self.params = [a.arg for a in args.posonlyargs + args.args + args.kwonlyargs if a.arg not in ("self", "cls")]
        self.defs: dict[str, ast.AST] = {}
        self.pairs: dict[str, tuple[ast.AST, int]] = {}            # a, b = divmod(x, K): a -> (x, 0) / (x, 1)
        self.loop_items: dict[str, ast.AST] = {}
        self.loop_pos: dict[str, tuple[ast.AST, int]] = {}      # for limit, price in TABLE: limit -> (TABLE, 0)
        self.returns: dict = {}                                    # function name -> (its flow, return values)
        nodes = sorted((n for n in ast.walk(function) if hasattr(n, "lineno")), key=lambda n: (n.lineno, n.col_offset))
        for node in nodes:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    self._bind(target, node.value)
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)) and isinstance(node.target, ast.Name) and node.value:
                self.defs.setdefault(node.target.id, node.value)
            elif isinstance(node, (ast.For, ast.comprehension)):
                self._loop(node.target, node.iter)
        for node in ast.walk(function):
            if isinstance(node, ast.comprehension):
                self._loop(node.target, node.iter)

    def _bind(self, target: ast.AST, value: ast.AST) -> None:
        if isinstance(target, ast.Name):
            self.defs.setdefault(target.id, value)
        elif isinstance(target, ast.Tuple):
            for index, element in enumerate(target.elts):
                if isinstance(element, ast.Name):
                    self.pairs.setdefault(element.id, (value, index))
                    self.defs.setdefault(element.id, value)

    def _loop(self, target: ast.AST, iterable: ast.AST) -> None:
        if isinstance(iterable, ast.Call) and _call_name(iterable) == "enumerate" and iterable.args \
                and isinstance(target, ast.Tuple) and len(target.elts) == 2:
            target, iterable = target.elts[1], iterable.args[0]
        if isinstance(target, ast.Name):
            self.loop_items.setdefault(target.id, iterable)
            self.defs.setdefault(target.id, iterable)
        elif isinstance(target, ast.Tuple):
            for position, element in enumerate(target.elts):
                if isinstance(element, ast.Name):
                    self.defs.setdefault(element.id, iterable)
                    self.loop_pos.setdefault(element.id, (iterable, position))

    def roots(self, node: ast.AST, depth: int = 0) -> set[str]:
        """The parameters an expression reads (through locals, at most 6 assignments deep)."""
        found: set[str] = set()
        if depth > 6:
            return found
        for name in (n.id for n in ast.walk(node) if isinstance(n, ast.Name)):
            if name in self.params:
                found.add(name)
            elif name in self.defs and self.defs[name] is not node:
                found |= self.roots(self.defs[name], depth + 1)
        return found

    def linear(self, node: ast.AST, root: str, constants: dict, depth: int = 0) -> tuple[Decimal, Decimal] | None:
        """(a, b) with node == a * root + b, when node is linear in the parameter root (else None)."""
        if depth > 6:
            return None
        if isinstance(node, ast.Name):
            if node.id == root:
                return Decimal(1), Decimal(0)
            if node.id in self.defs and node.id not in self.pairs:
                return self.linear(self.defs[node.id], root, constants, depth + 1)
            return None
        if isinstance(node, ast.Call) and _call_name(node) in ("int", "float", "Decimal", "round", "ceil", "floor",
                                                                "abs") and node.args:
            return self.linear(node.args[0], root, constants, depth + 1)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            inner = self.linear(node.operand, root, constants, depth + 1)
            return (-inner[0], -inner[1]) if inner else None
        if isinstance(node, ast.BinOp):
            left, right = fold(node.left, constants), fold(node.right, constants)
            if right is not None and left is None:
                inner = self.linear(node.left, root, constants, depth + 1)
                if inner is None:
                    return None
                a, b = inner
                if isinstance(node.op, ast.Add):
                    return a, b + right
                if isinstance(node.op, ast.Sub):
                    return a, b - right
                if isinstance(node.op, ast.Mult):
                    return a * right, b * right
                if isinstance(node.op, (ast.Div, ast.FloorDiv)) and right:
                    return a / right, b / right
            if left is not None and right is None:
                inner = self.linear(node.right, root, constants, depth + 1)
                if inner is None:
                    return None
                a, b = inner
                if isinstance(node.op, ast.Add):
                    return a, b + left
                if isinstance(node.op, ast.Sub):
                    return -a, left - b
                if isinstance(node.op, ast.Mult):
                    return a * left, b * left
        return None

    def seconds_per_unit(self, node: ast.AST, constants: dict, depth: int = 0) -> float | None:
        """How many seconds one unit of a value derived from a time difference is (minutes: 60), else None."""
        if depth > 6:
            return None
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "total_seconds":
            return 1.0
        if isinstance(node, ast.Attribute) and node.attr in ("days", "seconds"):
            return float(DAY) if node.attr == "days" else 1.0
        if isinstance(node, ast.Name) and node.id in self.pairs:
            value, index = self.pairs[node.id]
            if isinstance(value, ast.Call) and _call_name(value) == "divmod" and len(value.args) == 2:
                inner = self.seconds_per_unit(value.args[0], constants, depth + 1)
                divisor = fold(value.args[1], constants)
                if inner is None:
                    return None
                return inner * float(divisor) if index == 0 and divisor else inner
            return None
        if isinstance(node, ast.Name) and node.id in self.defs:
            return self.seconds_per_unit(self.defs[node.id], constants, depth + 1)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in self.returns:
            flow, values = self.returns[node.func.id]
            for value in values:
                found = flow.seconds_per_unit(value, constants, depth + 1) if flow is not self else None
                if found is not None:
                    return found
            return None
        if isinstance(node, ast.Call) and _call_name(node) in ("int", "float", "round", "ceil", "floor", "abs") \
                and node.args:
            return self.seconds_per_unit(node.args[0], constants, depth + 1)
        if isinstance(node, ast.UnaryOp):
            return self.seconds_per_unit(node.operand, constants, depth + 1)
        if isinstance(node, ast.BinOp):
            right = fold(node.right, constants)
            inner = self.seconds_per_unit(node.left, constants, depth + 1)
            if inner is not None and right:
                if isinstance(node.op, (ast.Div, ast.FloorDiv)):
                    return inner * float(right)
                if isinstance(node.op, ast.Mult):
                    return inner / float(right)
                return inner
        return None


def subject_name(node: ast.AST) -> tuple[str, str]:
    """(name, measure) of a compared operand: a name, an attribute, len(x), x.weekday(), x.hour, x.lower()."""
    while isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in TEXT_METHODS:
        node = node.func.value
    if isinstance(node, ast.Call) and _call_name(node) == "len" and node.args:
        name, _ = subject_name(node.args[0])
        return name, "length" if name else ""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("weekday",
                                                                                                    "isoweekday"):
        name, _ = subject_name(node.func.value)
        return name, node.func.attr
    if isinstance(node, ast.Attribute) and node.attr in PART_ATTRS:
        name, _ = subject_name(node.value)
        return name, node.attr
    if isinstance(node, ast.Name):
        return node.id, "value"
    if isinstance(node, ast.Attribute):
        return node.attr, "value"
    return "", ""


__all__ = ["table_numbers", "CONVERTERS", "COMPARE_SWAP", "DATE_ATTRS", "FunctionFlow", "PART_ATTRS", "TEXT_METHODS",
           "TIME_UNITS",
           "TimeFacts", "Boundary", "collect_constants", "fold", "literal_members", "number_text", "subject_name",
           "timedelta_seconds"]
