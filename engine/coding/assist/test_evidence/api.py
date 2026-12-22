"""
The public API of a module, read from its source without importing it (agent.test_evidence).

Python (ast): the module's public functions and classes (their public methods, __init__, or the fields of a
dataclass / NamedTuple; classmethods that build one; properties), each parameter's name, annotation and default, the
keys read from mapping parameters (`p["k"]`, `p.get("k")`), the names imported from other modules, and the module's
facts (py_facts.py): boundaries, choices, durations, relations, the parameters used as dates and the texts parsed.
JavaScript: js_api.py. Nothing here runs the code.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from engine.coding.assist.test_evidence.api_types import Func, Klass, ModuleApi, Param
from engine.coding.assist.test_evidence.js_api import blank_js, javascript_api
from engine.coding.assist.test_evidence.values import PY, JS, Boundary, dec

PY_SUFFIXES = (".py",)
JS_SUFFIXES = (".js", ".mjs", ".cjs")
MAX_SOURCE_CHARS = 200_000
RECORD_BASES = ("NamedTuple", "TypedDict")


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
    api = python_api(rel, text) if language == PY else javascript_api(rel, text)
    if api is not None and language == PY:
        _package_base(Path(root), rel, api)
    return api


def _package_base(root: Path, rel: str, api: ModuleApi) -> None:
    """packages/geo_core/geo_core/distance.py (geo_core/ has __init__.py): imported as geo_core.distance from
    packages/geo_core, as its own project would."""
    folder, parts = (root / rel).parent, [Path(rel).stem]
    while folder != root and (folder / "__init__.py").is_file():
        parts.insert(0, folder.name)
        folder = folder.parent
    base = folder.relative_to(root).as_posix() if folder != root else ""
    if len(parts) > 1 and base not in ("", "src"):
        api.module, api.base = ".".join(parts), base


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
        targets = node.targets if isinstance(node, ast.Assign) else \
            [node.target] if isinstance(node, ast.AnnAssign) else []
        value = _number_text(_literal(getattr(node, "value", None)))
        for target in targets:
            if isinstance(target, ast.Name) and value:
                found[target.id] = value
    return found


def _py_param(argument: ast.arg, default: ast.AST | None) -> Param:
    annotation = ast.unparse(argument.annotation) if argument.annotation is not None else ""
    value = _literal(default) if default is not None else None
    none = isinstance(default, ast.Constant) and default.value is None
    return Param(argument.arg, annotation, value, default is not None, none)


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
                isinstance(node, ast.AsyncFunctionDef), ast.unparse(node.returns) if node.returns is not None else "")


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


def _decorators(node: ast.AST) -> set[str]:
    return {getattr(d, "id", getattr(d, "attr", getattr(getattr(d, "func", None), "id", "")))
            for d in getattr(node, "decorator_list", [])}


def _record_init(node: ast.ClassDef) -> Func | None:
    """The __init__ a dataclass / NamedTuple gets from its annotated fields."""
    params = []
    for item in node.body:
        if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name) and "ClassVar" not in \
                ast.unparse(item.annotation):
            default = item.value
            if isinstance(default, ast.Call) and getattr(default.func, "id", "") == "field":
                literal = next((k.value for k in default.keywords if k.arg == "default"), None)
                has_default = literal is not None or any(k.arg == "default_factory" for k in default.keywords)
                param = _py_param(ast.arg(item.target.id, item.annotation), literal)
                param.has_default = has_default
            else:
                param = _py_param(ast.arg(item.target.id, item.annotation), default)
            params.append(param)
    text = ", ".join(p.name + (f": {p.annotation}" if p.annotation else "") for p in params)
    return Func("__init__", params, f"{node.name}({text})", node.lineno)


def _imports(tree: ast.Module, module: str) -> dict[str, str]:
    """name -> dotted module of every `from x import Name` (relative ones resolved against the module)."""
    found = {}
    package = module.split(".")[:-1]
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            base = package[:len(package) - (node.level - 1)] if node.level else []
            dotted = ".".join(base + ([node.module] if node.module else []))
            for alias in node.names:
                found[alias.asname or alias.name] = dotted
    return found


def _klass(node: ast.ClassDef, functions: dict, checkers: frozenset = frozenset()) -> Klass:
    """checkers: the module's functions that raise (`_validate(name, value)` called by a constructor checks it)."""
    bases = {getattr(b, "id", getattr(b, "attr", "")) for b in node.bases}
    record = "dataclass" in _decorators(node) or bool(bases & set(RECORD_BASES))
    init, methods, factories, props = None, [], [], []
    for item in node.body:
        if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        decorators = _decorators(item)
        if decorators & {"property", "cached_property"}:
            props.append(item.name)
            continue
        if decorators & {"setter", "deleter"}:
            continue
        if item.name == "__init__":
            init = _py_func(item, method=True)
            functions[id(item)] = init
        elif "classmethod" in decorators and not item.name.startswith("_"):
            func = _py_func(item, method=True)
            functions[id(item)] = func
            factories.append(func)
        elif not item.name.startswith("_"):
            func = _py_func(item, method="staticmethod" not in decorators)
            functions[id(item)] = func
            methods.append(func)
    if init is None and record:
        init = _record_init(node)
    exception = any(b.endswith(("Exception", "Error", "Warning")) for b in bases)
    checks = any(isinstance(item, ast.FunctionDef) and item.name in ("__init__", "__post_init__", "__new__") and
                 any(isinstance(n, (ast.If, ast.Raise, ast.Assert)) or isinstance(n, ast.Call) and
                     getattr(n.func, "id", "") in checkers for n in ast.walk(item))
                 for item in node.body)
    return Klass(node.name, init, methods, node.lineno, factories, props, record, exception, checks)


