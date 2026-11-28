"""
"Verify assumptions": calls, methods and imports the code relies on must exist, with a compatible arity.

Python (in process, static, no tool needed): for one file of the project
  - `from pkg.mod import name` / `from . import name` where pkg.mod is a PROJECT module: `name` must be bound at
    the module's top level (def, class, assignment, import...) or be a submodule
  - `mod.func(...)` where mod is a project module bound by an import: `func` must exist in it
  - `self.method(...)` inside a class whose bases are all classes of the same file: the method/attribute must exist
    (not for classes that other classes extend, nor mixin / abstract base names: subclasses may define it)
  - calls to project functions (same file, imported from a project module, module.func, self.method): the number of
    positional arguments and the keyword names must fit the signature (missing required / too many / unknown
    keyword)
It is conservative: modules with `__getattr__`, star imports or globals()/setattr tricks, decorated functions (other
than staticmethod/classmethod), names defined more than once, names shadowed by a local, *args/**kwargs splats at
the call and classes with external bases are not judged. External libraries are never judged (lookup_api covers
them).

Other languages: the diagnostics of a language server that is ALREADY running for the project (never started here)
whose message is about an unknown / undefined symbol (lsp_unknown_symbols).

    symbol_problems(root, "pkg/app.py", text)  -> [Problem(tool="symbols", code="unknown-symbol" | "arity", ...)]
"""

from __future__ import annotations

import ast
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

TOOL = "symbols"
UNKNOWN, ARITY = "unknown-symbol", "arity"
DYNAMIC_CALLS = {"globals", "vars", "setattr", "__import__", "exec"}
TRANSPARENT_DECORATORS = {"staticmethod", "classmethod"}
UNKNOWN_MESSAGE = re.compile(
    r"not defined|undefined|undeclared|cannot find|can't find|could not find|unresolved|cannot resolve|"
    r"does not exist|has no (member|attribute|field|method|exported member)|no member named|no field or method|"
    r"unknown (identifier|name|symbol|type|function|method)|is not a (function|member)|use of undeclared|"
    r"expected \d+ arguments?|too (many|few) arguments|not enough arguments|wrong number of arguments", re.IGNORECASE)
QUOTED_NAME = re.compile(r"['\"`‘“]([A-Za-z_$][\w$.:]*)['\"`’”]")


@dataclass
class ModuleInfo:
    path: Path
    names: set[str] = field(default_factory=set)
    functions: dict[str, ast.FunctionDef] = field(default_factory=dict)
    classes: dict[str, ast.ClassDef] = field(default_factory=dict)
    duplicates: set[str] = field(default_factory=set)
    submodules: set[str] = field(default_factory=set)
    dynamic: bool = False


def _is_dynamic(tree: ast.Module) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names):
            return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in DYNAMIC_CALLS:
            return True
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "__getattr__" and node.col_offset == 0:
            return True
    return False


def _bind_target(target: ast.AST, names: set[str]) -> None:
    for node in ast.walk(target):
        if isinstance(node, ast.Name):
            names.add(node.id)


def module_info(tree: ast.Module, path: Path) -> ModuleInfo:
    info = ModuleInfo(path, dynamic=_is_dynamic(tree))
    counts: dict[str, int] = {}

    def visit(statements: list[ast.stmt]) -> None:
        for node in statements:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                info.names.add(node.name)
                info.functions[node.name] = node
                counts[node.name] = counts.get(node.name, 0) + 1
            elif isinstance(node, ast.ClassDef):
                info.names.add(node.name)
                info.classes[node.name] = node
                counts[node.name] = counts.get(node.name, 0) + 1
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    info.names.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                for target in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                    _bind_target(target, info.names)
                    for name in [n.id for n in ast.walk(target) if isinstance(n, ast.Name)]:
                        counts[name] = counts.get(name, 0) + 1
            elif isinstance(node, getattr(ast, "TypeAlias", ())):        # `type X = ...` (Python 3.12)
                info.names.add(node.name.id)
                counts[node.name.id] = counts.get(node.name.id, 0) + 1
            elif isinstance(node, (ast.For, ast.AsyncFor)):
                _bind_target(node.target, info.names)
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    if item.optional_vars is not None:
                        _bind_target(item.optional_vars, info.names)
            elif isinstance(node, ast.Expr) and isinstance(node.value, ast.NamedExpr):
                info.names.add(node.value.target.id)
            # blocks at module level (if / try / with / for / while / match): their bindings are module names
            for attribute in ("body", "orelse", "finalbody"):
                block = getattr(node, attribute, None)
                if isinstance(block, list) and not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    visit(block)
            for handler in getattr(node, "handlers", []) or []:
                if handler.name:
                    info.names.add(handler.name)
                visit(handler.body)
            for case in getattr(node, "cases", []) or []:
                visit(case.body)

    visit(tree.body)
    for node in ast.walk(tree):                                   # `global X` inside functions binds a module name
        if isinstance(node, ast.Global):
            info.names.update(node.names)
        elif isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name):
            info.names.add(node.target.id)
    info.duplicates = {name for name, count in counts.items() if count > 1}
    return info


