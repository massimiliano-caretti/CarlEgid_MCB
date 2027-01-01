"""
Python code (run_python) of the destructive command guard (destructive_rules.py).

python_candidates() reads the AST of a run_python script: subprocess / os.system / exec* / spawn* calls become the
candidates of the command they run (through destructive_rules.detect / shell_candidates), shutil.rmtree, os.remove,
Path.unlink / rmdir, send2trash, moves and renames, os.kill and destructive SQL become candidates of their own.
PythonValues resolves the paths known before the script runs; the others are confirmed (fail closed).
"""

from __future__ import annotations

import ast
import os
import shlex
from typing import Any

from engine.security.guards.destructive_commands import Candidate, _sql_statements
from engine.security.shell.shell_parse import SimpleCommand
from engine.security.shell.shell_unwrap import Invocation, unwrap


# ---------------------------------------------------------------------------

SUBPROCESS_FUNCTIONS = {"subprocess.run", "subprocess.call", "subprocess.check_call", "subprocess.check_output",
                        "subprocess.Popen", "subprocess.getoutput", "subprocess.getstatusoutput", "os.system",
                        "os.popen", "asyncio.create_subprocess_shell", "asyncio.create_subprocess_exec",
                        "os.execvp", "os.execv", "os.execlp", "os.spawnvp", "pty.spawn", "os.execve", "os.execvpe",
                        "os.spawnv", "os.spawnve", "os.spawnvpe", "os.execl", "os.execle", "os.execlpe", "os.spawnl",
                        "os.spawnle", "os.spawnlp", "os.spawnlpe"}
# Functions that take the program and its arguments as separate positional arguments: (index of the program, index
# of the first argument after it; arg0 of the exec*/spawn* "l" variants is only a name)
VARIADIC_ARGV = {"asyncio.create_subprocess_exec": (0, 1), "os.execl": (0, 2), "os.execle": (0, 2), "os.execlp": (0, 2),
                 "os.execlpe": (0, 2), "os.spawnl": (1, 3), "os.spawnle": (1, 3), "os.spawnlp": (1, 3),
                 "os.spawnlpe": (1, 3)}
# Functions whose argv list is not the first argument: its position
ARGV_POSITION = {"os.execv": 1, "os.execvp": 1, "os.execve": 1, "os.execvpe": 1, "os.spawnv": 2, "os.spawnvp": 2,
                 "os.spawnve": 2, "os.spawnvpe": 2}
SHELL_STRING_FUNCTIONS = {"os.system", "os.popen", "subprocess.getoutput", "subprocess.getstatusoutput",
                          "asyncio.create_subprocess_shell"}
SQL_METHODS = {"execute", "executescript", "executemany", "exec_driver_sql", "sql", "query", "raw", "run_sql"}


def _dotted(node: ast.AST, aliases: dict[str, str]) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(aliases.get(node.id, node.id))
    else:
        return ""
    return ".".join(reversed(parts))


def _literal_text(node: ast.AST | None) -> str | None:
    """A string literal (f-strings: constant parts, the rest as $X), Path("x") and "a" / "b" joins."""
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "$X" for v in node.values)
    if isinstance(node, ast.Call) and node.args and isinstance(node.func, (ast.Name, ast.Attribute)):
        name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr
        if name in ("Path", "PurePath", "PosixPath", "expanduser", "abspath", "realpath"):
            return _literal_text(node.args[0])
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.Add)):
        left, right = _literal_text(node.left), _literal_text(node.right)
        if left is not None and right is not None:
            return f"{left}/{right}" if isinstance(node.op, ast.Div) else left + right
    return None


def _argv_slice(node: ast.AST | None, aliases: dict[str, str], script_argv: list[str] | None) -> list[str] | None:
    """
    sys.argv[a:b] of a `python -c CODE ARG...` whose arguments are known (script_argv = ['-c', ARG...]): the program a
    runner like `subprocess.run(sys.argv[2:], stdin=...)` starts is judged itself; None = not such a slice.
    """
    if script_argv is None or not isinstance(node, ast.Subscript) or _dotted(node.value, aliases) != "sys.argv":
        return None
    index = node.slice
    if not isinstance(index, ast.Slice) or index.step is not None:
        return None
    bounds = []
    for bound in (index.lower, index.upper):
        if bound is not None and not (isinstance(bound, ast.Constant) and type(bound.value) is int):
            return None
        bounds.append(bound.value if bound is not None else None)
    return script_argv[bounds[0]:bounds[1]]


