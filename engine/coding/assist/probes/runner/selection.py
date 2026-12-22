"""Constants and options of the probes, and the selection of the changed functions worth probing."""

from __future__ import annotations

import ast
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

from engine.coding.assist.probes import inputs
from engine.coding.assist.probes.complexity import DEFAULT_FLAG_EXPONENT, DEFAULT_MAX_S, DEFAULT_TARGET_N

logger = logging.getLogger("engine.coding.assist.probes.runner")

Executor = Callable[[list[str], Path, float, dict[str, str]], Awaitable[tuple[int, str]]]

HERE = Path(__file__).resolve().parent.parent        # the probes package (runner/ is a sub-package)
PROBE_SCRIPT = HERE / "probe_script.py"
PROBE_FOLDER = "probes"
KEEP_RUNS = 3
PROCESS_MARGIN_S = 15.0                  # interpreter start-up, imports and result writing beyond the budget
EDGE, COMPLEXITY, DIFFERENTIAL = "edge", "complexity", "differential"
ALL_MODES = (EDGE, COMPLEXITY, DIFFERENTIAL)
FUNCTION, STATIC, CLASS = "function", "staticmethod", "classmethod"
PREVIOUS_TEXT = {"new": "differential: new function (no previous version)",
                 "signature": "differential: parameters changed (not compared)"}

SIDE_EFFECT_CALLS = {"open", "input", "exec", "eval", "exit", "quit", "breakpoint", "print_to_file",
                     "os.remove", "os.unlink", "os.rmdir", "os.removedirs", "os.mkdir", "os.makedirs", "os.rename",
                     "os.renames", "os.replace", "os.system", "os.popen", "os.kill", "os.killpg", "os.chmod",
                     "os.chown", "os.chdir", "os.fork", "os.spawnl", "os.execv", "os.execvp", "os._exit",
                     "os.truncate", "os.symlink", "os.link", "os.startfile", "os.write",
                     "time.sleep", "asyncio.sleep", "sys.exit", "sqlite3.connect", "threading.Thread",
                     "multiprocessing.Process", "tempfile.mkstemp", "tempfile.mkdtemp", "io.open", "codecs.open"}
SIDE_EFFECT_MODULES = {"shutil", "subprocess", "socket", "requests", "urllib", "urllib3", "httpx", "aiohttp", "http",
                       "smtplib", "ftplib", "webbrowser", "signal", "pexpect", "paramiko", "boto3", "pyautogui",
                       "ctypes", "winreg"}
SIDE_EFFECT_METHODS = {"write", "writelines", "write_text", "write_bytes", "unlink", "mkdir", "rmdir", "touch",
                       "rename", "replace_file", "send", "sendall", "sendto", "connect", "urlopen", "post", "put",
                       "patch", "sleep", "commit", "executemany", "truncate", "chmod", "symlink_to", "kill",
                       "terminate", "spawn"}
INSTANCE_ONLY = {"property", "setter", "getter", "deleter", "cached_property", "abstractmethod", "overload"}


# --------------------------------------------------------------------------- #
# Options
# --------------------------------------------------------------------------- #

@dataclass
class ProbeOptions:
    budget_s: float = 40.0
    max_functions: int = 8
    max_inputs: int = inputs.DEFAULT_MAX_CASES
    call_timeout_s: float = 2.0
    sizes: tuple[int, ...] = (256, 512, 1024, 2048, 4096)
    repeats: int = 3
    complexity_cap_s: float = 1.0
    target_n: int = DEFAULT_TARGET_N
    max_extrapolated_s: float = DEFAULT_MAX_S
    flag_exponent: float = DEFAULT_FLAG_EXPONENT
    repr_chars: int = 120
    note_chars: int = 1500
    # RSN-7 (engine/agents/reasoning/edge_probes.py, reasoning.edge_probes): more edge cases from the problem's
    # structure, (signature, function) -> [inputs.Case]; None = the cases of the types alone (as always)
    extra_cases: Callable[[inputs.Signature, str], list[inputs.Case]] | None = None
    # agent.kept_behaviour_check (probes/kept_behaviour.py): list-of-dict parameters also get records built from the
    # keys the module reads, with colliding fields (probes/records.py); False = the cases of the types alone
    record_inputs: bool = False

    @classmethod
    def from_settings(cls, agent) -> "ProbeOptions":
        """agent.probe_* settings (defaults when missing or invalid)."""
        options = cls()
        names = {"probe_budget_s": ("budget_s", float), "probe_max_functions": ("max_functions", int),
                 "probe_max_inputs": ("max_inputs", int), "probe_call_timeout_s": ("call_timeout_s", float),
                 "probe_complexity_cap_s": ("complexity_cap_s", float), "probe_target_n": ("target_n", int),
                 "probe_max_extrapolated_s": ("max_extrapolated_s", float), "probe_note_chars": ("note_chars", int)}
        for setting, (attribute, cast) in names.items():
            try:
                value = cast(getattr(agent, setting, None) or getattr(options, attribute))
                if value > 0:
                    setattr(options, attribute, value)
            except (TypeError, ValueError):
                continue
        sizes = getattr(agent, "probe_complexity_sizes", None)
        try:
            if sizes:
                options.sizes = tuple(sorted({int(n) for n in sizes if int(n) > 0}))[:8] or options.sizes
        except (TypeError, ValueError):
            pass
        return options


