"""
Verification kit of the engine restructure (I205): proves a move / split step changed no behaviour.

    python scripts/dev/restructure/verify.py all       [--lock FILE] [--base REV] [--snapshot-before FILE]
    python scripts/dev/restructure/verify.py compile                       # every .py byte-compiles
    python scripts/dev/restructure/verify.py imports                       # every engine module imports (fresh
                                                                           #   interpreter per top-level package)
    python scripts/dev/restructure/verify.py dups                          # AST: a name defined twice in one scope
    python scripts/dev/restructure/verify.py defs      --base REV          # every function / class of REV still
                                                                           #   exists with as many statements
    python scripts/dev/restructure/verify.py ruff                          # the project's ruff gate
    python scripts/dev/restructure/verify.py node      --base REV          # node --check on the JS touched since REV
    python scripts/dev/restructure/verify.py snapshot  --out FILE          # model-facing texts (see below)
    python scripts/dev/restructure/verify.py snapshot-compare BEFORE AFTER --lock FILE
    python scripts/dev/restructure/verify.py tests     [--lock FILE]       # the fast pytest subset, one at a time

The snapshot is what a model sees, collected by importing every engine module: every Tool subclass's schema (name,
description, input_schema), every domain agent's declaration and role prompt, the built-in specialists, the
orchestrator prompt for a conversation and for a coding turn, and every module-level string / tuple of strings
(keyed by module, renamed through the lock). Before and after must be identical except where a string names a
module path (reported, to be read by a person). The stable prompt bytes are also covered by the existing
byte-identity tests in the fast subset.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PYTHON = os.environ.get("CARLEGID_PY", str(Path.home() / "miniforge3/envs/chatbot_llm/bin/python"))
SKIP_IMPORT = ("engine/sandbox/helpers/", "engine/agent_helpers/")      # scripts run inside the sandbox

FAST_TESTS = [   # OLD paths; renamed through the lock
    "tests/test_i18n.py", "tests/test_tool_policies.py", "tests/test_network_route_inventory.py",
    "tests/test_framework_domain_agents.py", "tests/test_domain_routing_corpus.py",
    "tests/test_delegation_I183_I190.py", "tests/test_delegation_waiting_question.py",
    "tests/test_agent_eval_I174.py", "tests/test_prefix_stability.py", "tests/test_turn_prefix_extension.py",
    "tests/test_layers_i128_chat_notes.py", "tests/test_framework_i139_on_demand.py",
]
STRUCTURE_TEST = "tests/test_structure.py"


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def py_files(prefixes=("engine", "tests", "scripts", "integrations")) -> list[str]:
    return [path for path in git("ls-files", "*.py").splitlines() if path.startswith(prefixes)]


def read_lock(path: str) -> dict[str, str | None]:
    mapping: dict[str, str | None] = {}
    if path and Path(path).exists():
        for line in Path(path).read_text().splitlines():
            if line and not line.startswith("#"):
                old, new = line.split("\t")
                mapping[old] = None if new == "-" else new
    return mapping


# ----------------------------------------------------------------------------------------------------------------

def check_compile(_args) -> int:
    failures = 0
    for path in py_files():
        try:
            compile(Path(path).read_text(encoding="utf-8"), path, "exec")
        except SyntaxError as exc:
            print(f"SYNTAX {path}:{exc.lineno}: {exc.msg}")
            failures += 1
    print(f"compile: {len(py_files())} files, {failures} failure(s)")
    return 1 if failures else 0


IMPORT_SCRIPT = r"""
import importlib, sys, traceback
failed = 0
for name in sys.argv[1:]:
    try:
        importlib.import_module(name)
    except BaseException as exc:          # report every failure, keep going
        missing = getattr(exc, "name", "") or ""
        if isinstance(exc, ModuleNotFoundError) and missing and not missing.startswith("engine"):
            print(f"OPTIONAL {name}: needs {missing} (not installed here)")
            continue
        failed += 1
        print(f"IMPORT {name}: {type(exc).__name__}: {exc}".splitlines()[0])