def variadic_argv(name: str, node: ast.Call) -> list[str]:
    """argv of a VARIADIC_ARGV call (non-literal words as $X; the env dict of the "e" variants is a harmless extra word)."""
    program, rest = VARIADIC_ARGV[name]
    if len(node.args) <= program:
        return []
    return [_literal_text(a) or "$X" for a in [node.args[program], *node.args[rest:]]]


def _argv_candidates(argv: list[str]) -> list[Candidate]:
    """Candidates of a program run with an argv list: wrappers (sudo, bash -c, env...) are removed like in a shell line."""
    from engine.security.guards.destructive_rules import detect  # detect() reads Python code here: imported late
    return [candidate for invocation in unwrap(SimpleCommand(list(argv), literal=True)) for candidate in detect(invocation)]


# Names a Path constructor goes by (pathlib and its pure variants; imports with another name resolve through aliases)
PATH_CONSTRUCTORS = {"Path", "PurePath", "PosixPath", "WindowsPath", "PurePosixPath", "PureWindowsPath"}
PATH_METHODS = {"joinpath", "with_suffix", "with_name", "expanduser", "resolve", "absolute"}
# Folders / files a script creates itself in the temp folder: deleting or replacing under them loses nothing of the user's
TEMP_PATH_FACTORIES = {"tempfile.mkdtemp", "tempfile.mktemp"}
TEMP_OBJECT_FACTORIES = {"tempfile.TemporaryDirectory", "tempfile.NamedTemporaryFile"}
# Where a path the script creates in the temp folder is judged: a name inside the temp folder that does not exist before
# the script runs (a delete there loses nothing; a move of the user's files into it is still a move away)
TEMP_CREATED_NAME = ".carlegid-created-by-the-script"
_UNKNOWN = object()                      # a name whose value cannot be known before the script runs
_PATH_LIKE = object()                    # ... known to be a path (a loop over glob / rglob / iterdir)


def _created_temp() -> str:
    import tempfile
    return os.path.join(tempfile.gettempdir(), TEMP_CREATED_NAME)


def _stored_names(target: ast.AST) -> list[str]:
    return [node.id for node in ast.walk(target) if isinstance(node, ast.Name)]


