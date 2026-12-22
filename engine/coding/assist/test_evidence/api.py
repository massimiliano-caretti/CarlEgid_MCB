"""
The public API of a module, read from its source without importing it (agent.test_evidence).

Python (ast): the module's public functions and classes (their public methods, __init__), each parameter's name,
annotation and default, the keys read from mapping parameters (`p["k"]`, `p.get("k")`), and the module's numeric
boundaries: every comparison of a parameter, `len(parameter)` or a Decimal's `exponent` with a number or with a
constant of the module / class (`amount > self.LARGE_WITHDRAWAL`, `len(password) < MIN_LENGTH`).
JavaScript (ES modules and CommonJS, text level): exported functions (`export function f(a, b = 1)`, `export const f =
(a) =>`), exported classes and their methods, destructured option parameters (`{ minLength = 8 } = {}`), the keys
read from object parameters (`form.email`) and the same boundaries (`age < 18`, `password.length < minLength`).
Strings, comments and regular expressions are blanked before the JavaScript is scanned, so `[a-z]{2,}` never counts
as a brace. Nothing here runs the code.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.assist.test_evidence.values import JS, PY, Boundary, dec, obj

PY_SUFFIXES = (".py",)
JS_SUFFIXES = (".js", ".mjs", ".cjs")
MAX_SOURCE_CHARS = 200_000


@dataclass
class Param:
    name: str
    annotation: str = ""
    default: object = None
    has_default: bool = False
    keyword_only: bool = False
    keys: list[str] = field(default_factory=list)     # keys read from it (mappings / objects)
    options: dict = field(default_factory=dict)       # JavaScript destructured options: name -> default


@dataclass
class Func:
    name: str
    params: list[Param]
    signature: str
    line: int = 0
    is_async: bool = False


@dataclass
class Klass:
    name: str
    init: Func | None
    methods: list[Func]
    line: int = 0


@dataclass
class ModuleApi:
    path: str                                         # relative to the project root
    language: str
    functions: list[Func] = field(default_factory=list)
    classes: list[Klass] = field(default_factory=list)
    boundaries: list[Boundary] = field(default_factory=list)
    decimal: bool = False
    scale: str = "1"
    module: str = ""                                  # Python: the dotted import path
    commonjs: bool = False

    @property
    def names(self) -> list[str]:
        return [f.name for f in self.functions] + [k.name for k in self.classes]


def language_of(path: str) -> str:
    return PY if path.endswith(PY_SUFFIXES) else JS if path.endswith(JS_SUFFIXES) else ""


def read_module(root: Path, rel: str) -> ModuleApi | None:
    """The API of one source file (None: not Python / JavaScript, unreadable or unparsable)."""
    language = language_of(rel)
    if not language:
        return None
    try:
        text = (Path(root) / rel).read_text(encoding="utf-8", errors="replace")[:MAX_SOURCE_CHARS]
    except OSError:
        return None
    return python_api(rel, text) if language == PY else javascript_api(rel, text)


# --------------------------------------------------------------------------- #
# Python
# --------------------------------------------------------------------------- #

def _literal(node: ast.AST | None):
    """A number / string / bool / None constant, Decimal("x") as a tagged decimal; None when not a literal."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, str, bool)) or \
            isinstance(node, ast.Constant) and node.value is None:
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant) \
            and isinstance(node.operand.value, (int, float)):
        return -node.operand.value
    if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "Decimal" \
            and node.args and isinstance(node.args[0], (ast.Constant, ast.UnaryOp)):
        inner = _literal(node.args[0])
        return dec(str(inner)) if isinstance(inner, (int, float, str)) else None
    return None


def _number_text(value) -> str:
    if isinstance(value, dict) and value.get("$") == "dec":
        return str(value["v"])
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return repr(value)
    return ""


def _constants(body: list[ast.stmt]) -> dict[str, str]:
    found = {}
    for node in body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        value = _number_text(_literal(getattr(node, "value", None)))
        for target in targets:
            if isinstance(target, ast.Name) and value:
                found[target.id] = value
    return found


def _py_param(argument: ast.arg, default: ast.AST | None) -> Param:
    annotation = ast.unparse(argument.annotation) if argument.annotation is not None else ""
    value = _literal(default) if default is not None else None
    return Param(argument.arg, annotation, value, default is not None)


def _py_func(node: ast.FunctionDef | ast.AsyncFunctionDef, method: bool) -> Func:
    args = node.args
    positional = list(args.posonlyargs) + list(args.args)
    defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    params = [_py_param(a, d) for a, d in zip(positional, defaults)]
    keyword = [_py_param(a, d) for a, d in zip(args.kwonlyargs, args.kw_defaults)]
    for param in keyword:
        param.keyword_only = True
    params += keyword
    if method and params and params[0].name in ("self", "cls"):
        params = params[1:]
    returns = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
    text = ", ".join(p.name + (f": {p.annotation}" if p.annotation else "") + (" = ..." if p.has_default else "")
                     for p in params)
    return Func(node.name, params, f"{node.name}({text}){returns}", node.lineno,
                isinstance(node, ast.AsyncFunctionDef))