def _type_aliases(tree: ast.Module, api: ModuleApi) -> None:
    """`Point = tuple[float, float]`: a parameter annotated `Point` is read as the tuple."""
    aliases = {}
    for node in tree.body:
        target = node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else \
            node.target if isinstance(node, ast.AnnAssign) and "TypeAlias" in ast.unparse(node.annotation) else None
        if isinstance(target, ast.Name) and isinstance(node.value, ast.Subscript) \
                and "Callable" not in ast.unparse(node.value):       # no function can be generated: left as it was
            aliases[target.id] = ast.unparse(node.value)
    if not aliases:
        return
    funcs = api.functions + [m for k in api.classes for m in k.methods + k.factories + ([k.init] if k.init else [])]
    for func in funcs:
        for param in func.params:
            if param.annotation in aliases:
                param.annotation = aliases[param.annotation]


def python_api(rel: str, text: str) -> ModuleApi | None:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    from engine.coding.assist.test_evidence.py_facts import analyse
    constants = _constants(tree.body)
    api = ModuleApi(rel, PY, module=_module_path(rel))
    api.decimal = bool(re.search(r"\bDecimal\b", text))
    api.scale = "0.01" if api.decimal else "1"
    api.imports = _imports(tree, api.module)
    functions: dict = {}
    checkers = frozenset(n.name for n in tree.body if isinstance(n, ast.FunctionDef)
                         and any(isinstance(inner, ast.Raise) for inner in ast.walk(n)))
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            func = _py_func(node, method=False)
            for param in func.params:
                param.keys = _mapping_keys(node, param.name)
            functions[id(node)] = func
            api.functions.append(func)
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            constants.update(_constants(node.body))
            api.classes.append(_klass(node, functions, checkers))
    _type_aliases(tree, api)
    api.boundaries = _py_boundaries(tree, constants)
    analyse(tree, api, functions)
    return api


__all__ = ["Func", "JS_SUFFIXES", "Klass", "ModuleApi", "PY_SUFFIXES", "Param", "blank_js", "javascript_api",
           "language_of", "python_api", "read_module"]
