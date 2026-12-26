"""
Old versus new behaviour of the CLASSES a turn changed (agent.kept_behaviour_check, for a request that keeps the
results). The differential probe (differential.py) compares functions only: "needs an instance (instance method)" left a
refactor of classes unchecked. In five recorded runs of a refactor whose request said "same error type and messages",
the visible tests were green and four turns ended in "done" while the constructors raised another exception.

  class_targets(root, changes)       the changed classes that can be made: (targets, skipped)
  compare(...)                       runs both sides (class_probe_script.py) and returns the ProbeReport
  changes_of(target, new, old)       pure: what differs, as text

Compared per constructor call: a value kept, a deliberate error kept (a `raise` of the project: the same type or a
subclass of it, and the same message when the request speaks of messages), public attributes, properties, methods with
arguments we can build, str / repr / len / bool, and ==, <, <=, >, >= when the old class had them.
Never a finding: what the old code did by accident (an error that no `raise` of the project threw), what is not
deterministic, floats that differ by rounding, a class no longer in its module, names starting with "_".
"""

from __future__ import annotations

import ast
import asyncio
import json
import logging
import math
import re
import shutil
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from engine.coding.assist.probes import inputs
from engine.coding.assist.probes.report import BEHAVIOUR_CHANGE, INFO, ProbeFinding, ProbeReport
from engine.coding.assist.probes.runner.execution import _environment, _job_folder, sandbox_executor
from engine.coding.assist.probes.runner.entry_points import _python
from engine.coding.assist.probes.runner.selection import (
    INSTANCE_ONLY, PROBE_SCRIPT, PROCESS_MARGIN_S, Executor, _decorators, _dotted, module_name, module_runs_code,
    side_effect)

logger = logging.getLogger(__name__)

CLASS_SCRIPT = PROBE_SCRIPT.parent / "class_probe_script.py"
BUDGET_S = 12.0
MAX_CLASSES, MAX_CASES, MAX_OBSERVERS, MAX_SHOWN = 6, 10, 14, 4
CLASS_DECORATORS = {"dataclass", "total_ordering", "final"}
OPERATORS = {"__eq__": ("==",), "__lt__": ("<",), "__le__": ("<=",), "__gt__": (">",), "__ge__": (">=",)}
BUILTINS = {"__str__": "str", "__repr__": "repr", "__len__": "len", "__bool__": "bool"}
PLAIN_BASES = {"object", "Generic"}
MESSAGES = re.compile(r"\b(messages?|messagg\w*|mensajes?|mensage\w*|meldung\w*)\b", re.IGNORECASE)
NO_TEXT = re.compile(r"<[\w.<>]+ object>")          # an object that never had a text of its own (probe_script.ADDRESS)
NUMBER, TEXT = {"t": "float"}, {"t": "str"}
WRONG_TYPE = {"number": (("'x'", inputs.lit("x")), ("None", inputs.lit(None)), ("True", inputs.lit(True))),
              "text": (("5", inputs.lit(5)), ("None", inputs.lit(None)))}
TEXT_METHODS = {"strip", "lower", "upper", "split", "startswith", "endswith", "title", "replace", "encode", "casefold"}