class PythonValues:
    """
    Path values of a run_python script that are known before it runs: string literals, names assigned exactly once
    to a known value, f-strings, os.path.join / Path(...) / `/` and `+` joins of known parts, Path.home() / cwd(),
    expanduser, and what the script creates in the temp folder (tempfile.mkdtemp, mkstemp, TemporaryDirectory,
    NamedTemporaryFile). Everything else is unknown: function parameters, loop variables, names bound twice or in
    other ways, attributes, results of other calls. The guard confirms a delete or overwrite of an unknown path
    (fail closed) instead of letting it run unseen.
    """

    def __init__(self, tree: ast.AST, aliases: dict[str, str]):
        self.aliases = aliases
        seen: dict[str, list[Any]] = {}

        def bind(name: str, value: Any) -> None:
            seen.setdefault(name, []).append(value)

        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    self._bind_assignment(target, node.value, bind)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                bind(node.target.id, node.value if node.value is not None else _UNKNOWN)
            elif isinstance(node, (ast.AugAssign, ast.NamedExpr)):
                for name in _stored_names(node.target):
                    bind(name, _UNKNOWN)
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    if isinstance(item.optional_vars, ast.Name):
                        bind(item.optional_vars.id, ("with", item.context_expr))
                    elif item.optional_vars is not None:
                        for name in _stored_names(item.optional_vars):
                            bind(name, _UNKNOWN)
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                listing = isinstance(node.iter, ast.Call) and isinstance(node.iter.func, ast.Attribute) \
                    and node.iter.func.attr in ("glob", "rglob", "iterdir")
                for name in _stored_names(node.target):
                    bind(name, _PATH_LIKE if listing and isinstance(node.target, ast.Name) else _UNKNOWN)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                arguments = node.args
                for argument in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs,
                                 *([arguments.vararg] if arguments.vararg else []),
                                 *([arguments.kwarg] if arguments.kwarg else [])]:
                    bind(argument.arg, _UNKNOWN)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                for name in node.names:
                    bind(name, _UNKNOWN)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                bind(node.name, _UNKNOWN)
        self.bindings = {name: values[0] if len(values) == 1 else _UNKNOWN for name, values in seen.items()}
        self._handles = {name: values for name, values in seen.items() if len(values) > 1}
        self._open_is_builtin = not ("open" in seen or "open" in aliases or any(
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == "open"
            for node in ast.walk(tree)))
        self._reading: set[str] = set()                          # handles being resolved (a path read from its own handle)

    def _bind_assignment(self, target: ast.AST, value: ast.AST, bind) -> None:
        if isinstance(target, ast.Name):
            bind(target.id, value)
            return
        if isinstance(target, (ast.Tuple, ast.List)) and len(target.elts) == 2 and isinstance(value, ast.Call) \
                and _dotted(value.func, self.aliases) == "tempfile.mkstemp" \
                and all(isinstance(element, ast.Name) for element in target.elts):
            bind(target.elts[0].id, _UNKNOWN)                    # fd, path = tempfile.mkstemp()
            bind(target.elts[1].id, _created_temp())
            return
        if isinstance(target, (ast.Tuple, ast.List, ast.Starred)):
            for name in _stored_names(target):                   # other unpacking: unknown
                bind(name, _UNKNOWN)

    def _short(self, func: ast.AST) -> str:
        if isinstance(func, ast.Attribute):
            return func.attr
        if isinstance(func, ast.Name):
            return self.aliases.get(func.id, func.id).rsplit(".", 1)[-1]
        return ""

    def resolve(self, node: ast.AST | None, depth: int = 0) -> str | None:
        """The path text of an expression, or None when it cannot be known before the script runs."""
        if node is None or depth > 30:
            return None
        if isinstance(node, ast.Constant):
            return node.value if isinstance(node.value, str) else None
        if isinstance(node, ast.JoinedStr):
            parts = []
            for value in node.values:
                if isinstance(value, ast.Constant):
                    parts.append(str(value.value))
                    continue
                if not isinstance(value, ast.FormattedValue) or value.format_spec is not None:
                    return None
                part = self.resolve(value.value, depth + 1)
                if part is None:
                    return None
                parts.append(part)
            return "".join(parts)
        if isinstance(node, ast.Name):
            bound = self.bindings.get(node.id, _UNKNOWN)
            if isinstance(bound, str):
                return bound
            if isinstance(bound, tuple):                          # with ... as name
                context = bound[1]
                return _created_temp() if isinstance(context, ast.Call) and \
                    _dotted(context.func, self.aliases) == "tempfile.TemporaryDirectory" else None
            return self.resolve(bound, depth + 1) if isinstance(bound, ast.AST) else None
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.Add)):
            left, right = self.resolve(node.left, depth + 1), self.resolve(node.right, depth + 1)
            if left is None or right is None:
                return None
            return os.path.join(left, right) if isinstance(node.op, ast.Div) else left + right
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Call) \
                and _dotted(node.value.func, self.aliases) == "tempfile.mkstemp":
            index = node.slice
            return _created_temp() if isinstance(index, ast.Constant) and index.value in (1, -1) else None
        if isinstance(node, ast.Attribute):
            if node.attr == "name" and self._temp_object(node.value):
                return _created_temp()
            if node.attr == "parent":
                inner = self.resolve(node.value, depth + 1)
                return os.path.dirname(inner.rstrip("/")) if inner else None
            return None
        if isinstance(node, ast.Call):
            return self._resolve_call(node, depth)
        return None

    def _resolve_call(self, node: ast.Call, depth: int) -> str | None:
        import tempfile

        dotted = _dotted(node.func, self.aliases)
        short = self._short(node.func)
        if dotted in TEMP_PATH_FACTORIES:
            return _created_temp()
        if dotted == "tempfile.gettempdir":
            return tempfile.gettempdir()
        if dotted == "os.getcwd":
            return "."                                           # the guard resolves relative paths from the cwd
        if short in ("home", "cwd") and isinstance(node.func, ast.Attribute) \
                and self._short(node.func.value) in PATH_CONSTRUCTORS:
            return os.path.expanduser("~") if short == "home" else "."
        if node.keywords:
            return None
        args = [self.resolve(argument, depth + 1) for argument in node.args]
        if any(argument is None for argument in args):
            return None
        if short in PATH_CONSTRUCTORS or dotted in ("os.path.join", "posixpath.join", "ntpath.join"):
            return os.path.join(*args) if args else "."
        if isinstance(node.func, ast.Attribute) and short in PATH_METHODS \
                and not dotted.startswith(("os.", "posixpath.", "ntpath.")):
            receiver = self.resolve(node.func.value, depth + 1)
            if receiver is None:
                return None
            if short == "expanduser" and not args:
                return os.path.expanduser(receiver)
            if short in ("resolve", "absolute") and not args:
                return receiver
            if short == "joinpath":
                return os.path.join(receiver, *args)
            if short == "with_suffix" and len(args) == 1:
                return os.path.splitext(receiver)[0] + args[0]
            if short == "with_name" and len(args) == 1:
                return os.path.join(os.path.dirname(receiver), args[0])
            return None
        if short in ("fspath", "str", "abspath", "realpath", "normpath") and len(args) == 1:
            return args[0]
        if short == "expanduser" and len(args) == 1:
            return os.path.expanduser(args[0])
        return None

    def _temp_object(self, node: ast.AST) -> bool:
        """A NamedTemporaryFile / TemporaryDirectory object (its .name is a path the script created)."""
        if isinstance(node, ast.Name) and node.id in self._handles:
            return self._temp_handle(node.id)
        if isinstance(node, ast.Name):
            bound = self.bindings.get(node.id, _UNKNOWN)
            node = bound[1] if isinstance(bound, tuple) else bound
        return isinstance(node, ast.Call) and _dotted(node.func, self.aliases) in TEMP_OBJECT_FACTORIES

    def _temp_handle(self, name: str) -> bool:
        """
        A name bound more than once, always to the script's own temp file: `with NamedTemporaryFile(...) as f`, then
        `with open(temp_path) as f` with temp_path = f.name (2026-12-28: 5 of 6 refusals of the coding runs were this
        script deleting its own file). One binding that is anything else, or the open() of another path, and it is not.
        """
        if name in self._reading:
            return True                                          # its own path: the other bindings decide
        contexts = [value[1] if isinstance(value, tuple) else value for value in self._handles[name]]
        if not all(isinstance(context, ast.Call) for context in contexts):
            return False
        opened = [c for c in contexts if _dotted(c.func, self.aliases) not in TEMP_OBJECT_FACTORIES]
        if len(opened) == len(contexts):
            return False                                         # no temp file among them
        self._reading.add(name)
        try:
            return all(self._open_is_builtin and _dotted(c.func, self.aliases) == "open" and c.args
                       and self.resolve(c.args[0]) == _created_temp() for c in opened)
        finally:
            self._reading.discard(name)

    def is_path(self, node: ast.AST, depth: int = 0) -> bool:
        """True when an expression is a pathlib path (known or not): its .rename / .replace move files."""
        if depth > 30:
            return False
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) or isinstance(func, ast.Attribute) and func.attr in PATH_CONSTRUCTORS:
                return self._short(func) in PATH_CONSTRUCTORS
            if isinstance(func, ast.Attribute) and func.attr in ("home", "cwd"):
                return self._short(func.value) in PATH_CONSTRUCTORS
            return isinstance(func, ast.Attribute) and func.attr in PATH_METHODS and self.is_path(func.value, depth + 1)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return self.is_path(node.left, depth + 1)
        if isinstance(node, ast.Attribute) and node.attr == "parent":
            return self.is_path(node.value, depth + 1)
        if isinstance(node, ast.Name):
            bound = self.bindings.get(node.id, _UNKNOWN)
            return bound is _PATH_LIKE or isinstance(bound, ast.AST) and self.is_path(bound, depth + 1)
        return False


