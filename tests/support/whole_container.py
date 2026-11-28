"""
The modules that receive the WHOLE container (C3): a function or method of the module takes a `services` parameter
typed EngineServices, Any, object or nothing at all, instead of a narrow view of engine/core/service_views.py.
Counted per subsystem (the first two folders under engine/), as modules and as functions (a module that has to keep
one such function, because it builds a ToolContext, still narrows the others); tests/unit/core/test_service_views.py
keeps every count from growing, and asks for the baselines to be lowered when one falls.

    python -m tests.support.whole_container            the counts now, against the baselines
    python -m tests.support.whole_container --record   writes the baselines (only after a count fell)
"""

from __future__ import annotations

import ast
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE = Path(__file__).with_name("whole_container_baseline.json")
FUNCTION_BASELINE = Path(__file__).with_name("whole_container_functions_baseline.json")
WHOLE = {"Any", "typing.Any", "object", "EngineServices"}


def _whole(annotation: ast.expr | None) -> bool:
    if annotation is None:
        return True
    text = ast.unparse(annotation).strip("'\"")
    return text in WHOLE or text.endswith(".EngineServices")


def whole_functions(tree: ast.AST) -> int:
    """How many functions or methods of the module take the whole container."""
    found = 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            arguments = node.args.posonlyargs + node.args.args + node.args.kwonlyargs
            found += any(argument.arg == "services" and _whole(argument.annotation) for argument in arguments)
    return found


def receives_whole(tree: ast.AST) -> bool:
    return whole_functions(tree) > 0


def subsystem(path: Path, root: Path = ROOT) -> str:
    parts = path.relative_to(root / "engine").parts
    return "/".join(parts[:2]) if len(parts) > 2 else parts[0].removesuffix(".py")


def counts(root: Path = ROOT, functions: bool = False) -> dict[str, int]:
    """Per subsystem: the modules receiving the whole container (functions=True: their functions doing so)."""
    found: Counter[str] = Counter()
    for path in sorted((root / "engine").rglob("*.py")):
        whole = whole_functions(ast.parse(path.read_text(encoding="utf-8")))
        if whole:
            found[subsystem(path, root)] += whole if functions else 1
    return dict(sorted(found.items()))


def baseline(functions: bool = False) -> dict[str, int]:
    path = FUNCTION_BASELINE if functions else BASELINE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def compare(now: dict[str, int], before: dict[str, int]) -> tuple[list[str], list[str]]:
    """(grown: subsystems above the baseline, fallen: below it, the baseline to lower)."""
    grown = [f"{key} {before.get(key, 0)} -> {value}" for key, value in now.items() if value > before.get(key, 0)]
    fallen = [f"{key} {value} -> {now.get(key, 0)}" for key, value in before.items() if now.get(key, 0) < value]
    return grown, fallen


if __name__ == "__main__":
    for functions, path, kind in ((False, BASELINE, "modules"), (True, FUNCTION_BASELINE, "functions")):
        now = counts(functions=functions)
        if "--record" in sys.argv:
            path.write_text(json.dumps(now, indent=1, sort_keys=True) + "\n", encoding="utf-8")
            print(f"{path}: {sum(now.values())} {kind} in {len(now)} subsystems")
        else:
            grown, fallen = compare(now, baseline(functions))
            print(f"{sum(now.values())} {kind} receive the whole container; grown: {grown or 'none'}; "
                  f"fallen: {fallen or 'none'}")