class ProjectModules:
    """Project modules by dotted name (root/ and root/src/ layouts), parsed once per content."""

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self._cache: dict[Path, tuple[tuple[int, int, int], ModuleInfo | None]] = {}

    def module_path(self, dotted: str) -> Path | None:
        parts = [p for p in dotted.split(".") if p]
        if not parts:
            return None
        for base in (self.root, self.root / "src"):
            candidate = base.joinpath(*parts)
            if candidate.with_suffix(".py").is_file():
                return candidate.with_suffix(".py")
            if (candidate / "__init__.py").is_file():
                return candidate / "__init__.py"
            if candidate.is_dir() and any(candidate.glob("*.py")):
                return candidate                                   # namespace package: only its submodules count
        return None

    def info(self, dotted: str) -> ModuleInfo | None:
        path = self.module_path(dotted)
        if path is None:
            return None
        package = path if path.is_dir() else (path.parent if path.name == "__init__.py" else None)
        try:
            # a package's submodules change with its folder (a file added or removed), not with its __init__.py
            status = path.stat()           # size too: coarse file-system clocks can give two edits one mtime
            stamp = (status.st_mtime_ns, status.st_size, package.stat().st_mtime_ns if package is not None else 0)
        except OSError:
            return None
        cached = self._cache.get(path)
        if cached and cached[0] == stamp:
            return cached[1]
        info: ModuleInfo | None
        if path.is_dir():
            info = ModuleInfo(path)
        else:
            try:
                info = module_info(ast.parse(path.read_text(encoding="utf-8", errors="replace")), path)
            except (SyntaxError, ValueError, RecursionError):
                info = None
        if info is not None:
            if package is not None:
                info.submodules = {p.stem for p in package.glob("*.py") if p.stem != "__init__"} | {
                    p.name for p in package.iterdir() if p.is_dir() and ((p / "__init__.py").is_file() or any(p.glob("*.py")))}
        self._cache[path] = (stamp, info)
        return info

    def relative(self, path: Path) -> str:
        try:
            return str(path.resolve().relative_to(self.root))
        except ValueError:
            return str(path)


class OriginalModules(ProjectModules):
    """The project as it was before the turn: today's modules overlaid with the turn's originals (relative path ->
    text, None = created in the turn), so the "before" check of a file sees the modules it imported then. Without
    it a symbol the turn removed from another module reads as already missing, and its new break is hidden
    (review 2026-10-29). Packages keep today's submodule lists."""

    def __init__(self, root: Path, originals: dict[str, str | None]):
        super().__init__(root)
        self.originals = {(self.root / relative).resolve(): text for relative, text in originals.items()}

    def module_path(self, dotted: str) -> Path | None:
        parts = [p for p in dotted.split(".") if p]
        for base in (self.root, self.root / "src") if parts else ():
            for candidate in (base.joinpath(*parts).with_suffix(".py"), base.joinpath(*parts) / "__init__.py"):
                if candidate.resolve() in self.originals:
                    return candidate if self.originals[candidate.resolve()] is not None else None
        return super().module_path(dotted)

    def info(self, dotted: str) -> ModuleInfo | None:
        path = self.module_path(dotted)
        text = self.originals.get(path.resolve()) if path is not None else None
        if text is None:
            return super().info(dotted)
        try:
            info = module_info(ast.parse(text), path)
        except (SyntaxError, ValueError, RecursionError):
            return None
        if path.name == "__init__.py":
            today = super().info(dotted)
            info.submodules = today.submodules if today is not None else set()
        return info