def _subject(node: ast.AST, params: set[str]) -> tuple[str, str]:
    """(parameter, measure) a comparison operand reads, ("", "") when it reads none."""
    if isinstance(node, ast.Name) and node.id in params:
        return node.id, "value"
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "len" and node.args \
            and isinstance(node.args[0], ast.Name) and node.args[0].id in params:
        return node.args[0].id, "length"
    if isinstance(node, ast.Attribute) and node.attr == "exponent":
        inner = node.value
        while isinstance(inner, (ast.Call, ast.Attribute)):
            inner = inner.func if isinstance(inner, ast.Call) else inner.value
        if isinstance(inner, ast.Name) and inner.id in params:
            return inner.id, "decimals"
    return "", ""


def _bound_value(node: ast.AST, constants: dict[str, str]) -> str:
    literal = _number_text(_literal(node))
    if literal:
        return literal
    if isinstance(node, ast.Name):
        return constants.get(node.id, "")
    if isinstance(node, ast.Attribute):
        return constants.get(node.attr, "")
    return ""


def _py_boundaries(tree: ast.AST, constants: dict[str, str]) -> list[Boundary]:
    found: list[Boundary] = []
    for function in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        params = {a.arg for a in function.args.args + function.args.kwonlyargs + function.args.posonlyargs}
        for node in ast.walk(function):
            if not isinstance(node, ast.Compare):
                continue
            operands = [node.left, *node.comparators]
            for left, right in zip(operands, operands[1:]):
                for side, other in ((left, right), (right, left)):
                    subject, measure = _subject(side, params)
                    value = _bound_value(other, constants) if subject else ""
                    if subject and value:
                        if measure == "decimals":
                            value = str(-int(float(value))) if value.lstrip("-").replace(".", "").isdigit() else ""
                        boundary = Boundary(subject, value, measure)
                        if value and boundary not in found:
                            found.append(boundary)
    return found


def _mapping_keys(function: ast.AST, name: str) -> list[str]:
    keys = []
    for node in ast.walk(function):
        key = None
        if isinstance(node, ast.Subscript) and getattr(node.value, "id", "") == name \
                and isinstance(node.slice, ast.Constant):
            key = node.slice.value
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" \
                and getattr(node.func.value, "id", "") == name and node.args and isinstance(node.args[0], ast.Constant):
            key = node.args[0].value
        if isinstance(key, str) and key not in keys:
            keys.append(key)
    return keys[:6]


def _module_path(rel: str) -> str:
    parts = list(Path(rel).with_suffix("").parts)
    if parts and parts[0] == "src" and len(parts) > 1:
        parts = parts[1:]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def python_api(rel: str, text: str) -> ModuleApi | None:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    constants = _constants(tree.body)
    api = ModuleApi(rel, PY, module=_module_path(rel))
    api.decimal = bool(re.search(r"\bDecimal\b", text))
    api.scale = "0.01" if api.decimal else "1"
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            func = _py_func(node, method=False)
            for param in func.params:
                param.keys = _mapping_keys(node, param.name)
            api.functions.append(func)
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            constants.update(_constants(node.body))
            init, methods = None, []
            for item in node.body:
                if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                decorators = {getattr(d, "id", getattr(d, "attr", "")) for d in item.decorator_list}
                if decorators & {"property", "setter", "classmethod"}:
                    continue
                if item.name == "__init__":
                    init = _py_func(item, method=True)
                elif not item.name.startswith("_"):
                    methods.append(_py_func(item, method="staticmethod" not in decorators))
            api.classes.append(Klass(node.name, init, methods, node.lineno))
    api.boundaries = _py_boundaries(tree, constants)
    return api


# --------------------------------------------------------------------------- #
# JavaScript
# --------------------------------------------------------------------------- #

_REGEX_BEFORE = set("(,=:[!&|?{};+-*%<>~^") | {""}