# --------------------------------------------------------------------------- #
# Selection of the changed functions
# --------------------------------------------------------------------------- #

@dataclass
class ProbeTarget:
    file: Path
    rel: str                             # relative to the root (display and the old copy's path)
    qualname: str                        # "dedupe", "Parser.parse"
    kind: str                            # function | staticmethod | classmethod
    node: ast.FunctionDef | ast.AsyncFunctionDef
    signature: inputs.Signature
    old_text: str | None = None          # the file before the turn (None: no previous version)
    old_node: ast.AST | None = None      # the function before the turn (None: new function)
    module: str = ""                     # dotted name ("" = load from the file)
    note: str = ""                       # e.g. "seems to do I/O" when probed on explicit request

    @property
    def id(self) -> str:
        return f"{self.rel}:{self.qualname}"

    @property
    def differential(self) -> bool:
        """The old version exists with the same parameters (otherwise inputs would not fit it)."""
        if self.old_node is None or self.old_text is None:
            return False
        bound = self.kind == CLASS
        old = inputs.signature_from_ast(self.old_node, bound_first=bound)  # type: ignore[arg-type]
        return old.key() == self.signature.key()


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    if isinstance(node, ast.Call):
        return _dotted(node.func)
    return ""


def side_effect(node: ast.AST) -> str:
    """The first call that suggests I/O, processes, network or sleeping ("" = none found). Heuristic."""
    for child in ast.walk(node):
        if isinstance(child, (ast.Global, ast.Nonlocal)):
            return f"`{'global' if isinstance(child, ast.Global) else 'nonlocal'}` state"
        if not isinstance(child, ast.Call):
            continue
        name = _dotted(child.func)
        head = name.split(".", 1)[0]
        method = name.rsplit(".", 1)[-1] if "." in name else ""
        if name in SIDE_EFFECT_CALLS or head in SIDE_EFFECT_MODULES or method in SIDE_EFFECT_METHODS:
            return f"calls `{name}`"
    return ""


def module_runs_code(tree: ast.Module) -> bool:
    """Top-level statements that do work at import (a script without a main guard): calls, loops, with."""
    for statement in tree.body:
        if isinstance(statement, ast.Expr) and isinstance(statement.value, (ast.Call, ast.Await)):
            return True
        if isinstance(statement, (ast.For, ast.While, ast.With, ast.AsyncFor, ast.AsyncWith)):
            return True
        if isinstance(statement, (ast.Assign, ast.AnnAssign)) and statement.value is not None and side_effect(statement):
            return True
    return False


def _decorators(node: ast.AST) -> set[str]:
    return {_dotted(d).rsplit(".", 1)[-1] for d in getattr(node, "decorator_list", [])}


def _functions(tree: ast.Module) -> list[tuple[str, ast.AST, str, str]]:
    """(qualname, node, kind, skip reason) of module functions and methods (nested functions are not listed)."""
    found: list[tuple[str, ast.AST, str, str]] = []

    def walk(body: list[ast.stmt], prefix: str, in_class: bool) -> None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualname, kind, reason = prefix + node.name, FUNCTION, ""
                decorators = _decorators(node)
                if in_class:
                    if "staticmethod" in decorators:
                        kind = STATIC
                    elif "classmethod" in decorators:
                        kind = CLASS
                    elif decorators & INSTANCE_ONLY:
                        reason = "property / abstract method"
                    else:
                        reason = "needs an instance (instance method)"
                elif "overload" in decorators:
                    reason = "typing overload"
                found.append((qualname, node, kind, reason))
            elif isinstance(node, ast.ClassDef):
                walk(node.body, f"{prefix}{node.name}.", True)
    walk(tree.body, "", False)
    return found