def _package_of(relative: str) -> list[str]:
    parts = list(Path(relative).with_suffix("").parts)
    if parts and parts[0] == "src":
        parts = parts[1:]
    return parts[:-1]                                              # the file's package (also for __init__.py)


def _absolute_module(node: ast.ImportFrom, relative: str) -> str | None:
    if not node.level:
        return node.module
    package = _package_of(relative)
    if node.level - 1 > len(package):
        return None
    base = package[:len(package) - (node.level - 1)]
    return ".".join(base + ([node.module] if node.module else []))


def _shadowed_names(tree: ast.Module) -> set[str]:
    """Names bound inside functions (parameters, locals): a call through them may not be the module-level function."""
    names: set[str] = set()
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        arguments = function.args
        for argument in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg]:
            if argument is not None:
                names.add(argument.arg)
        for node in ast.walk(function):
            if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                names.add(node.id)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node is not function:
                names.add(node.name)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                names.add(node.name)
    return names


def _judgeable(function: ast.FunctionDef) -> bool:
    for decorator in function.decorator_list:
        name = decorator.id if isinstance(decorator, ast.Name) else None
        if name not in TRANSPARENT_DECORATORS:
            return False
    return True


def _is_static(function: ast.FunctionDef) -> bool:
    return any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in function.decorator_list)


def arity_problem(function: ast.FunctionDef, call: ast.Call, skip_first: bool) -> str | None:
    """Why the call cannot fit the signature (None: it fits or cannot be judged)."""
    if any(isinstance(arg, ast.Starred) for arg in call.args) or any(k.arg is None for k in call.keywords):
        return None
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    if skip_first:
        if not positional:
            return None
        positional = positional[1:]
    posonly = {a.arg for a in arguments.posonlyargs}
    defaults = len(arguments.defaults)
    total_positional = [*arguments.posonlyargs, *arguments.args]
    required_from = len(total_positional) - defaults                # index (in the full list) of the first default
    offset = 1 if skip_first else 0
    given = len(call.args)
    if given > len(positional) and arguments.vararg is None:
        return (f"{function.name}() takes {len(positional)} positional argument{'s' if len(positional) != 1 else ''} "
                f"but the call gives {given}")
    keyword_names = [k.arg for k in call.keywords]
    allowed = {a.arg for a in positional if a.arg not in posonly} | {a.arg for a in arguments.kwonlyargs}
    for name in keyword_names:
        if name not in allowed and arguments.kwarg is None:
            return f"{function.name}() has no parameter '{name}'"
        if name in {a.arg for a in positional[:given]} and name not in posonly:
            return f"{function.name}() gets '{name}' both by position and by keyword"
    for index, argument in enumerate(positional):
        if index < given:
            continue
        has_default = index + offset >= required_from
        if not has_default and argument.arg not in keyword_names:
            return f"{function.name}() is called without its required argument '{argument.arg}'"
    for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults):
        if default is None and argument.arg not in keyword_names:
            return f"{function.name}() is called without its required keyword argument '{argument.arg}'"
    return None