sys.exit(1 if failed else 0)
"""


def engine_modules() -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for path in py_files(("engine",)):
        if path.startswith(SKIP_IMPORT):
            continue
        dotted = path[:-3].replace("/", ".")
        dotted = dotted[: -len(".__init__")] if dotted.endswith(".__init__") else dotted
        top = dotted.split(".")[1] if dotted.count(".") else dotted
        groups.setdefault(top, []).append(dotted)
    return groups


def check_imports(_args) -> int:
    failures = 0
    for top, modules in sorted(engine_modules().items()):
        completed = subprocess.run([PYTHON, "-c", IMPORT_SCRIPT, *sorted(modules)], capture_output=True, text=True,
                                   env={**os.environ, "PYTHONPATH": os.getcwd()})
        if completed.stdout.strip():
            print(completed.stdout.strip())
        if completed.returncode:
            failures += 1
            print(completed.stderr.strip()[-800:])
    total = sum(len(modules) for modules in engine_modules().values())
    print(f"imports: {total} modules, {failures} package group(s) with failures")
    return 1 if failures else 0


def _duplicates(tree: ast.AST) -> list[tuple[int, str]]:
    found = []

    def scope(body: list[ast.stmt], prefix: str) -> None:
        seen: dict[str, int] = {}
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                decorators = {ast.unparse(d) for d in getattr(node, "decorator_list", [])}
                if any(d.endswith((".setter", ".deleter", "overload", ".register")) or "overload" in d
                       for d in decorators):
                    continue
                if node.name in seen:
                    found.append((node.lineno, prefix + node.name))
                seen[node.name] = node.lineno
                if isinstance(node, ast.ClassDef):
                    scope(node.body, prefix + node.name + ".")

    scope(tree.body, "")
    return found


def check_dups(_args) -> int:
    count = 0
    for path in py_files():
        try:
            tree = ast.parse(Path(path).read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for line, name in _duplicates(tree):
            print(f"DUPLICATE {path}:{line}: {name}")
            count += 1
    print(f"dups: {count} duplicate definition(s)")
    return 1 if count else 0


SPLIT_PARTS: set[str] = set()      # module names of split packages: `alias.<part>` is a repointed patch site


def _size(node: ast.AST) -> int:
    """AST nodes of a definition, without import statements and `__file__` anchors (both rewritten on purpose)."""
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return 0
    if isinstance(node, ast.Attribute) and node.attr in SPLIT_PARTS and isinstance(node.value, ast.Name):
        return _size(node.value)
    if isinstance(node, ast.stmt) and any(isinstance(n, ast.Name) and n.id == "__file__" for n in ast.walk(node)):
        return 0
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and any(
            isinstance(n, ast.Constant) and n.value in ("engine", "tests") for n in ast.walk(node)):
        return 1                                     # ROOT / "engine" / ... joins: rewritten on purpose
    return 1 + sum(_size(child) for child in ast.iter_child_nodes(node))


def _definitions(source: str) -> dict[str, int]:
    found: dict[str, int] = {}

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + child.name
                found[name] = _size(child)
                walk(child, name + ".")

    walk(ast.parse(source), "")
    return found


def check_defs(args) -> int:
    """Every function / class of the base revision exists in its new file with the same AST size (split steps:
    in one of the files the lock maps it to, see `--split`)."""
    lock = read_lock(args.lock)
    sys.path.insert(0, str(HERE))
    import fixups
    import splits
    touched = {(lock.get(path) or path, name) for path, name in fixups.TOUCHED}
    for module_path in [spec.module for spec in splits.SPLITS.values()] + list(splits.TOOL_SPLITS):
        package = Path(module_path[:-3])
        if package.is_dir():
            SPLIT_PARTS.update(path.stem for path in package.glob("*.py") if path.stem != "__init__")
    problems = 0
    checked = 0
    for old in git("ls-tree", "-r", "--name-only", args.base).splitlines():
        if not old.endswith(".py") or not old.startswith(("engine", "tests")):
            continue
        new = lock.get(old, old)
        if new is None or not Path(new).exists():
            continue
        before = _definitions(git("show", f"{args.base}:{old}"))
        try:
            after = _definitions(Path(new).read_text(encoding="utf-8"))
        except SyntaxError:
            print(f"SYNTAX {new}")
            problems += 1
            continue
        checked += 1
        for name, size in before.items():
            if name not in after:
                print(f"LOST {old} -> {new}: {name}")
                problems += 1
            elif after[name] != size and (new, name) in touched:
                print(f"changed by a fixup (expected) {new}: {name}")
            elif after[name] != size:
                # imports rewritten inside a function change no node count; anything else is reported
                print(f"CHANGED {new}: {name} ({size} -> {after[name]} AST nodes)")
                problems += 1
    print(f"defs: {checked} files compared with {args.base}, {problems} problem(s)")
    return 1 if problems else 0


def _literals(source: str) -> dict[str, int]:
    """String literals of a module that are not docstrings (docstrings may name moved paths freely)."""
    tree = ast.parse(source)
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body and \
                isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
            docs.add(id(node.body[0].value))
    found: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            found[node.value] = found.get(node.value, 0) + 1
    return found


def check_strings(args) -> int:
    """Every non-docstring string literal of engine/ that the rewrite changed, for a person to read: a string that
    reaches a model (tool description, prompt, playbook) must not change (add it to move_map.PROTECTED)."""
    lock = read_lock(args.lock)
    new_to_old = {new: old for old, new in lock.items() if new}
    count = 0
    for path in py_files(("engine",)):
        old_path = new_to_old.get(path, path)
        try:
            old = git("show", f"{args.base}:{old_path}")
        except subprocess.CalledProcessError:
            continue
        new = Path(path).read_text(encoding="utf-8")
        if old == new:
            continue
        before, after = _literals(old), _literals(new)
        gone = {k: v for k, v in before.items() if after.get(k, 0) < v}
        added = {k: v for k, v in after.items() if before.get(k, 0) < v}
        if gone or added:
            print(f"== {path}")
            for text in gone:
                print(f"  - {text[:200]!r}")
            for text in added:
                print(f"  + {text[:200]!r}")
            count += 1
    print(f"strings: {count} file(s) with changed string literals (read them: model-facing text must not change)")
    return 0


def check_ruff(_args) -> int:
    completed = subprocess.run([PYTHON, "-m", "ruff", "check", "engine", "scripts", "tests"], capture_output=True,
                               text=True)
    print(completed.stdout.strip()[-3000:] or "ruff: clean")
    return completed.returncode


def check_node(args) -> int:
    changed = [path for path in git("diff", "--name-only", args.base, "--", "*.js").splitlines()
               if Path(path).exists() and "vendor" not in path]
    failures = 0
    for path in changed:
        completed = subprocess.run(["node", "--check", path], capture_output=True, text=True)
        if completed.returncode:
            failures += 1
            print(f"NODE {path}: {completed.stderr.strip()[:300]}")
    print(f"node --check: {len(changed)} changed JS files, {failures} failure(s)")
    return 1 if failures else 0


# ----------------------------------------------------------------------------------------------------------------
# snapshot of the model-facing texts

SNAPSHOT_SCRIPT = r"""
import importlib, json, re, sys
from pathlib import Path
modules = sys.argv[2:]
out = {"strings": {}, "tools": {}, "agents": {}, "prompts": {}, "errors": []}
loaded = []
for name in modules:
    try:
        loaded.append(importlib.import_module(name))
    except BaseException as exc:
        out["errors"].append(f"{name}: {type(exc).__name__}")