def changed_functions(old_text: str | None, new_text: str) -> list[tuple[str, ast.AST, str, str, ast.AST | None, bool]]:
    """
    (qualname, node, kind, skip reason, old node, changed) for every function of the new text. changed: new, or
    its AST (body, signature, decorators; positions ignored) differs from the old one. Unparsable old text: all
    changed, no old nodes.
    """
    tree = ast.parse(new_text)
    old: dict[str, ast.AST] = {}
    if old_text is not None:
        try:
            old = {name: node for name, node, _, _ in _functions(ast.parse(old_text))}
        except SyntaxError:
            old = {}
    result = []
    for qualname, node, kind, reason in _functions(tree):
        before = old.get(qualname)
        changed = before is None or ast.dump(before) != ast.dump(node)
        result.append((qualname, node, kind, reason, before, changed))
    return result


def module_name(root: Path, file: Path) -> str:
    """Dotted import name of a project file ("" when a part is not an identifier)."""
    try:
        parts = list(file.relative_to(root).with_suffix("").parts)
    except ValueError:
        return ""
    if parts and parts[0] == "src" and (root / "src").is_dir():
        parts = parts[1:]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts or not all(part.isidentifier() for part in parts):
        return ""
    return ".".join(parts)


def select_targets(root: Path, changes: list[tuple[Path, str | None]], *, max_functions: int = 8,
                   only: str = "", allow_side_effects: bool = False) -> tuple[list[ProbeTarget], list[str]]:
    """
    (targets, skipped "id: reason") among the changed files. only: probe exactly this qualname (the tool), even
    when unchanged; side effects are then allowed with a note (the sandbox keeps the project read-only).
    """
    from engine.coding.verification.impact import is_test_file

    root = root.resolve()
    chosen: list[ProbeTarget] = []
    skipped: list[str] = []
    for path, old_text in changes:
        file = Path(path).resolve()
        if file.suffix != ".py" or not file.is_file():
            continue
        try:
            rel = file.relative_to(root).as_posix()
        except ValueError:
            continue
        if is_test_file(rel) and not only:
            continue
        try:
            new_text = file.read_text(encoding="utf-8", errors="replace")
            functions = changed_functions(old_text, new_text)
            runs_code = module_runs_code(ast.parse(new_text))
        except (OSError, SyntaxError, ValueError) as exc:
            skipped.append(f"{rel}: not parsable ({type(exc).__name__})")
            continue
        for qualname, node, kind, reason, before, changed in functions:
            if only and qualname != only:
                continue
            if not only and not changed:
                continue
            target_id = f"{rel}:{qualname}"
            reason = reason or _skip_reason(qualname, node, kind, runs_code, allow_side_effects or bool(only))
            if reason:
                skipped.append(f"{target_id}: {reason}")
                continue
            signature = inputs.signature_from_ast(node, bound_first=kind == CLASS)  # type: ignore[arg-type]
            if signature.skip_reason:
                skipped.append(f"{target_id}: {signature.skip_reason}")
                continue
            effect = side_effect(node)
            chosen.append(ProbeTarget(file, rel, qualname, kind, node, signature, old_text, before,  # type: ignore[arg-type]
                                      module_name(root, file),
                                      f"seems to do I/O ({effect}): results reflect the sandbox (read-only project, "
                                      f"no network)" if effect else ""))
    if only and not chosen and not skipped:
        skipped.append(f"{only}: function not found (module-level functions, static and class methods only)")
    chosen.sort(key=lambda t: t.qualname.rsplit(".", 1)[-1].startswith("_"))         # stable: public first
    for extra in chosen[max_functions:]:
        skipped.append(f"{extra.id}: cap of {max_functions} functions per run")
    return chosen[:max_functions], skipped


def _skip_reason(qualname: str, node: ast.AST, kind: str, runs_code: bool, allow_side_effects: bool) -> str:
    name = qualname.rsplit(".", 1)[-1]
    if name.startswith("__") and name.endswith("__"):
        return "dunder method"
    if name.startswith("test"):
        return "test function"
    if runs_code:
        return "its module runs code at import (no main guard)"
    if not allow_side_effects:
        effect = side_effect(node)
        if effect:
            return f"side effects ({effect})"
    return ""