def _class_members(cls: ast.ClassDef, classes: dict[str, ast.ClassDef], seen: set[str] | None = None) -> tuple[dict, set] | None:
    """(methods by name, all member names) of a class and its same-file bases; None when a base is not resolvable."""
    seen = seen or set()
    if cls.name in seen:
        return None
    seen.add(cls.name)
    methods: dict[str, ast.FunctionDef] = {}
    names: set[str] = set()
    for base in cls.bases:
        if isinstance(base, ast.Name) and base.id == "object":
            continue
        if not isinstance(base, ast.Name) or base.id not in classes:
            return None
        inherited = _class_members(classes[base.id], classes, seen)
        if inherited is None:
            return None
        methods.update(inherited[0])
        names |= inherited[1]
    if cls.keywords:                                               # metaclass=...: anything may be added
        return None
    for decorator in cls.decorator_list:                           # class decorators may add methods (dataclass: dunders)
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if ast.unparse(target) not in ("dataclass", "dataclasses.dataclass"):
            return None
    for node in cls.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in ("__getattr__", "__getattribute__"):
                return None
            names.add(node.name)
            methods[node.name] = node
        elif isinstance(node, ast.ClassDef):
            names.add(node.name)
        elif isinstance(node, getattr(ast, "TypeAlias", ())):
            names.add(node.name.id)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                _bind_target(target, names)
    for node in ast.walk(cls):                                     # self.x = ... anywhere in the class
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store) and isinstance(node.value, ast.Name) \
                and node.value.id in ("self", "cls"):
            names.add(node.attr)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "setattr":
            return None
    duplicates = {n.name for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    counts = [n.name for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    for name in duplicates:
        if counts.count(name) > 1:
            methods.pop(name, None)                                # property setters, overloads: no arity check
    return methods, names


def symbol_problems(root: Path, relative: str, text: str, modules: ProjectModules | None = None) -> list:
    """Unknown symbols and arity mismatches of one Python file (see the module docstring). Never raises."""
    from engine.coding.verification.static_checks import ERROR, Problem

    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return []
    modules = modules or ProjectModules(root)
    problems: list = []

    def report(node: ast.AST, code: str, message: str) -> None:
        problems.append(Problem(TOOL, relative, getattr(node, "lineno", 0), code, message, ERROR))

    try:
        local = module_info(tree, Path(relative))
        shadowed = _shadowed_names(tree)
        functions: dict[str, tuple[ast.FunctionDef, str]] = {}            # callable name -> (def, where)
        module_bindings: dict[str, tuple[ModuleInfo, str]] = {}          # name -> (module, dotted name)
        imported_names: set[str] = set()
        for name, function in local.functions.items():
            if name not in local.duplicates:
                functions[name] = (function, relative)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                dotted = _absolute_module(node, relative)
                info = modules.info(dotted) if dotted else None
                if info is None:
                    continue
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    bound = alias.asname or alias.name
                    imported_names.add(bound)
                    if alias.name in info.submodules:
                        sub = modules.info(f"{dotted}.{alias.name}")
                        if sub is not None:
                            module_bindings[bound] = (sub, f"{dotted}.{alias.name}")
                        continue
                    if alias.name not in info.names:
                        if not info.dynamic:
                            report(node, UNKNOWN, f"unknown symbol '{alias.name}': project module {dotted} "
                                                  f"({modules.relative(info.path)}) does not define it")
                        continue
                    function = info.functions.get(alias.name)
                    if function is not None and alias.name not in info.duplicates and not info.dynamic:
                        functions[bound] = (function, modules.relative(info.path))
                    elif bound in functions:
                        functions.pop(bound, None)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    info = modules.info(alias.name)
                    bound = alias.asname or (alias.name if "." not in alias.name else None)
                    if bound:
                        imported_names.add(bound)
                    if info is not None and bound:
                        module_bindings[bound] = (info, alias.name)
        # a module-level name rebound by an import or assignment elsewhere is not a plain function any more
        for name in list(functions):
            if name in shadowed or (name in local.duplicates):
                functions.pop(name, None)
        for name in list(module_bindings):
            if name in shadowed or name in local.functions or name in local.classes:
                module_bindings.pop(name, None)

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Name) and func.id in functions:
                function, where = functions[func.id]
                if _judgeable(function):
                    problem = arity_problem(function, node, skip_first=False)
                    if problem:
                        report(node, ARITY, f"{problem} (defined in {where})")
            elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in module_bindings:
                info, dotted = module_bindings[func.value.id]
                if info.dynamic:
                    continue
                if func.attr not in info.names and func.attr not in info.submodules:
                    report(node, UNKNOWN, f"unknown symbol '{func.value.id}.{func.attr}': project module {dotted} "
                                          f"({modules.relative(info.path)}) does not define '{func.attr}'")
                    continue
                function = info.functions.get(func.attr)
                if function is not None and func.attr not in info.duplicates and _judgeable(function):
                    problem = arity_problem(function, node, skip_first=False)
                    if problem:
                        report(node, ARITY, f"{problem} (defined in {modules.relative(info.path)})")
        if not local.dynamic:
            _check_self_calls(tree, local, relative, report, _subclassed(root, tree))
    except RecursionError:
        return []
    return sorted(problems, key=lambda problem: problem.line)


MIXIN_NAME = re.compile(r"Mixin$|^(Abstract|Base)[A-Z_]|Base$|Interface$|Protocol$")


def _subclassed(root: Path, tree: ast.Module) -> set[str]:
    """Classes of the file that other classes extend (this file, or the project per its repository index).

    A base class or mixin may call methods that only its subclasses (or the classes mixing it in) define: its
    self-calls cannot be judged from the class alone.
    """
    names = {cls.name for cls in ast.walk(tree) if isinstance(cls, ast.ClassDef)}
    extended: set[str] = set()
    for cls in ast.walk(tree):
        if isinstance(cls, ast.ClassDef):
            for base in cls.bases:
                target = base.value if isinstance(base, ast.Subscript) else base
                name = target.id if isinstance(target, ast.Name) else target.attr if isinstance(target, ast.Attribute) else ""
                if name in names:
                    extended.add(name)
    remaining = sorted(names - extended)
    if remaining:
        try:
            from engine.coding.repo_index import existing_index
            index = existing_index(root)
            if index is not None:
                marks = ",".join("?" * len(remaining))
                rows = index.query(f"SELECT DISTINCT callee FROM refs WHERE kind = 'inherit' AND callee IN ({marks})",
                                   remaining)
                extended |= {row[0] for row in rows}
        except Exception as exc:                                        # the index is a hint only
            logger.debug("Repository index not used for the subclass lookup: %s", exc)
    return extended


def _check_self_calls(tree: ast.Module, local: ModuleInfo, relative: str, report,
                      subclassed: set[str] | None = None) -> None:
    classes = {name: cls for name, cls in local.classes.items() if name not in local.duplicates}
    for cls in classes.values():
        if cls.name in (subclassed or set()) or MIXIN_NAME.search(cls.name):
            continue                                             # its subclasses may define what it calls
        members = _class_members(cls, classes)
        if members is None:
            continue
        methods, names = members
        for method in cls.body:
            if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)) or _is_static(method):
                continue
            arguments = [*method.args.posonlyargs, *method.args.args]
            if not arguments or arguments[0].arg not in ("self", "cls"):
                continue
            receiver = arguments[0].arg
            for node in ast.walk(method):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Name) and node.func.value.id == receiver):
                    continue
                attribute = node.func.attr
                if attribute.startswith("__") and attribute.endswith("__"):
                    continue
                if attribute not in names:
                    report(node, UNKNOWN, f"unknown symbol '{receiver}.{attribute}': class {cls.name} has no method or "
                                          f"attribute '{attribute}'")
                    continue
                target = methods.get(attribute)
                if target is not None and _judgeable(target):
                    problem = arity_problem(target, node, skip_first=not _is_static(target))
                    if problem:
                        report(node, ARITY, f"{problem} (method of {cls.name} in {relative})")