def plain(value):
    # JSON of what is not JSON: functions and classes by name (never by address), the rest by str()
    if callable(value) and hasattr(value, "__qualname__"):
        return f"<{value.__qualname__}>"
    return re.sub(r" at 0x[0-9a-f]+", "", str(value))
for module in loaded:
    names = dict(vars(module))
    names.update({key: getattr(module, key) for key in getattr(module, "_PATCHED", {})})   # split facades
    for key, value in names.items():
        if key.startswith("__"):
            continue
        if isinstance(value, str):
            out["strings"][f"{module.__name__}:{key}"] = value
        elif isinstance(value, (tuple, list, frozenset, set)) and value and all(isinstance(v, str) for v in value):
            out["strings"][f"{module.__name__}:{key}"] = json.dumps(sorted(value) if isinstance(value, (set, frozenset)) else list(value))
try:
    from engine.tools.framework import base as tool_base
except ImportError:
    from engine.tools import base as tool_base
seen = set()
def walk(cls):
    for sub in cls.__subclasses__():
        if sub in seen:
            continue
        seen.add(sub)
        name = getattr(sub, "name", None)
        if isinstance(name, str) and name:
            try:
                tool = sub.__new__(sub)
                schema = {"description": getattr(sub, "description", None), "input_schema": getattr(sub, "input_schema", None)}
                if not isinstance(schema["description"], str):
                    schema["description"] = repr(type(schema["description"]))
                out["tools"][f"{name}|{sub.__qualname__}"] = json.dumps(schema, sort_keys=True, default=plain)
            except Exception as exc:
                out["errors"].append(f"tool {sub.__qualname__}: {exc}")
        walk(sub)
