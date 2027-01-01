"""
Safe arithmetic expressions of the Physics agent (fit models, potentials, propagation formulas): numbers, named
variables, + - * / ** (or ^), and a fixed set of numpy functions — sqrt, exp, log / ln, log10, sin, cos, tan, asin,
acos, atan, sinh, cosh, tanh, abs, step (Heaviside: 1 for x > 0), min / max of two values — with pi and e. Nothing
else is evaluated: the tree is checked before it is compiled. Works element-wise on numpy arrays.
"""

from __future__ import annotations

import ast
import math
from typing import Any, Callable

import numpy as np

FUNCTIONS = {"sqrt": np.sqrt, "exp": np.exp, "log": np.log, "ln": np.log, "log10": np.log10, "sin": np.sin,
             "cos": np.cos, "tan": np.tan, "asin": np.arcsin, "acos": np.arccos, "atan": np.arctan,
             "sinh": np.sinh, "cosh": np.cosh, "tanh": np.tanh, "abs": np.abs,
             "step": lambda v: np.heaviside(v, 0.5), "min": np.minimum, "max": np.maximum}
NAMES = {"pi": math.pi, "e": math.e}
_ALLOWED = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Name, ast.Load, ast.Constant, ast.Call, ast.Add, ast.Sub,
            ast.Mult, ast.Div, ast.Pow, ast.USub, ast.UAdd)


class ExpressionError(ValueError):
    """An expression that cannot be read or uses something not allowed."""


class _Floats(ast.NodeTransformer):
    def visit_Constant(self, node: ast.Constant) -> ast.Constant:
        if isinstance(node.value, int) and not isinstance(node.value, bool):
            return ast.copy_location(ast.Constant(float(node.value)), node)
        return node


def compile_expression(expression: str) -> Callable[[dict], Any]:
    text = str(expression or "").replace("^", "**").strip()
    if not text:
        raise ExpressionError("empty expression")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise ExpressionError(f"cannot read the expression: {exc.msg}") from None
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise ExpressionError(f"not allowed in an expression: {type(node).__name__}")
        if isinstance(node, ast.Call) and not (isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS):
            raise ExpressionError(f"only these functions may be called: {', '.join(FUNCTIONS)}")
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):
            raise ExpressionError("only numbers may appear as constants")
    # whole numbers become floats: Python integers have unlimited size, so "9**9**9**9" would compute (and hold in
    # memory) a number of billions of digits; a float power overflows at once instead
    tree = ast.fix_missing_locations(_Floats().visit(tree))
    code = compile(tree, "<expression>", "eval")

    def evaluate(variables: dict) -> Any:
        try:
            values = {k: float(v) if isinstance(v, int) and not isinstance(v, bool) else v
                      for k, v in variables.items()}
            return eval(code, {"__builtins__": {}}, {**FUNCTIONS, **NAMES, **values})      # nodes checked above
        except NameError as exc:
            raise ExpressionError(f"unknown name in the expression: {exc}") from None
        except OverflowError:
            raise ExpressionError("the expression overflows (a number too large for a float)") from None

    return evaluate


def names_in(expression: str) -> set[str]:
    """The variable names an expression uses (functions and pi / e excluded)."""
    tree = ast.parse(str(expression).replace("^", "**"), mode="eval")
    called = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} - called - set(NAMES)