# --------------------------------------------------------------------------- #
# Other languages: an already running language server
# --------------------------------------------------------------------------- #

async def lsp_unknown_symbols(root: Path, relative: str, original: str | None, wait_s: float = 3.0) -> tuple[str, list] | None:
    """(tool name, problems) from the running language server of the file's language; None when none is running."""
    from engine.coding.lsp import LspError, get_manager, language_for_path
    from engine.coding.verification.static_checks import ERROR, Problem

    path = Path(root) / relative
    language = language_for_path(path)
    if not language or language == "python":
        return None
    client = get_manager().running(root, language)
    if client is None:
        return None
    try:
        diagnostics = await client.diagnostics(path, wait_s=wait_s)
    except LspError:
        return None
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    problems = []
    for item in diagnostics:
        if item.severity != "error" or not UNKNOWN_MESSAGE.search(item.message):
            continue
        if original is not None:
            match = QUOTED_NAME.search(item.message)
            if match:
                name = match.group(1).split(".")[-1].split("::")[-1]
                if re.search(rf"(?<![\w$]){re.escape(name)}(?![\w$])", original):
                    continue                                     # the name was already there: not this turn's
            else:
                code = lines[item.line - 1].strip() if 0 < item.line <= len(lines) else ""
                if code and code in original:
                    continue
        problems.append(Problem(f"lsp:{client.name}", relative, item.line, UNKNOWN, item.message, ERROR))
    return f"lsp:{client.name}", problems