walk(tool_base.Tool)
try:
    from engine.core.settings import get_settings
    settings = get_settings()
    reg = importlib.import_module(sys.argv[1])
    for agent in reg.all_agents():
        fields = {k: v for k, v in vars(agent).items() if k not in ("playbook", "agent_tools", "dependencies", "online", "main_tools")}
        out["agents"][agent.name] = {"fields": json.dumps(fields, sort_keys=True, default=plain),
                                     "role_prompt": reg.role_prompt(agent, settings),
                                     "playbook": reg.playbook_text(agent),
                                     "agent_tools": sorted(getattr(t, "name", repr(t)) for t in (agent.agent_tools or ()))}
except Exception as exc:
    out["errors"].append(f"agents: {type(exc).__name__}: {exc}")
try:
    prompts = None
    for candidate in ("engine.agents.prompts.prompts", "engine.agents.prompts"):
        try:
            prompts = importlib.import_module(candidate)
            if hasattr(prompts, "build_orchestrator_prompt"):
                break
        except ImportError:
            continue
    for label, kwargs in (("conversation", {}), ("coding", {"coding_task": True, "project_root": Path("/tmp/project")})):
        ctx = prompts.PromptContext(model_name="qwen3:4b", model_has_vision=False, model_has_tools=True,
                                    workspace=Path("/tmp/workspace"), computer_access=True, **kwargs)
        parts = prompts.build_orchestrator_prompt(ctx)
        out["prompts"][label] = json.dumps(parts.__dict__ if hasattr(parts, "__dict__") else str(parts), default=plain, sort_keys=True)
except Exception as exc:
    out["errors"].append(f"prompts: {type(exc).__name__}: {exc}")