@dataclass
class ClassTarget:
    file: Path
    rel: str
    qualname: str
    module: str
    cases: list[inputs.Case] = field(default_factory=list)
    observers: list[dict] = field(default_factory=list)
    operators: list[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        return f"{self.rel}:{self.qualname}"

    def to_dict(self) -> dict:
        return {"id": self.id, "file": str(self.file), "module": self.module, "qualname": self.qualname,
                "cases": [case.to_dict() for case in self.cases], "observers": self.observers, "operators": self.operators}


# --------------------------------------------------------------------------- #
# Which classes, with which inputs
# --------------------------------------------------------------------------- #

def _usage_shape(name: str, nodes: list[ast.AST]) -> dict | None:
    """A parameter with no annotation: a number or a text by how the old class uses it (None = no sign)."""
    names = {name, f"self.{name}", f"self._{name}"}
    for child in (item for node in nodes for item in ast.walk(node)):
        if isinstance(child, ast.Call):
            called = _dotted(child.func)
            if called == "isinstance" and len(child.args) == 2 and _dotted(child.args[0]) in names:
                kinds = {_dotted(item) for item in ast.walk(child.args[1]) if isinstance(item, (ast.Name, ast.Attribute))}
                if kinds & {"int", "float", "Real", "numbers.Real", "Number", "numbers.Number"}:
                    return NUMBER
                if kinds == {"str"}:
                    return TEXT
            owner, _, method = called.rpartition(".")
            if owner in names and method in TEXT_METHODS:
                return TEXT
        if isinstance(child, ast.BinOp) and not isinstance(child.op, (ast.Add, ast.Mod)) \
                and {_dotted(child.left), _dotted(child.right)} & names:
            return NUMBER
        if isinstance(child, ast.Compare) and _dotted(child.left) in names and any(
                isinstance(item, ast.Constant) and type(item.value) in (int, float) for item in child.comparators):
            return NUMBER
    return None


def _signature(node: ast.FunctionDef, body: list[ast.AST]) -> inputs.Signature:
    """The parameters after self; those with no annotation get their type from the use when the name says nothing."""
    signature = inputs.signature_from_ast(node, bound_first=True)
    changed = False
    for index, param in enumerate(signature.params):
        annotated = next((a for a in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
                          if a.arg == param.name and a.annotation is not None), None)
        if param.has_default or annotated is not None:
            continue
        shape = _usage_shape(param.name, body)
        if shape is not None:
            signature.params[index], changed = replace(param, shape=shape, source=inputs.SOURCE_NAME), True
    if changed and all(p.has_default or p.shape is not None for p in signature.params):
        signature.skip_reason = ""
    return signature


def _fields_init(node: ast.ClassDef) -> ast.FunctionDef | None:
    """The constructor a @dataclass writes: its annotated fields, defaults kept."""
    arguments, defaults = ["self"], []
    for item in node.body:
        if not isinstance(item, ast.AnnAssign) or not isinstance(item.target, ast.Name) \
                or "ClassVar" in ast.unparse(item.annotation):
            continue
        if isinstance(item.value, ast.Call):                   # field(...): a factory or init=False, left alone
            return None
        arguments.append(f"{item.target.id}: {ast.unparse(item.annotation)}"
                         + (f" = {ast.unparse(item.value)}" if item.value is not None else ""))
        defaults.append(item.value is not None)
    try:
        return ast.parse(f"def __init__({', '.join(arguments)}): pass").body[0]  # type: ignore[return-value]
    except SyntaxError:                                        # a field without default after one with it (kw_only)
        return None


def _family(node: ast.ClassDef, classes: dict[str, ast.ClassDef], imported: set[str]) -> tuple[list[ast.ClassDef], str]:
    """(the class and its bases of the same file, why it cannot be made); bases of other project files are allowed."""
    found, pending = [], [node]
    while pending:
        item = pending.pop(0)
        if item in found:
            continue
        found.append(item)
        if item.keywords:
            return found, "metaclass"
        for base in item.bases:
            name = _dotted(base.value if isinstance(base, ast.Subscript) else base)
            if name in classes:
                pending.append(classes[name])
            elif name not in PLAIN_BASES and name not in imported and name.rsplit(".", 1)[-1] not in PLAIN_BASES:
                return found, f"base class `{name or '?'}` from a library"
    return found, ""


def _project_names(tree: ast.Module, root: Path) -> set[str]:
    """Names imported from the project itself (relative imports, or a top package that is a folder or file of root)."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            top = (node.module or "").split(".")[0]
            if node.level or (top and any((base / top).is_dir() or (base / f"{top}.py").is_file()
                                          for base in (root, root / "src"))):
                names |= {alias.asname or alias.name for alias in node.names}
    return names


def _wrong_types(name: str, signature: inputs.Signature) -> list[inputs.Case]:
    """One argument of another type: only a deliberate refusal of the old code is compared (changes_of)."""
    base = {p.name: inputs.normal_items(p.shape, 3)[i % 3] for i, p in enumerate(signature.generated)}
    cases = []
    for param in signature.generated[:3]:
        kind = {"int": "number", "float": "number", "str": "text"}.get(str(param.shape.get("t")), "")
        for label, spec in WRONG_TYPE.get(kind, ()):
            cases.append(inputs._case(name, signature, {**base, param.name: inputs.Value(spec, label)}, param.name))
    return cases


def _numbers(name: str, signature: inputs.Signature) -> list[inputs.Case]:
    """Whole numbers for the number parameters: 0, -1 and two more valid objects to compare with each other."""
    base = {p.name: inputs.normal_items(p.shape, 3)[i % 3] for i, p in enumerate(signature.generated)}
    numeric = [p.name for p in signature.generated if p.shape.get("t") in ("int", "float")]
    cases = [inputs._case(name, signature, {**base, **{n: inputs.Value(inputs.lit(v), str(v)) for n in numeric}})
             for v in (1, 5)] if numeric else []
    return cases + [inputs._case(name, signature, {**base, n: inputs.Value(inputs.lit(v), str(v))}, n)
                    for n in numeric[:3] for v in (0, -1)]


def _observers(name: str, family: list[ast.ClassDef]) -> tuple[list[dict], list[str]]:
    observers, operators, seen = [], [], set()
    for cls in family:
        if "dataclass" in _decorators(cls):
            operators += [op for op in OPERATORS["__eq__"] if op not in operators]
            observers += [{"kind": "builtin", "name": "repr", "label": "repr({})"}] if "__repr__" not in seen else []
            seen.add("__repr__")
        ordering = "total_ordering" in _decorators(cls)
        for node in cls.body:
            if not isinstance(node, ast.FunctionDef) or node.name in seen:
                continue
            seen.add(node.name)
            decorators = _decorators(node)
            if node.name in OPERATORS:
                operators += [op for op in OPERATORS[node.name] if op not in operators]
            elif node.name in BUILTINS:
                observers.append({"kind": "builtin", "name": BUILTINS[node.name], "label": f"{BUILTINS[node.name]}({{}})"})
            elif node.name.startswith("_") or side_effect(node):
                continue
            elif decorators & {"property", "cached_property"}:
                observers.append({"kind": "property", "name": node.name, "label": f"{{}}.{node.name}"})
            elif not decorators - {"override", "final"} and not decorators & INSTANCE_ONLY:
                signature = _signature(node, [node])
                if signature.skip_reason:
                    continue
                for case in inputs.edge_cases(signature, node.name, 3 if signature.generated else 1):
                    if not case.heavy:
                        observers.append({"kind": "method", "name": node.name, "label": f"{{}}.{case.label}",
                                          "args": case.args, "kwargs": case.kwargs})
        if ordering:
            operators += [op for op in ("<", "<=", ">", ">=") if op not in operators]
    return observers[:MAX_OBSERVERS], operators


def _target(file: Path, rel: str, module: str, node: ast.ClassDef, classes: dict, imported: set[str]) -> ClassTarget | str:
    family, reason = _family(node, classes, imported)
    if reason:
        return reason
    if any(_decorators(item) - CLASS_DECORATORS for item in family):
        return "class decorator"
    effect = next((found for item in family for found in [side_effect(item)] if found), "")
    if effect:
        return f"side effects ({effect})"
    makers = [next((n for n in item.body if isinstance(n, ast.FunctionDef) and n.name == "__init__"), None)
              or (_fields_init(item) if "dataclass" in _decorators(item) else None) for item in family]
    init = next((maker for maker in makers if maker is not None), None)
    if init is None and (len(node.bases) > 0 or "dataclass" in _decorators(node)):
        return "its constructor is not in this file"
    signature = _signature(init, list(family)) if init is not None else inputs.Signature()
    if signature.skip_reason:
        return signature.skip_reason
    cases, labels = [], set()
    for case in [*inputs.edge_cases(signature, node.name, 4), *_numbers(node.name, signature),
                 *_wrong_types(node.name, signature), *inputs.edge_cases(signature, node.name, MAX_CASES)]:
        if not case.heavy and case.label not in labels:
            labels.add(case.label)
            cases.append(case)
    observers, operators = _observers(node.name, family)
    return ClassTarget(file, rel, node.name, module, cases[:2 * MAX_CASES], observers, operators)


def class_targets(root: Path, changes: list[tuple[Path, str | None]]) -> tuple[list[ClassTarget], list[str]]:
    """The top-level classes of the old files whose code changed and that both sides can make."""
    from engine.coding.verification.impact import is_test_file

    root, chosen, skipped = root.resolve(), [], []
    for path, old_text in changes:
        file = Path(path).resolve()
        if old_text is None or file.suffix != ".py" or not file.is_file() or not file.is_relative_to(root):
            continue
        rel = file.relative_to(root).as_posix()
        module = module_name(root, file)
        if is_test_file(rel) or not module:
            continue
        try:
            old, new = ast.parse(old_text), ast.parse(file.read_text(encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError, ValueError):
            continue
        if module_runs_code(old) or module_runs_code(new):
            skipped.append(f"{rel}: its module runs code at import (no main guard)")
            continue
        classes = {node.name: node for node in old.body if isinstance(node, ast.ClassDef)}
        now = {node.name: ast.dump(node) for node in new.body if isinstance(node, ast.ClassDef)}
        imported = _project_names(old, root)
        for name, node in classes.items():
            if name.startswith("_") or now.get(name) == ast.dump(node):
                continue
            made = _target(file, rel, module, node, classes, imported)
            if isinstance(made, str):
                skipped.append(f"{rel}:{name}: {made}")
            else:
                chosen.append(made)
    skipped += [f"{item.id}: cap of {MAX_CLASSES} classes per run" for item in chosen[MAX_CLASSES:]]
    return chosen[:MAX_CLASSES], skipped


# --------------------------------------------------------------------------- #
# What differs
# --------------------------------------------------------------------------- #

def _text(outcome: dict, with_message: bool = False) -> str:
    if outcome["s"] == "ret":
        return str(outcome.get("r") or "")[:60]
    if outcome["s"] == "exc":
        return f"raises {outcome.get('e')}" + (f"({str(outcome.get('m'))[:70]!r})" if with_message else "")
    return "no return (timeout)"


def _same_value(old: dict, new: dict) -> bool:
    if old.get("h") == new.get("h") or NO_TEXT.search(str(old.get("r") or "")):
        return True
    if old.get("t") == new.get("t") == "float":
        try:
            return math.isclose(float(old["r"]), float(new["r"]), rel_tol=1e-9, abs_tol=1e-12)
        except (KeyError, ValueError):
            return False
    return False


def _difference(old: dict, new: dict, messages: bool) -> str:
    """"old -> new" when the behaviour of one input changed, else ""."""
    if "skip" in (old["s"], new["s"]) or old["s"] == "timeout":
        return ""
    if old["s"] == "ret":
        return "" if new["s"] == "ret" and _same_value(old, new) else f"{_text(old)} -> {_text(new)}"
    if old.get("origin") != "raise":
        return ""                                              # an accident of the old code, not a promise
    if new["s"] == "exc" and old.get("e") in (new.get("bases") or [new.get("e")]):
        return f"{_text(old, True)} -> {_text(new, True)}" if messages and old.get("m") != new.get("m") else ""
    return f"{_text(old)} -> {_text(new)}"


def changes_of(target: dict, new: dict, old: dict, messages: bool = False) -> tuple[list[str], int]:
    """(one text per input that changed, inputs compared) from the two sides' results of one class."""
    before, after = old.get("outcomes") or {}, new.get("outcomes") or {}
    changes, compared = [], 0
    for label, was in before.items():
        now = after.get(label)
        if now is None:
            continue
        compared += 1
        found = _difference(was, now, messages)
        if found:
            changes.append(f"{label}: {found}")
    lost: dict[str, str] = {}
    for label, names in (old.get("attributes") or {}).items():
        now_names = (new.get("attributes") or {}).get(label)
        for name, digest in names.items():
            if now_names is not None and now_names.get(name) != digest and name not in lost:
                lost[name] = f"{label}.{name}: " + ("another value" if name in now_names else "no longer an attribute")
    return changes + [text for text in lost.values() if text.split(":")[0] not in before], compared


def report_of(targets: list[ClassTarget], data: dict, messages: bool = False) -> ProbeReport:
    report = ProbeReport(stopped=str(data.get("stopped") or ""))
    new, old = data.get("new") or {}, data.get("old") or {}
    for target in targets:
        one, two = new.get(target.id), old.get(target.id)
        if one and two and one.get("error") and not two.get("error"):      # it was importable before the turn
            report.probed.append(target.id)
            report.findings.append(ProbeFinding(BEHAVIOUR_CHANGE, INFO, target.id,
                                                f"{target.id} can no longer be used: {one['error'][:200]}"))
            continue
        if not one or not two or two.get("error"):
            why = (two or {}).get("error") or "no result"
            report.skipped.append(f"{target.id}: {why[:160]}")
            continue
        changes, compared = changes_of(target.to_dict(), one, two, messages)
        if not compared:
            continue
        report.probed.append(target.id)
        report.summaries[target.id] = f"class: {len(changes)} of {compared} uses changed behaviour"
        if changes:
            more = f"; +{len(changes) - MAX_SHOWN} more" if len(changes) > MAX_SHOWN else ""
            text = f"{target.id} ({len(changes)} of {compared} uses): {'; '.join(changes[:MAX_SHOWN])}{more}"
            report.findings.append(ProbeFinding(BEHAVIOUR_CHANGE, INFO, target.id, text, count=len(changes)))
    return report


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

def old_files(root: Path, changes: list[tuple[Path, str | None]]) -> dict[str, str | None]:
    return {str(Path(path).resolve()): text for path, text in changes
            if Path(path).suffix == ".py" and Path(path).resolve().is_relative_to(root.resolve())}


async def compare(context: Any, root: Path, changes: list[tuple[Path, str | None]], request: str = "", *,
                  budget_s: float = BUDGET_S, executor: Executor | None = None, work_dir: Path | None = None,
                  python: str | None = None) -> ProbeReport:
    """Never raises: a problem is `not_run`. Like the other probes, nothing runs without an isolated sandbox."""
    started = time.monotonic()
    try:
        root = Path(root).resolve()
        targets, skipped = await asyncio.to_thread(class_targets, root, list(changes))
        if not targets:
            return ProbeReport(skipped=skipped, not_run="no changed Python class can be compared")
        box = ProbeReport()
        if executor is None:
            from engine.coding.assist.api_cards import sandbox_isolated
            if context is None or not await asyncio.to_thread(sandbox_isolated, context):
                return ProbeReport(skipped=skipped, not_run="no isolated sandbox: the project's code is not run")
        folder = Path(work_dir) if work_dir else _job_folder(context)
        folder.mkdir(parents=True, exist_ok=True)
        executor = executor or sandbox_executor(context, folder, root, box)
        for script in (PROBE_SCRIPT, CLASS_SCRIPT):
            shutil.copyfile(script, folder / script.name)
        output = folder / "classes.json"
        (folder / "class_config.json").write_text(json.dumps(
            {"root": str(root), "output": str(output), "max_seconds": budget_s, "per_call_timeout_s": 1.0,
             "old_files": old_files(root, changes), "targets": [target.to_dict() for target in targets]}),
            encoding="utf-8")
        code, text = await executor([_python(context, root, python), str(folder / CLASS_SCRIPT.name),
                                     str(folder / "class_config.json")], root, budget_s + PROCESS_MARGIN_S, _environment(root))
        try:
            data = json.loads(output.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ProbeReport(skipped=skipped, not_run=f"no result (exit code {code}): {(text or '')[-300:].strip()}")
        report = report_of(targets, data, bool(MESSAGES.search(request or "")))
        report.skipped, report.sandbox = skipped + report.skipped, box.sandbox
        report.duration_s = time.monotonic() - started
        return report
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Class comparison failed: %s", exc, exc_info=True)
        return ProbeReport(not_run=f"internal error: {type(exc).__name__}: {exc}", duration_s=time.monotonic() - started)


__all__ = ["ClassTarget", "changes_of", "class_targets", "compare", "report_of"]