def blank_js(text: str) -> str:
    """The source with the inside of strings, template literals, comments and regex literals replaced by spaces."""
    out = list(text)
    i, n, last = 0, len(text), ""
    while i < n:
        c = text[i]
        if c in "\"'`":
            j, kept = i + 1, set()
            while j < n and text[j] != c:
                if c == "`" and text.startswith("${", j):      # a template's ${...} is code: kept
                    depth, k = 1, j + 2
                    while k < n and depth:
                        depth += {"{": 1, "}": -1}.get(text[k], 0)
                        k += 1
                    kept.update(range(j, k))
                    j = k
                    continue
                j += 2 if text[j] == "\\" else 1
            for k in range(i + 1, min(j, n)):
                if k not in kept:
                    out[k] = " " if text[k] != "\n" else "\n"
            i, last = j + 1, c
            continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out[i:j] = " " * (j - i)
            i = j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out[i:j] = [ch if ch == "\n" else " " for ch in text[i:j]]
            i = j
            continue
        if c == "/" and (last in _REGEX_BEFORE or re.search(r"\b(return|typeof|in|of)\s*$", text[max(0, i - 8):i])):
            j, klass = i + 1, False
            while j < n and text[j] != "\n" and (text[j] != "/" or klass):
                klass = (klass or text[j] == "[") and text[j] != "]"
                j += 2 if text[j] == "\\" else 1
            if j < n and text[j] == "/":
                for k in range(i + 1, j):
                    out[k] = " "
                i, last = j + 1, "/"
                continue
        if not c.isspace():
            last = c
        i += 1
    return "".join(out)


def _matching(blank: str, start: int, opening: str = "{", closing: str = "}") -> int:
    """Index of the bracket closing the one at `start` (-1 when unbalanced)."""
    depth = 0
    for index in range(start, len(blank)):
        if blank[index] == opening:
            depth += 1
        elif blank[index] == closing:
            depth -= 1
            if depth == 0:
                return index
    return -1


def _split_top(text: str) -> list[str]:
    parts, depth, current = [], 0, ""
    for ch in text:
        depth += ch in "([{"
        depth -= ch in ")]}"
        if ch == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += ch
    if current.strip():
        parts.append(current)
    return [p.strip() for p in parts if p.strip()]


def _js_literal(text: str):
    text = text.strip()
    if re.fullmatch(r"-?\d+(\.\d+)?", text):
        return float(text) if "." in text else int(text)
    if text in ("true", "false"):
        return text == "true"
    if text == "null":
        return None
    if re.fullmatch(r"\"[^\"]*\"|'[^']*'", text):
        return text[1:-1]
    if text == "[]":
        return []
    if text == "{}":
        return obj({})
    return None


def _js_params(raw: str, blank: str) -> list[Param]:
    """Parameters from the original text (defaults) split on the blanked text (structure)."""
    params = []
    offset = 0
    for piece in _split_top(blank):
        position = blank.find(piece, offset)
        offset = position + len(piece)
        original = raw[position:position + len(piece)] if position >= 0 else piece
        if original.startswith("..."):
            continue
        if original.startswith("{"):
            close = _matching(piece, 0)
            inner = piece[1:close] if close > 0 else piece[1:]
            options = {}
            for item in _split_top(inner):
                name = item.partition("=")[0].partition(":")[0].strip()
                if name:
                    options[name] = _js_literal(_original_default(original, name))
            params.append(Param("options", options=options, has_default=close > 0 and "=" in piece[close + 1:]))
            continue
        name, sep, default = original.partition("=")
        params.append(Param(name.strip(), default=_js_literal(default) if sep else None, has_default=bool(sep)))
    return params


def _original_default(original: str, name: str) -> str:
    match = re.search(rf"\b{re.escape(name)}\s*=\s*([^,}}]+)", original)
    return match.group(1) if match else ""


_JS_FUNCTION = re.compile(r"(?:^|\n)\s*(export\s+(?:default\s+)?)?(async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*\(")
_JS_ARROW = re.compile(r"(?:^|\n)\s*(export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(async\s+)?"
                       r"(?:function\s*\*?\s*[\w$]*\s*)?\(")
_JS_CLASS = re.compile(r"(?:^|\n)\s*(export\s+(?:default\s+)?)?class\s+([A-Za-z_$][\w$]*)[^{]*\{")
_JS_METHOD = re.compile(r"(?:^|\n)\s*(static\s+)?(async\s+)?(#?[A-Za-z_$][\w$]*)\s*\(")
_JS_KEYWORDS = {"if", "for", "while", "switch", "catch", "return", "function", "with", "else"}
_JS_COMPARE = re.compile(r"([A-Za-z_$][\w$]*(?:\.length)?)\s*(<=|>=|<|>|===|!==)\s*(-?\d+(?:\.\d+)?|[A-Za-z_$][\w$]*)")
_JS_COMPARE_REVERSED = re.compile(r"(-?\d+(?:\.\d+)?)\s*(<=|>=|<|>)\s*([A-Za-z_$][\w$]*(?:\.length)?)")