def _python_unknown(kind: str, node: ast.Call, recursive: bool = False) -> Candidate:
    """A delete / overwrite whose path is computed while the script runs: confirmed (fail closed)."""
    return Candidate(kind, Invocation([]), recursive=recursive,
                     data={"unknown_targets": True, "text": ast.unparse(node)[:200]})


def python_candidates(code: str, script_argv: list[str] | None = None) -> list[Candidate]:
    """Candidates of a Python script; script_argv = its sys.argv when known (python -c CODE with literal arguments)."""
    from engine.security.guards.destructive_rules import shell_candidates  # detect() reads Python code here: imported late
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return []
    except (RecursionError, MemoryError):                       # nested too deep to analyse: asked
        return [Candidate("unknown", Invocation([]), data={"text": code[:200]})]
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                aliases[alias.asname or alias.name.split(".")[0]] = alias.name if alias.asname else alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    values = PythonValues(tree, aliases)
    text_of = values.resolve
    found: list[Candidate] = []
    database = None
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _dotted(node.func, aliases) in ("sqlite3.connect", "duckdb.connect"):
            database = text_of(node.args[0]) if node.args else None
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _dotted(node.func, aliases)
        method = node.func.attr if isinstance(node.func, ast.Attribute) else ""
        first = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg in ("args", "cmd")), None)
        if name in SUBPROCESS_FUNCTIONS:
            shell = name in SHELL_STRING_FUNCTIONS or any(
                k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value for k in node.keywords)
            if name in VARIADIC_ARGV:
                program, rest = VARIADIC_ARGV[name]
                if len(node.args) > program:
                    found.extend(_argv_candidates([text_of(a) or "$X" for a in [node.args[program],
                                                                               *node.args[rest:]]]))
                continue
            if name in ARGV_POSITION:
                position = ARGV_POSITION[name]
                first = node.args[position] if len(node.args) > position else None
            # A command string: its known value, else the constant parts with $X for the computed ones
            text = text_of(first)
            if text is None:
                text = _literal_text(first)
            if text is not None:
                from_shell = shell_candidates(text) if shell else _argv_candidates(shlex_split(text))
                for candidate in from_shell:
                    candidate.variables = None           # $X here is a Python value, not a variable of the line
                found.extend(from_shell)
            elif isinstance(first, ast.Name) and isinstance(values.bindings.get(first.id), (ast.List, ast.Tuple)):
                argv = [text_of(element) or "$X" for element in values.bindings[first.id].elts]
                found.extend(_argv_candidates(argv) if argv else [])
            elif isinstance(first, (ast.List, ast.Tuple)):
                argv = [text_of(element) or "$X" for element in first.elts]
                if argv:
                    found.extend(_argv_candidates(argv))
            elif not shell and (argv := _argv_slice(first, aliases, script_argv)) is not None:
                found.extend(_argv_candidates(argv) if argv else [])
            elif first is not None:
                # a command computed while the script runs ('rm -rf ' + input(), ' '.join(...), '...'.split()):
                # asked, fail closed (review 2026-10-29)
                found.append(Candidate("unknown", Invocation([]), data={"text": ast.unparse(first)[:200]}))
            continue
        if name in ("shutil.rmtree", "os.removedirs"):
            target = text_of(first)
            found.append(Candidate("delete", Invocation(["rm", "-r", target]), targets=[target], recursive=True)
                         if target is not None else _python_unknown("delete", node, recursive=True))
            continue
        # p.unlink() / p.rmdir() on any receiver (os.* and shutil.* are matched by name above and below)
        path_call = isinstance(node.func, ast.Attribute) and name.split(".")[0] not in ("os", "shutil", "send2trash")
        if name in ("os.remove", "os.unlink") or (path_call and method == "unlink"):
            target = text_of(first) if name in ("os.remove", "os.unlink") else text_of(node.func.value)
            found.append(Candidate("delete", Invocation(["rm", target]), targets=[target])
                         if target is not None else _python_unknown("delete", node))
            continue
        trash_names = ("send2trash.send2trash", "send2trash")
        if name in ("os.rmdir", *trash_names) or (path_call and method == "rmdir"):
            target = text_of(first) if name in ("os.rmdir", *trash_names) else text_of(node.func.value)
            trash = name in trash_names
            found.append(Candidate("delete", Invocation(["rm", "-r" if trash else "-d", target]), targets=[target],
                                   recursive=trash, data={"rmdir": not trash})
                         if target is not None else _python_unknown("delete", node, recursive=trash))
            continue
        module_move = name in ("shutil.move", "os.rename", "os.replace", "os.renames")
        if module_move or (path_call and method in ("rename", "replace") and values.is_path(node.func.value)):
            if module_move:
                source_node = first
                second = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords
                                                                       if k.arg in ("dst",)), None)
            else:
                source_node, second = node.func.value, first
            source, destination = text_of(source_node), text_of(second)
            if destination is None:
                found.append(_python_unknown("overwrite", node))
                continue
            found.append(Candidate("overwrite", Invocation(["mv", source or "$X", destination]), targets=[destination],
                                   data={"sources": [source] if source is not None else [], "into": name == "shutil.move",
                                         "move": True, "no_clobber": False, "unknown_sources": source is None}))
            continue
        if name == "os.kill" and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, int):
            found.append(Candidate("kill", Invocation(["kill", str(node.args[0].value)]), targets=[str(node.args[0].value)]))
            continue
        if isinstance(node.func, ast.Attribute) and node.func.attr in SQL_METHODS:
            text = text_of(first) or _literal_text(first)
            statements = _sql_statements(text) if text else []
            if statements:
                found.append(Candidate("sql", Invocation([]), data={"statements": statements, "database": database,
                                                                    "client": "python", "text": statements[0]}))
        elif isinstance(node.func, ast.Attribute) and node.func.attr in ("drop", "drop_all", "drop_collection",
                                                                          "drop_database") and \
                _dotted(node.func, aliases).split(".")[0] not in ("df", "pd", "frame", "data"):
            if node.func.attr != "drop" or not node.args and not node.keywords:
                found.append(Candidate("sql", Invocation([]), data={"statements": [ast.unparse(node)[:200]],
                                                                    "database": database, "client": "python",
                                                                    "text": ast.unparse(node)[:200]}))
    for candidate in found:
        candidate.data["python"] = True                  # a script's computed targets are confirmed (fail closed)
    return found


def shlex_split(text: str) -> list[str]:
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()
