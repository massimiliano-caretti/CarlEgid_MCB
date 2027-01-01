"""
The facts of a Python module the input generator uses (agent.test_evidence; the flow helpers are in py_flow.py):
boundaries, choices, durations and compared date parts, relations, the parameters used as dates and the texts the
code parses. `analyse(tree, api, functions)` fills them in on the ModuleApi and its Params; it never raises.
"""

from __future__ import annotations

import ast
import re
from dataclasses import replace
from decimal import Decimal

from engine.coding.assist.test_evidence.api_types import named_choices
from engine.coding.assist.test_evidence.py_flow import (CONVERTERS, DATE_ATTRS, PART_ATTRS, TEXT_METHODS, TIME_UNITS,
                                                       FunctionFlow, _call_name, collect_constants, fold,
                                                       literal_members, number_text, subject_name, timedelta_seconds)
from engine.coding.assist.test_evidence.values import Boundary

TIME_NAME = re.compile(r"(^|_)(start|end|now|when|at|since|until|deadline|due|today|day|date|time|moment|"
                       r"arrival|departure|expires?|opened|closed|returned|borrowed|created|updated|from|to|"
                       r"checkin|checkout|begin|finish|until)$|_(at|on|date|time|day)$", re.IGNORECASE)
DATE_ONLY_NAME = re.compile(r"(^|_)(day|date|today|due|birthday|on)$|_(on|date|day)$", re.IGNORECASE)
CLOCK_ATTRS = {"hour", "minute", "second", "time", "timestamp"}
SPLITTERS = {"split", "rsplit", "partition", "rpartition"}