def _js_exports(blank: str) -> set[str]:
    names = set()
    for match in re.finditer(r"export\s*\{([^}]*)\}", blank):
        for item in match.group(1).split(","):
            names.add(item.split(" as ")[-1].strip())
    for match in re.finditer(r"module\.exports\s*=\s*\{([^}]*)\}", blank):
        for item in match.group(1).split(","):
            names.add(item.split(":")[0].strip())
    names |= set(re.findall(r"(?:module\.)?exports\.([A-Za-z_$][\w$]*)\s*=", blank))
    return {n for n in names if n}


def _js_func(name: str, raw: str, blank: str, paren: int, is_async: bool) -> Func | None:
    close = _matching(blank, paren, "(", ")")
    if close < 0:
        return None
    params = _js_params(raw[paren + 1:close], blank[paren + 1:close])
    shown = " ".join(raw[paren + 1:close].split())
    return Func(name, params, f"{name}({shown})", raw.count("\n", 0, paren) + 1, is_async)


def javascript_api(rel: str, text: str) -> ModuleApi | None:
    blank = blank_js(text)
    api = ModuleApi(rel, JS)
    exported = _js_exports(blank)
    api.commonjs = "module.exports" in blank or bool(re.search(r"\bexports\.\w+\s*=", blank))
    taken: list[tuple[int, int]] = []
    for match in _JS_CLASS.finditer(blank):
        name = match.group(2)
        start = match.end() - 1
        end = _matching(blank, start)
        if end < 0:
            continue
        taken.append((start, end))
        if not (match.group(1) or name in exported):
            continue
        body_blank, init, methods = blank[start + 1:end], None, []
        depth_zero = _top_level_spans(body_blank)
        for method in _JS_METHOD.finditer(body_blank):
            if not depth_zero(method.start(3)) or method.group(3) in _JS_KEYWORDS:
                continue
            func = _js_func(method.group(3), text[start + 1:end], body_blank, method.end() - 1, bool(method.group(2)))
            if func is None:
                continue
            if func.name == "constructor":
                init = func
            elif not func.name.startswith(("#", "_")) and not method.group(1):
                methods.append(func)
        api.classes.append(Klass(name, init, methods, blank.count("\n", 0, start) + 1))
    inside = lambda index: any(a <= index <= b for a, b in taken)          # noqa: E731
    for pattern, export_group, name_group, async_group in ((_JS_FUNCTION, 1, 3, 2), (_JS_ARROW, 1, 2, 3)):
        for match in pattern.finditer(blank):
            name = match.group(name_group)
            if inside(match.start(name_group)) or not (match.group(export_group) or name in exported):
                continue
            func = _js_func(name, text, blank, match.end() - 1, bool(match.group(async_group)))
            if func is not None and not name.startswith("_"):
                api.functions.append(func)
    _js_keys_and_boundaries(api, blank, text)
    return api


def _top_level_spans(body: str):
    """depth(index) == 0 inside a class body (methods are at depth 0, their bodies deeper)."""
    depths, depth = [], 0
    for ch in body:
        depths.append(depth)
        depth += ch == "{"
        depth -= ch == "}"
    return lambda index: 0 <= index < len(depths) and depths[index] == 0


def _js_keys_and_boundaries(api: ModuleApi, blank: str, text: str) -> None:
    defaults = {}
    for func in api.functions + [m for k in api.classes for m in k.methods + ([k.init] if k.init else [])]:
        for param in func.params:
            defaults.update({k: v for k, v in param.options.items() if isinstance(v, (int, float))})
            if isinstance(param.default, (int, float)) and not isinstance(param.default, bool):
                defaults[param.name] = param.default
            if not param.options:
                keys = []
                for key in re.findall(rf"\b{re.escape(param.name)}\.([A-Za-z_$][\w$]*)\b(?!\s*\()", blank):
                    if key not in keys and key != "length":
                        keys.append(key)
                param.keys = keys[:6]
    for name, value in re.findall(r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(-?\d+(?:\.\d+)?)\s*;", blank):
        defaults[name] = float(value) if "." in value else int(value)
    params = {p.name for f in api.functions + [m for k in api.classes for m in k.methods] for p in f.params}
    params |= {name for f in api.functions for p in f.params for name in p.options}
    found: list[Boundary] = []

    def add(subject: str, value: str) -> None:
        name, _, length = subject.partition(".")
        number = value if re.fullmatch(r"-?\d+(\.\d+)?", value) else str(defaults.get(value, ""))
        if name in params and number:
            boundary = Boundary(name, number, "length" if length == "length" else "value")
            if boundary not in found:
                found.append(boundary)

    for subject, _, value in _JS_COMPARE.findall(blank):
        add(subject, value)
    for value, _, subject in _JS_COMPARE_REVERSED.findall(blank):
        add(subject, value)
    api.boundaries = found


__all__ = ["Func", "JS_SUFFIXES", "Klass", "ModuleApi", "PY_SUFFIXES", "Param", "blank_js", "javascript_api",
           "language_of", "python_api", "read_module"]
