"""
Targets and focus of trace_execution: what to run and which code to trace.

Target forms (always relative to the project root, never outside it):
    tests/test_x.py::test_parse            pytest test id (also a test file, "-k expr" allowed)
    scripts/probe.py --flag value          a Python script with its arguments
    durations:parse_duration('1h30m')      module:function(args) expression; arguments are LITERALS only
    pkg/mod.py:Class.method(1, k=2)        (the module may be a dotted name or a .py path)
    lib/math.js:add(1, 2)  /  app.js arg   JavaScript (best effort: exported functions only)
    test/sum.test.js                       node's built-in test runner

Focus entries: file paths ("src/a.py"), function names ("parse_duration", "Parser.feed") or "file.py:function".
"""

from __future__ import annotations

import ast
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

PYTHON, JAVASCRIPT, UNSUPPORTED = "python", "javascript", "unsupported"
JS_EXTENSIONS = (".js", ".cjs", ".mjs", ".ts", ".cts", ".mts", ".jsx", ".tsx")
OTHER_LANGUAGES = {".go": "Go", ".rs": "Rust", ".java": "Java", ".kt": "Kotlin", ".rb": "Ruby", ".php": "PHP",
                   ".c": "C", ".cc": "C++", ".cpp": "C++", ".h": "C/C++", ".hpp": "C++", ".cs": "C#", ".swift": "Swift",
                   ".scala": "Scala", ".ex": "Elixir", ".exs": "Elixir", ".dart": "Dart", ".lua": "Lua", ".jl": "Julia",
                   ".r": "R", ".sh": "shell"}
CALL_TARGET = re.compile(r"^(?P<module>[\w./\\-]+?):(?P<call>[A-Za-z_][\w.]*\s*\(.*\))\s*$", re.DOTALL)
PYTEST_UNSAFE = {"--pdb", "--trace", "--pdbcls", "-s", "--capture=no", "--lf", "--last-failed", "--ff"}
JS_TEST = re.compile(r"(\.|_)(test|spec)\.[cm]?[jt]sx?$")
JS_TEST_FOLDERS = {"test", "tests", "__tests__", "spec", "specs"}       # not "latest/" or "contest/"


@dataclass
class TraceTarget:
    language: str
    kind: str = ""                    # pytest | script | call | node_test
    label: str = ""
    error: str = ""
    pytest_args: list[str] = field(default_factory=list)
    script: Path | None = None
    argv: list[str] = field(default_factory=list)
    module: str = ""                  # Python: dotted module; JS: absolute file path
    call: str = ""                    # "function(args)" (validated)
    entry_files: list[Path] = field(default_factory=list)   # the test file / script: traced when a focus is given
                                                            # (not the module of a call: the focus decides there)


@dataclass
class Focus:
    files: list[Path] = field(default_factory=list)
    functions: list[str] = field(default_factory=list)

    def empty(self) -> bool:
        return not self.files and not self.functions

    def describe(self, root: Path) -> str:
        names = [_relative(p, root) for p in self.files] + self.functions
        return ", ".join(names[:8]) + (f" (+{len(names) - 8})" if len(names) > 8 else "") if names else "all project files"