def _imports_datetime(tree: ast.Module) -> tuple[bool, bool]:
    """(the datetime class is used, the date class is used) by the module's imports."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "datetime":
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.Import) and any(alias.name == "datetime" for alias in node.names):
            names |= {"datetime", "date"}
    return "datetime" in names, "date" in names


def _strings(tree: ast.Module) -> dict[str, str]:
    """Module string constants and compiled patterns: NAME = "..." / NAME = re.compile(r"...")."""
    found = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            value = node.value
            if isinstance(value, ast.Call) and _call_name(value) == "compile" and value.args:
                value = value.args[0]
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                found[node.targets[0].id] = value.value
    return found


class ModuleFacts:
    def __init__(self, tree: ast.Module, api):
        self.tree, self.api = tree, api
        self.numbers, self.collections, self.durations, self.tables = collect_constants(tree)
        self.flows: dict[str, tuple] = {}
        self.formats: dict[str, list] = {}                         # function name -> its parameters' formats
        self.returns: dict[str, tuple] = {}
        self.strings = _strings(tree)
        self.uses_datetime, self.uses_date = _imports_datetime(tree)

    # ------------------------------------------------------------------ comparisons

    def boundary(self, name: str, value: Decimal, measure: str = "value") -> None:
        if not name:
            return
        item = Boundary(name, number_text(value), measure)
        if item not in self.api.boundaries:
            self.api.boundaries.append(item)

    def choice(self, name: str, values: list) -> None:
        values = [v for v in values if v not in ("", None)]         # x == "": an emptiness check, not a choice
        if not values:
            return
        mine = self.api.choices.setdefault(name, [])
        for value in values:
            if value not in mine and len(mine) < 12:
                mine.append(value)

    def compare(self, flow: FunctionFlow, side: ast.AST, op: ast.cmpop, other: ast.AST, left: bool = True) -> None:
        name, measure = subject_name(side)
        if not name or isinstance(op, (ast.In, ast.NotIn)) and not left:     # " " in password: not a choice
            return
        if isinstance(op, (ast.In, ast.NotIn, ast.Eq, ast.NotEq)):
            members = literal_members(other) or (self.collections.get(other.id, []) if isinstance(other, ast.Name)
                                                  else self.collections.get(other.attr, [])
                                                  if isinstance(other, ast.Attribute) else [])
            if isinstance(other, ast.Constant) and isinstance(other.value, (str, int, float)) \
                    and not isinstance(other.value, bool):
                members = [other.value]
            if members:
                if measure in PART_ATTRS:
                    for member in members:
                        if isinstance(member, int):
                            self.api.time.add_part(measure, member)
                    return
                strings = [m for m in members if isinstance(m, str)]
                numbers = [Decimal(str(m)) for m in members if not isinstance(m, str)]
                for target in self._names_and_roots(flow, side, name):
                    self.choice(target, strings)
                    for number in numbers:
                        self.boundary(target, number)
                return
        value = fold(other, self.numbers)
        if value is None:
            for number in self._table_values(flow, other):
                self.compare_number(flow, side, name, measure, number)
            return
        self.compare_number(flow, side, name, measure, value)

    def _table_values(self, flow: FunctionFlow, other: ast.AST) -> list[Decimal]:
        """`for limit, price in TABLE: if kg <= limit` -> every limit of the table."""
        if isinstance(other, ast.Name) and other.id in flow.loop_pos:
            iterable, position = flow.loop_pos[other.id]
            name = iterable.id if isinstance(iterable, ast.Name) else getattr(iterable, "attr", "")
            return self.tables.get(name, {}).get(position, [])[:8]
        return []

    def compare_number(self, flow: FunctionFlow, side: ast.AST, name: str, measure: str, value: Decimal) -> None:
        if measure in PART_ATTRS:
            self.api.time.add_part(measure, int(value))
            return
        if measure == "length":
            self.boundary(name, value, "length")
            return
        self.boundary(name, value)
        if name in flow.params:
            return
        seconds = flow.seconds_per_unit(side, self.numbers)
        if seconds is not None:
            self.api.time.add_duration(float(value) * seconds, max(seconds, 1.0), 0)
            return
        for root in flow.roots(side):
            line = flow.linear(side, root, self.numbers)
            if line is not None and line[0]:
                self.boundary(root, (value - line[1]) / line[0])

    def _names_and_roots(self, flow: FunctionFlow, side: ast.AST, name: str) -> list[str]:
        found = [name]
        node = side
        while isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in TEXT_METHODS:
            node = node.func.value
        if isinstance(node, ast.Name) and node.id in flow.defs:
            roots = flow.roots(node)
            if len(roots) == 1:
                found += list(roots)
        return found

    def durations_of(self, call: ast.Call) -> list[tuple[float, float]]:
        """timedelta(...) with folded numbers, or with a table lookup (days=LOAN_DAYS[kind]): every value."""
        single = timedelta_seconds(call, self.numbers)
        if single is not None:
            return [single]
        found = []
        for keyword in call.keywords:
            unit = TIME_UNITS.get(keyword.arg or "")
            target = keyword.value
            if isinstance(target, ast.Call) and isinstance(target.func, ast.Attribute) and target.func.attr == "get":
                target = target.func.value
            elif isinstance(target, ast.Subscript):
                target = target.value
            name = getattr(target, "id", getattr(target, "attr", ""))
            if unit and name in self.tables:
                found += [(float(v) * unit, unit) for v in self.tables[name].get(0, [])[:6]]
        return found

    def flow_of(self, node) -> FunctionFlow:
        key = id(node)
        if key not in self.flows:
            flow = FunctionFlow(node)
            flow.returns = self.returns
            self.flows[key] = flow
        return self.flows[key]

    def walk_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef, func) -> None:
        flow = self.flow_of(node)
        for item in ast.walk(node):
            if isinstance(item, ast.Call) and _call_name(item) == "timedelta":
                for duration in self.durations_of(item):
                    self.api.time.add_duration(*duration)
            if isinstance(item, (ast.BinOp, ast.Call)):
                self.unit_steps(flow, item)
            if isinstance(item, ast.Compare):
                operands = [item.left, *item.comparators]
                for left, op, right in zip(operands, item.ops, operands[1:]):
                    self.compare(flow, left, op, right)
                    self.compare(flow, right, op, left, left=False)
            elif isinstance(item, ast.Call) and _call_name(item) in ("min", "max") and len(item.args) >= 2 \
                    and not isinstance(item.func, ast.Attribute):
                constant = [a for a in item.args if fold(a, self.numbers) is not None]
                for arg in item.args:
                    if constant and arg not in constant:
                        self.compare(flow, arg, ast.Lt(), constant[0])
            elif isinstance(item, ast.Subscript) and getattr(item.value, "id", getattr(item.value, "attr", "")) \
                    in self.collections:
                name, _ = subject_name(item.slice)
                table = getattr(item.value, "id", getattr(item.value, "attr", ""))
                if name:
                    for target in self._names_and_roots(flow, item.slice, name):
                        self.choice(target, [m for m in self.collections[table] if isinstance(m, str)])
            elif isinstance(item, ast.Call) and isinstance(item.func, ast.Attribute) and item.func.attr == "get" \
                    and getattr(item.func.value, "id", getattr(item.func.value, "attr", "")) in self.collections \
                    and item.args:
                name, _ = subject_name(item.args[0])
                table = getattr(item.func.value, "id", getattr(item.func.value, "attr", ""))
                for target in self._names_and_roots(flow, item.args[0], name) if name else []:
                    self.choice(target, [m for m in self.collections[table] if isinstance(m, str)])
            elif isinstance(item, ast.If):
                self.relation(item)
        if func is not None:
            self.params_of(node, flow, func)

    def unit_steps(self, flow: FunctionFlow, item: ast.AST) -> None:
        """A time-derived value divided by a constant (minutes // 60, divmod(minutes, 1440)): that many units and
        twice as many are places where the result steps."""
        if isinstance(item, ast.BinOp) and isinstance(item.op, (ast.Div, ast.FloorDiv, ast.Mod)):
            left, right = item.left, item.right
        elif isinstance(item, ast.Call) and _call_name(item) == "divmod" and len(item.args) == 2:
            left, right = item.args
        else:
            return
        divisor = fold(right, self.numbers)
        if divisor is None or divisor <= 1 or fold(left, self.numbers) is not None:
            return
        if isinstance(left, ast.UnaryOp):
            left = left.operand
        seconds = flow.seconds_per_unit(left, self.numbers)
        if seconds is None:
            return
        for multiple in (1, 2):
            self.api.time.add_duration(float(divisor) * seconds * multiple, max(seconds, 1.0), 2)

    def relation(self, node: ast.If) -> None:
        """`if a < b: raise ...` between two values that are not constants."""
        raises = any(isinstance(s, ast.Raise) for s in node.body[:2])
        tests = node.test.values if isinstance(node.test, ast.BoolOp) else [node.test]
        for test in tests:
            if not isinstance(test, ast.Compare) or len(test.ops) != 1:
                continue
            left, right = subject_name(test.left), subject_name(test.comparators[0])
            if left[1] == right[1] == "value" and left[0] and right[0] and left[0] != right[0] and \
                    fold(test.left, self.numbers) is None and fold(test.comparators[0], self.numbers) is None:
                item = (left[0], type(test.ops[0]).__name__, right[0], raises)
                if item not in self.api.relations:
                    self.api.relations.append(item)

    # ------------------------------------------------------------------ parameters

    def params_of(self, node: ast.AST, flow: FunctionFlow, func) -> None:
        for param in func.params:
            attrs = []
            temporal_hint = False
            for item in ast.walk(node):
                if isinstance(item, ast.Attribute) and isinstance(item.value, ast.Name) and item.value.id == param.name:
                    if item.attr not in attrs:
                        attrs.append(item.attr)
                elif isinstance(item, ast.BinOp) and isinstance(item.op, (ast.Add, ast.Sub)):
                    sides = (item.left, item.right)
                    if any(isinstance(s, ast.Name) and s.id == param.name for s in sides) and \
                            any(timedelta_seconds(s, self.numbers) is not None or isinstance(s, ast.Name) and
                                s.id in self.durations for s in sides):
                        temporal_hint = True
            param.attrs = attrs[:12]
            param.temporal = self.temporal_kind(param, set(attrs), temporal_hint)
            if not param.temporal and (not param.annotation or "str" in param.annotation):
                param.format = TextFormat(self, flow, node).spec(param.name)
        self.formats[node.name] = [p.format for p in func.params]

    def temporal_kind(self, param, attrs: set[str], hint: bool) -> str:
        if not (self.uses_datetime or self.uses_date):
            return ""
        used = bool(attrs & DATE_ATTRS) or hint
        if not used and not (TIME_NAME.search(param.name) and not param.annotation):
            return ""
        if attrs & CLOCK_ATTRS or not self.uses_date:
            return "datetime"
        if not self.uses_datetime or DATE_ONLY_NAME.search(param.name):
            return "date"
        return "datetime"


class TextFormat:
    """The format of a text parameter, read from how the function takes it apart."""

    def __init__(self, facts: ModuleFacts, flow: FunctionFlow, node: ast.AST):
        self.facts, self.flow, self.node = facts, flow, node
        self.calls = [n for n in ast.walk(node) if isinstance(n, ast.Call)]

    def _aliases(self, name: str) -> set[str]:
        found = {name}
        for _ in range(3):
            for local, value in self.flow.defs.items():
                inner = value
                while isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute) \
                        and inner.func.attr in TEXT_METHODS:
                    inner = inner.func.value
                if isinstance(inner, ast.Name) and inner.id in found and inner is not value \
                        and local not in self.flow.pairs:
                    found.add(local)
        return found

    def _on(self, node: ast.AST, names: set[str]) -> bool:
        while isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in TEXT_METHODS:
            node = node.func.value
        return isinstance(node, ast.Name) and node.id in names

    def spec(self, name: str, depth: int = 0) -> dict | None:
        if depth > 2:
            return None
        names = self._aliases(name)
        for item, iterable in self.flow.loop_items.items():
            source = iterable
            if isinstance(source, ast.Name) and source.id in self.flow.defs:
                source = self.flow.defs[source.id]
            if self._is_lines(source, names):
                inner = self.spec(item, depth + 1)
                if inner and inner.get("t") in ("split", "re"):
                    return {"t": "lines", "item": inner, "skip": self._prefixes(item)}
        for call in self.calls:
            func = call.func
            if isinstance(func, ast.Attribute) and func.attr in SPLITTERS and self._on(func.value, names):
                return self._split(call)
            callee = self.facts.formats.get(getattr(func, "id", getattr(func, "attr", "")))
            for position, arg in enumerate(call.args):
                if callee and position < len(callee) and callee[position] and self._on(arg, names):
                    return callee[position]
            pattern = self._pattern(call, names)
            if pattern is not None:
                return {"t": "re", "re": pattern, "groups": self._groups(call, pattern)}
            if _call_name(call) in CONVERTERS and call.args and self._on(call.args[0], names) \
                    and not isinstance(func, ast.Attribute):
                return {"t": "num", "kind": CONVERTERS[_call_name(call)], "name": name}
            if _call_name(call) in ("fromisoformat", "strptime") and call.args and self._on(call.args[0], names):
                return self._date_spec(call)
        return None

    def _date_spec(self, call: ast.Call) -> dict:
        """strptime(text, "%d/%m/%Y"), strptime(text, fmt) for fmt in FORMATS, fromisoformat(text)."""
        second = call.args[1] if len(call.args) > 1 else None
        if isinstance(second, ast.Constant) and isinstance(second.value, str):
            return {"t": "date", "fmt": second.value}
        if isinstance(second, ast.Name) and second.id in self.flow.loop_items:
            source = self.flow.loop_items[second.id]
            formats = [m for m in self.facts.collections.get(getattr(source, "id", ""), []) if isinstance(m, str)]
            if formats:
                return {"t": "date", "fmt": formats[0], "fmts": formats[:4]}
        return {"t": "date", "fmt": "iso"}

    def _is_lines(self, node: ast.AST, names: set[str]) -> bool:
        if isinstance(node, ast.Call) and _call_name(node) == "enumerate" and node.args:
            node = node.args[0]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "splitlines" and self._on(node.func.value, names):
                return True
            if node.func.attr == "split" and node.args and isinstance(node.args[0], ast.Constant) \
                    and node.args[0].value == "\n" and self._on(node.func.value, names):
                return True
        return False

    def _prefixes(self, item: str) -> list[str]:
        names = self._aliases(item)
        found = []
        for call in self.calls:
            if isinstance(call.func, ast.Attribute) and call.func.attr == "startswith" and self._on(call.func.value, names) \
                    and call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str):
                found.append(call.args[0].value)
        return found[:2]

    def _split(self, call: ast.Call) -> dict:
        func = call.func
        sep = call.args[0].value if call.args and isinstance(call.args[0], ast.Constant) else None
        sep = sep if isinstance(sep, str) and sep else " "
        holder = [local for local, value in self.flow.defs.items() if value is call]
        names: list[str] = []
        if func.attr in ("partition", "rpartition"):
            tuple_names = [local for local, (value, _) in sorted(self.flow.pairs.items(), key=lambda kv: kv[1][1])
                           if value is call]
            names = [tuple_names[0], tuple_names[-1]] if len(tuple_names) == 3 else ["", ""]
        else:
            tuple_names = [local for local, (value, _) in sorted(self.flow.pairs.items(), key=lambda kv: kv[1][1])
                           if value is call]
            if tuple_names:
                names = tuple_names
            elif holder:
                indices = {}
                for node in ast.walk(self.node):
                    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id in holder \
                            and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, int):
                        indices.setdefault(node.slice.value, "")
                for local, value in self.flow.defs.items():
                    inner = value
                    while isinstance(inner, ast.Call) and (inner.args or isinstance(inner.func, ast.Attribute)):
                        inner = inner.args[0] if inner.args and not isinstance(inner.func, ast.Attribute) \
                            else inner.func.value
                    if isinstance(inner, ast.Subscript) and isinstance(inner.value, ast.Name) \
                            and inner.value.id in holder and isinstance(inner.slice, ast.Constant) \
                            and isinstance(inner.slice.value, int) and inner.slice.value >= 0:
                        indices[inner.slice.value] = indices.get(inner.slice.value) or local
                count = max([i for i in indices if i >= 0], default=1) + 1
                names = [indices.get(i, "") for i in range(min(count, 8))]
                expected = self._length_check(holder)
                if expected and expected > len(names):
                    names += [""] * (expected - len(names))
        fields = [self._field(n, holder, index) for index, n in enumerate(names)]
        return {"t": "split", "sep": sep, "fields": fields, "names": names}

    def _length_check(self, holder: list[str]) -> int:
        for node in ast.walk(self.node):
            if isinstance(node, ast.Compare) and isinstance(node.left, ast.Call) and _call_name(node.left) == "len" \
                    and node.left.args and isinstance(node.left.args[0], ast.Name) and node.left.args[0].id in holder:
                value = fold(node.comparators[0], self.facts.numbers)
                if value is not None and 0 < value <= 8:
                    return int(value)
        return 0

    def _field(self, name: str, holder: list[str], index: int) -> dict | None:
        names = self._aliases(name) if name else set()
        for call in self.calls:
            if not call.args and not isinstance(call.func, ast.Attribute):
                continue
            target = call.args[0] if call.args else None
            direct = target is not None and (self._on(target, names) or isinstance(target, ast.Subscript) and
                                              isinstance(target.value, ast.Name) and target.value.id in holder and
                                              isinstance(target.slice, ast.Constant) and target.slice.value == index)
            if direct and _call_name(call) in CONVERTERS and not isinstance(call.func, ast.Attribute):
                return {"t": "num", "kind": CONVERTERS[_call_name(call)]}
            if direct and _call_name(call) in ("fromisoformat", "strptime"):
                return self._date_spec(call)
            if names and isinstance(call.func, ast.Attribute) and call.func.attr in ("split", "partition") \
                    and self._on(call.func.value, names):
                return self._split(call)
            pattern = self._pattern(call, names) if names else None
            if pattern is not None:
                return {"t": "re", "re": pattern, "groups": self._groups(call, pattern)}
        return None

    def _pattern(self, call: ast.Call, names: set[str]) -> str | None:
        func = call.func
        if not isinstance(func, ast.Attribute) or func.attr not in ("match", "fullmatch", "search"):
            return None
        if isinstance(func.value, ast.Name) and func.value.id == "re" and len(call.args) >= 2 \
                and self._on(call.args[1], names):
            pattern = call.args[0]
            if isinstance(pattern, ast.Constant) and isinstance(pattern.value, str):
                return pattern.value
            if isinstance(pattern, ast.Name):
                return self.facts.strings.get(pattern.id)
        if isinstance(func.value, ast.Name) and func.value.id in self.facts.strings and call.args \
                and self._on(call.args[0], names):
            return self.facts.strings[func.value.id]
        return None

    def _groups(self, call: ast.Call, pattern: str) -> dict:
        """group number -> the name the code gives what the group holds (int(m.group(2)) -> home_goals)."""
        holder = [local for local, value in self.flow.defs.items() if value is call]
        try:
            index = re.compile(pattern).groupindex
        except re.error:
            index = {}
        found: dict = {}
        for local, (value, position) in self.flow.pairs.items():
            if isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == "groups" \
                    and isinstance(value.func.value, ast.Name) and value.func.value.id in holder:
                found[position + 1] = local
        for local, value in self.flow.defs.items():
            inner = value
            while isinstance(inner, ast.Call) and inner.args and not isinstance(inner.func, ast.Attribute):
                inner = inner.args[0]
            group = None
            if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute) and inner.func.attr == "group" \
                    and isinstance(inner.func.value, ast.Name) and inner.func.value.id in holder and inner.args \
                    and isinstance(inner.args[0], ast.Constant):
                group = inner.args[0].value
            elif isinstance(inner, ast.Subscript) and isinstance(inner.value, ast.Name) and inner.value.id in holder \
                    and isinstance(inner.slice, ast.Constant):
                group = inner.slice.value
            if isinstance(group, str):
                group = index.get(group)
            if isinstance(group, int) and group > 0:
                found.setdefault(group, local)
        return found


def _holder(node: ast.AST) -> str:
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


def _lookups(tree: ast.AST) -> list[tuple[str, str]]:
    """(parameter, holder) of `p in self.columns`, `self.columns.index(p)` / `.get(p)` / `.count(p)`,
    `self.rates[p]`."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and len(node.ops) == 1 \
                and isinstance(node.ops[0], (ast.In, ast.NotIn)):
            found.append((node.left.id, _holder(node.comparators[0])))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args \
                and node.func.attr in ("index", "get", "count", "remove") and isinstance(node.args[0], ast.Name):
            found.append((node.args[0].id, _holder(node.func.value)))
        elif isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Name):
            found.append((node.slice.id, _holder(node.value)))
    return [(param, holder) for param, holder in found if holder]