import os
print(json.dumps(out).replace(json.dumps(os.getcwd())[1:-1], "<ROOT>"))   # the checkout folder is not content
"""


def snapshot(args) -> int:
    modules = sorted(m for group in engine_modules().values() for m in group)
    registry = "engine.domains.framework.registry" if Path("engine/domains/framework/registry.py").exists() \
        else "engine.agents.domain.registry"
    completed = subprocess.run([PYTHON, "-c", SNAPSHOT_SCRIPT, registry, *modules], capture_output=True, text=True,
                               env={**os.environ, "PYTHONPATH": os.getcwd()})
    if completed.returncode:
        print(completed.stderr[-3000:])
        return 1
    data = json.loads(completed.stdout.strip().splitlines()[-1])
    Path(args.out).write_text(json.dumps(data, indent=0, sort_keys=True))
    print(f"snapshot: {len(data['strings'])} strings, {len(data['tools'])} tools, {len(data['agents'])} agents, "
          f"{len(data['prompts'])} prompts, {len(data['errors'])} import errors -> {args.out}")
    return 0


def _module_map(lock: dict[str, str | None]) -> dict[str, str]:
    modules = {}
    for old, new in lock.items():
        if new and old.endswith(".py") and new.endswith(".py"):
            def dotted(path: str) -> str:
                value = path[:-3].replace("/", ".")
                return value[: -len(".__init__")] if value.endswith(".__init__") else value
            modules[dotted(old)] = dotted(new)
    return modules


def snapshot_compare(args) -> int:
    before = json.loads(Path(args.before).read_text())
    after = json.loads(Path(args.after).read_text())
    modules = _module_map(read_lock(args.lock))
    problems = 0
    renamed = {}
    for key, value in before["strings"].items():
        module, _, name = key.partition(":")
        renamed[f"{modules.get(module, module)}:{name}"] = value
    for key in sorted(renamed):                          # new modules (split parts) add keys: not a difference
        old, new = renamed.get(key), after["strings"].get(key)
        if old != new and isinstance(old, str) and isinstance(new, str) and \
                _modules_renamed(old, modules) == new and _is_module_list(new):
            print(f"renamed module list (expected) {key}")
        elif old != new and _is_module_list(str(new)) and isinstance(old, str) and \
                sorted(json.loads(_modules_renamed(old, modules))) == sorted(json.loads(new)):
            print(f"renamed module list, re-sorted (expected) {key}")
        elif old != new:
            problems += 1
            print(f"STRING {key}:\n   before: {str(old)[:300]!r}\n   after:  {str(new)[:300]!r}")
    def same(old, new) -> bool:              # the clock line of the prompt is the only part allowed to move
        clock = re.compile(r"Now: [^\\\n]*")
        return clock.sub("Now: -", json.dumps(old)) == clock.sub("Now: -", json.dumps(new))

    for section in ("tools", "agents", "prompts"):
        for key in sorted(set(before[section]) | set(after[section])):
            if not same(before[section].get(key), after[section].get(key)):
                problems += 1
                print(f"{section.upper()} {key} differs")
    print(f"errors before: {len(before['errors'])}, after: {len(after['errors'])}")
    for error in sorted(set(after["errors"]) - {_rename_error(e, modules) for e in before["errors"]}):
        print("NEW IMPORT ERROR", error)
        problems += 1
    print(f"snapshot-compare: {len(after['tools'])} tools, {len(after['agents'])} agents, {len(after['strings'])} "
          f"strings, {problems} difference(s)")
    return 1 if problems else 0


def _is_module_list(value: str) -> bool:
    try:
        items = json.loads(value)
    except ValueError:
        return False
    return isinstance(items, list) and all(isinstance(i, str) and re.fullmatch(r"engine(\.\w+)+", i) for i in items)


def _modules_renamed(value: str, modules: dict[str, str]) -> str:
    def rename(match: re.Match) -> str:
        parts = match.group(0).split(".")
        for end in range(len(parts), 1, -1):
            prefix = ".".join(parts[:end])
            if prefix in modules:
                return ".".join([modules[prefix], *parts[end:]])
        return match.group(0)
    return re.sub(r"engine(?:\.\w+)+", rename, value)


def _rename_error(error: str, modules: dict[str, str]) -> str:
    module, _, rest = error.partition(":")
    return f"{modules.get(module, module)}:{rest}"


def run_tests(args) -> int:
    lock = read_lock(args.lock)
    files = [lock.get(path) or path for path in FAST_TESTS]
    if Path(STRUCTURE_TEST).exists():
        files.insert(0, STRUCTURE_TEST)
    failures = 0
    for path in files:
        if not Path(path).exists():
            print(f"MISSING TEST FILE {path}")
            failures += 1
            continue
        completed = subprocess.run([PYTHON, "-m", "pytest", path, "-q", "-p", "no:cacheprovider", "-x"],
                                   capture_output=True, text=True, timeout=900)
        tail = (completed.stdout.strip().splitlines() or [""])[-1]
        print(f"{'ok  ' if completed.returncode == 0 else 'FAIL'} {path}: {tail}")
        if completed.returncode:
            failures += 1
            print(completed.stdout[-2500:])
    return 1 if failures else 0


def run_all(args) -> int:
    results = {}
    steps = [("compile", check_compile), ("dups", check_dups), ("ruff", check_ruff), ("imports", check_imports)]
    if args.base:
        steps += [("defs", check_defs), ("node", check_node)]
    if args.snapshot_before:
        after = Path(args.snapshot_before).with_suffix(".after.json")
        steps.append(("snapshot", lambda a: snapshot(argparse.Namespace(out=str(after))) or snapshot_compare(
            argparse.Namespace(before=args.snapshot_before, after=str(after), lock=args.lock))))
    steps.append(("tests", run_tests))
    for name, step in steps:
        print(f"\n===== {name}", flush=True)
        results[name] = step(args)
    print("\n===== summary: " + ", ".join(f"{name} {'OK' if code == 0 else 'FAIL'}" for name, code in results.items()))
    return 1 if any(results.values()) else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Verification kit of the engine restructure.")
    parser.add_argument("command", choices=("all", "compile", "imports", "dups", "defs", "strings", "ruff", "node", "snapshot",
                                            "snapshot-compare", "tests"))
    parser.add_argument("paths", nargs="*")
    parser.add_argument("--lock", default=str(HERE / "move.lock.tsv"))
    parser.add_argument("--base", default="")
    parser.add_argument("--out", default="")
    parser.add_argument("--snapshot-before", default="")
    args = parser.parse_args(argv)
    if args.command == "snapshot-compare":
        args.before, args.after = args.paths[:2]
        return snapshot_compare(args)
    handlers = {"all": run_all, "compile": check_compile, "imports": check_imports, "dups": check_dups,
                "defs": check_defs, "strings": check_strings, "ruff": check_ruff, "node": check_node, "snapshot": snapshot, "tests": run_tests}
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