def _relative(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _inside(path: Path, roots: list[Path]) -> bool:
    try:
        real = path.resolve()
    except OSError:
        return False
    return any(real == r or real.is_relative_to(r) for r in roots)


def unsupported_message(language: str) -> str:
    return (f"trace_execution does not support {language} (runtime tracing exists for Python, and best effort for "
            "JavaScript/TypeScript). Alternative: add temporary prints of the variables at the suspicious lines, "
            "marked `# DEBUG` (or `// DEBUG`), or write a small probe program in $CARLEGID_SCRATCH, run it, "
            "and remove the prints after the fix.")


def validate_call(call: str) -> str:
    """'' when the call expression is a plain call with literal arguments, else the reason."""
    try:
        tree = ast.parse(call.strip(), mode="eval").body
    except SyntaxError as exc:
        return f"invalid call expression: {exc.msg}"
    if not isinstance(tree, ast.Call):
        return "expected a call like function(args)"
    node = tree.func
    while isinstance(node, ast.Attribute):
        node = node.value
    if not isinstance(node, ast.Name):
        return "the function must be a name or a dotted name (Class.method)"
    try:
        for argument in [*tree.args, *[k.value for k in tree.keywords]]:
            ast.literal_eval(argument)
    except (ValueError, SyntaxError, TypeError):
        return "arguments must be literals (numbers, strings, lists, dicts, tuples, True/False/None)"
    if any(k.arg is None for k in tree.keywords):
        return "**kwargs are not supported: pass literal keyword arguments"
    return ""


def _python_module(spec: str, root: Path) -> tuple[str, Path | None]:
    """'pkg.mod' or 'pkg/mod.py' -> (dotted module, its file) when it exists under root (or root/src)."""
    spec = spec.replace("\\", "/")
    for base in (root, root / "src"):
        if spec.endswith(".py"):
            path = (base / spec)
            if path.is_file():
                try:
                    relative = path.resolve().relative_to(base.resolve()).with_suffix("")
                except ValueError:                        # absolute, "../" or a symlink: outside the project
                    continue
                return ".".join(relative.parts), path.resolve()
            continue
        parts = spec.split(".")
        for candidate in (base.joinpath(*parts).with_suffix(".py"), base.joinpath(*parts, "__init__.py")):
            if candidate.is_file() and candidate.resolve().is_relative_to(root.resolve()):
                return spec, candidate.resolve()
    return "", None


def parse_target(text: str, root: Path, allowed_roots: list[Path] | None = None) -> TraceTarget:
    """What to run; .error is set when the target is not valid (with the expected forms)."""
    text = (text or "").strip()
    roots = [r.resolve() for r in (allowed_roots or [root])]
    if not text:
        return TraceTarget(UNSUPPORTED, error="empty target: give a pytest test id, a script path with arguments, "
                                              "or module:function(args)")
    match = CALL_TARGET.match(text)
    if match and "::" not in text:
        module, call = match.group("module"), match.group("call").strip()
        reason = validate_call(call)
        if reason:
            return TraceTarget(UNSUPPORTED, error=reason)
        suffix = Path(module).suffix.lower()
        if suffix in JS_EXTENSIONS:
            path = (root / module).resolve()
            if not path.is_file() or not _inside(path, roots):
                return TraceTarget(UNSUPPORTED, error=f"module file not found in the project: {module}")
            return TraceTarget(JAVASCRIPT, "call", text, module=str(path), call=call)
        if suffix in OTHER_LANGUAGES:
            return TraceTarget(UNSUPPORTED, error=unsupported_message(OTHER_LANGUAGES[suffix]))
        dotted, path = _python_module(module, root)
        if not dotted:
            js = next((root / (module + ext) for ext in (".js", ".cjs", ".ts")
                       if (root / (module + ext)).is_file() and _inside(root / (module + ext), roots)), None)
            if js is not None:
                return TraceTarget(JAVASCRIPT, "call", text, module=str(js.resolve()), call=call)
            return TraceTarget(UNSUPPORTED, error=f"module not found in the project: {module} (use a dotted name "
                                                  "importable from the project root, or a path like pkg/mod.py)")
        return TraceTarget(PYTHON, "call", text, module=dotted, call=call)
    try:
        tokens = shlex.split(text)
    except ValueError as exc:
        return TraceTarget(UNSUPPORTED, error=f"cannot parse the target: {exc}")
    first = tokens[0]
    file_part = first.split("::", 1)[0]
    path = (root / file_part).resolve() if not Path(file_part).is_absolute() else Path(file_part).resolve()
    suffix = path.suffix.lower()
    if suffix in OTHER_LANGUAGES:
        return TraceTarget(UNSUPPORTED, error=unsupported_message(OTHER_LANGUAGES[suffix]))
    if not path.exists():
        return TraceTarget(UNSUPPORTED, error=f"not found in the project: {file_part}. Expected a pytest test id "
                                              "(tests/test_x.py::test_name), a script path with arguments, or "
                                              "module:function(args)")
    if not _inside(path, roots):
        return TraceTarget(UNSUPPORTED, error=f"the target must be inside the project: {file_part}")
    name = path.name
    if suffix == ".py" or path.is_dir():
        is_test = "::" in first or name.startswith("test_") or name.endswith("_test.py") or path.is_dir() \
            or any(t in ("-k", "-m") for t in tokens[1:])
        if is_test:
            # "--pdbcls=mod:Cls" / "--capture=no" too: an option is unsafe with or without its "=value"
            arguments = [t for t in tokens if t.split("=", 1)[0] not in PYTEST_UNSAFE and t not in PYTEST_UNSAFE]
            return TraceTarget(PYTHON, "pytest", text, pytest_args=arguments,
                               entry_files=[path] if path.is_file() else [])
        return TraceTarget(PYTHON, "script", text, script=path, argv=tokens[1:], entry_files=[path])
    if suffix in JS_EXTENSIONS:
        kind = "node_test" if JS_TEST.search(name) or path.parent.name.lower() in JS_TEST_FOLDERS else "script"
        return TraceTarget(JAVASCRIPT, kind, text, script=path, argv=tokens[1:], entry_files=[path])
    return TraceTarget(UNSUPPORTED, error=unsupported_message(suffix or "this kind of file"))


def parse_focus(entries, root: Path) -> Focus:
    """Files and function names from the focus argument (a list or a comma separated string)."""
    if isinstance(entries, str):
        entries = [part for part in re.split(r"[,\n]", entries)]
    focus = Focus()
    for raw in entries or []:
        entry = str(raw or "").strip()
        if not entry:
            continue
        function = ""
        if ":" in entry and not re.match(r"^[A-Za-z]:[\\/]", entry):
            entry, function = entry.split(":", 1)
            entry, function = entry.strip(), function.strip().split("(")[0]
        candidate = (root / entry).resolve() if not Path(entry).is_absolute() else Path(entry).resolve()
        looks_like_file = "/" in entry or "\\" in entry or Path(entry).suffix.lower() in (".py", *JS_EXTENSIONS)
        if looks_like_file and candidate.is_file() and _inside(candidate, [root.resolve()]):
            focus.files.append(candidate)
        elif not looks_like_file and re.match(r"^[A-Za-z_][\w.]*$", entry):
            focus.functions.append(entry)
            if "." in entry:
                focus.functions.append(entry.rsplit(".", 1)[1])
        if function and re.match(r"^[A-Za-z_][\w.]*$", function):
            focus.functions.append(function)
            if "." in function:
                focus.functions.append(function.rsplit(".", 1)[1])
    focus.files = list(dict.fromkeys(focus.files))
    focus.functions = list(dict.fromkeys(focus.functions))
    return focus


TRACEBACK_FILE = re.compile(r"""(?:File "([^"]+)", line \d+|^([\w./\\-]+\.(?:py|[cm]?[jt]sx?)):\d+)""", re.MULTILINE)


def files_in_text(text: str, root: Path, limit: int = 8) -> list[Path]:
    """Project files named in a traceback / failure text (frames of the failing test)."""
    found: list[Path] = []
    root = root.resolve()
    for match in TRACEBACK_FILE.finditer(text or ""):
        name = match.group(1) or match.group(2)
        path = (root / name).resolve() if not Path(name).is_absolute() else Path(name).resolve()
        if path.is_file() and _inside(path, [root]) and not any(
                part in ("site-packages", "node_modules", ".venv", "venv") for part in path.parts):
            if path not in found:
                found.append(path)
        if len(found) >= limit:
            break
    return found
