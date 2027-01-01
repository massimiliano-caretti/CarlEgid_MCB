"""
Operation catalogues of math_lab and math_figure (engine/domains/science/mathematics/tools.py), read by the strict
argument check and by find_tools (engine/tools/framework/operations.py).

The operations live in carlegid_math (engine/sandbox/helpers/pylib/carlegid_math), which runs in the agent's Python
inside the sandbox, not in the engine: each one is a function `name(args: dict, ctx)` registered with
@operation(area, summary), whose docstring lists the arguments it reads. The catalogue is read from the SOURCE of
those modules (ast, nothing imported or executed): summary = the registered summary, argument list = the docstring.
The argument schemas stay open: the keys live in the docstrings, and carlegid_math.run() itself refuses an argument
the operation does not read (with the list of its arguments).
"""

from __future__ import annotations

import ast
from functools import lru_cache
from pathlib import Path

from engine.domains.framework.operation_specs import LazyCatalogue, obj
from engine.tools.framework.operations import OperationSpec

PYLIB = Path(__file__).resolve().parents[3] / "sandbox" / "helpers" / "pylib" / "carlegid_math"


@lru_cache(maxsize=1)
def carlegid_operations() -> dict[str, tuple[str, str, str]]:
    """{operation: (area, summary, its arguments as the docstring lists them)}, read from the modules' source."""
    found: dict[str, tuple[str, str, str]] = {}
    for module in sorted(PYLIB.glob("*.py")):
        for node in ast.parse(module.read_text(encoding="utf-8")).body:
            if not isinstance(node, ast.FunctionDef):
                continue
            for decorator in node.decorator_list:
                if isinstance(decorator, ast.Call) and getattr(decorator.func, "id", "") == "operation" and \
                        len(decorator.args) == 2 and all(isinstance(a, ast.Constant) for a in decorator.args):
                    area, summary = (str(a.value) for a in decorator.args)
                    doc = " ".join((ast.get_docstring(node) or "").split())
                    found[node.name.rstrip("_")] = (area, summary, doc)
    return found


def operation_spec(name: str) -> OperationSpec:
    """One carlegid_math operation: its summary with the arguments it reads (open schema: see the module doc)."""
    _area, summary, doc = carlegid_operations()[name]
    return OperationSpec(f"{summary}. Arguments: {doc}" if doc else summary, obj())


def catalogue(names, catalogue_spec: OperationSpec | None = None) -> LazyCatalogue:
    """The catalogue of these operations (plus math_lab's own "catalogue" operation first, when given)."""
    def build() -> dict[str, OperationSpec]:
        specs = {"catalogue": catalogue_spec} if catalogue_spec is not None else {}
        return {**specs, **{name: operation_spec(name) for name in names}}
    return LazyCatalogue(build, with_catalogue=False)


def lab_catalogue_spec(areas) -> OperationSpec:
    """math_lab operation="catalogue": the areas and their operations, or one area's operations with arguments."""
    return OperationSpec("The areas and their operations; with args.area, that area's operations and arguments",
                         obj({"area": {"type": "string", "enum": [*areas, "plots", "formats"],
                                       "description": "One area (plots / formats: math_figure's operations)"}}))