def _passed_on(tree: ast.Module, api) -> None:
    """A parameter handed to a module function (`_validate("radius", radius)`) inherits the boundaries and choices
    of the parameter it lands on."""
    defs = {n.name: [a.arg for a in n.args.args] for n in tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for func in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        own = {a.arg for a in func.args.args + func.args.kwonlyargs}
        for node in ast.walk(func):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in defs):
                continue
            for arg, target in zip(node.args, defs[node.func.id]):
                if not isinstance(arg, ast.Name) or arg.id not in own or arg.id == target:
                    continue
                known = {(b.value, b.measure) for b in api.boundaries if b.subject == arg.id}
                for bound in [b for b in api.boundaries if b.subject == target]:
                    if (bound.value, bound.measure) not in known:
                        api.boundaries.append(replace(bound, subject=arg.id))
                if target in api.choices and arg.id not in api.choices:
                    api.choices[arg.id] = list(api.choices[target])


def analyse(tree: ast.Module, api, functions: dict) -> None:
    """Fill api.boundaries / choices / time / relations and every Param's attrs / temporal / format.
    functions: id(ast node) -> Func of the API (methods included)."""
    try:
        facts = ModuleFacts(tree, api)
        api.time.aware = "timezone.utc" in ast.unparse(tree) or "tzinfo" in ast.unparse(tree)
        for seconds, step in facts.durations.values():
            api.time.add_duration(seconds, step)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                duration = timedelta_seconds(node, facts.numbers)
                if duration is not None:
                    api.time.add_duration(*duration)
        nodes = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for node in nodes:
            flow = facts.flow_of(node)
            values = [r.value for r in ast.walk(node) if isinstance(r, ast.Return) and r.value is not None]
            facts.returns[node.name] = (flow, values)
        for node in nodes:
            facts.walk_function(node, functions.get(id(node)))
        for node in nodes:                                          # a text handed to a parser defined later
            if functions.get(id(node)) is not None:
                facts.params_of(node, facts.flow_of(node), functions[id(node)])
        named_choices(api, facts.collections, _lookups(tree))
        _passed_on(tree, api)
        api.constants = dict(facts.numbers)
    except Exception:                                              # a help: a module it cannot read stays plain
        return


__all__ = ["ModuleFacts", "TextFormat", "analyse"]
