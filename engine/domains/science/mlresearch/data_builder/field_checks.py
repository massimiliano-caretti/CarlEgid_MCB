"""
The value of each field of a block checked against its type (blocks.py), and the few rules of one kind (a range whose
minimum is above its maximum, more items to pick than the list has, a judge scale, Python that does not compile, SQL
set-up that does not run). Each problem is (field, code, message); validate.py adds the block.
"""

from __future__ import annotations

import math
from typing import Any

from engine.domains.science.mlresearch.data_builder import blocks as kinds
from engine.domains.science.mlresearch.data_builder import templates

MAX_VALUES = 10_000
MAX_CODE = 50_000


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _scalar(value: Any) -> bool:
    return isinstance(value, (str, int, float)) and not isinstance(value, bool)


def _bounded(value: float, spec: kinds.Field) -> str:
    if spec.low is not None and value < spec.low:
        return f"at least {spec.low:g}"
    if spec.high is not None and value > spec.high:
        return f"at most {spec.high:g}"
    return ""


# --------------------------------------------------------------------------- #
# One field by its type
# --------------------------------------------------------------------------- #

def _template(value: Any, expression: bool) -> str:
    if not isinstance(value, str) or (expression and not value.strip()):
        return "must be text"
    try:
        templates.references(value, expression)
    except templates.TemplateProblem as exc:
        return f"does not parse: {exc}"
    return ""


def _values(value: Any) -> str:
    if isinstance(value, dict):
        if not value or len(value) > MAX_VALUES:
            return f"1 to {MAX_VALUES} values"
        if not all(_number(w) and w >= 0 for w in value.values()) or not sum(value.values()) > 0:
            return "every weight a number >= 0, at least one above 0"
        return ""
    if not isinstance(value, list) or not value or len(value) > MAX_VALUES or not all(map(_scalar, value)):
        return f"a list of 1 to {MAX_VALUES} values, or a mapping value -> weight"
    return ""


def _schema(value: Any) -> str:
    from engine.agents.chat.structured_output import StructuredOutputError, check_schema

    try:
        check_schema(value)
    except StructuredOutputError as exc:
        return exc.message
    return ""


def field_problem(value: Any, spec: kinds.Field) -> str:
    """"" or what is wrong with the value."""
    kind = spec.type
    if kind in (kinds.STR, kinds.PATH):
        return "" if isinstance(value, str) and (value.strip() or not spec.required) else "must be text"
    if kind in (kinds.TEMPLATE, kinds.EXPR):
        return _template(value, kind == kinds.EXPR)
    if kind == kinds.INT:
        if not isinstance(value, int) or isinstance(value, bool):
            return "must be a whole number"
        return _bounded(value, spec)
    if kind == kinds.NUMBER:
        return _bounded(value, spec) if _number(value) else "must be a number"
    if kind == kinds.BOOL:
        return "" if isinstance(value, bool) else "must be true or false"
    if kind == kinds.CHOICE:
        return "" if value in spec.choices else f"one of {', '.join(spec.choices)}"
    if kind == kinds.VALUES:
        return _values(value)
    if kind == kinds.STR_LIST:
        ok = isinstance(value, list) and 0 < len(value) <= MAX_VALUES and all(map(_scalar, value))
        return "" if ok else f"a list of 1 to {MAX_VALUES} values"
    if kind == kinds.NUMBER_LIST:
        return "" if isinstance(value, list) and all(map(_number, value)) else "a list of numbers"
    if kind == kinds.SCHEMA:
        return _schema(value)
    if kind == kinds.MAPPING:
        if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
            return "a mapping name -> template"
        return next((f"{key}: {problem}" for key, item in value.items() if (problem := _template(item, False))), "")
    return ""


# --------------------------------------------------------------------------- #
# Rules of one kind
# --------------------------------------------------------------------------- #

def kind_problems(block: dict) -> list[tuple[str, str]]:
    """(field, message) of the rules that tie fields together."""
    kind = block["kind"]
    found = []
    if kind == "number" and _number(block.get("min")) and _number(block.get("max")) and block["min"] > block["max"]:
        found.append(("min", "min is above max"))
    if kind == "pick" and isinstance(block.get("values"), list):
        values, weights, count = block["values"], block.get("weights"), block.get("count", 1)
        if isinstance(count, int) and count > len(values):
            found.append(("count", f"count {count} is more than the {len(values)} values"))
        if weights is not None and (not isinstance(weights, list) or len(weights) != len(values)
                                    or not all(_number(w) and w >= 0 for w in weights) or not sum(weights) > 0):
            found.append(("weights", "one weight >= 0 per value, at least one above 0"))
    if kind == "llm_judge":
        scale = block.get("scale")
        if not (isinstance(scale, list) and len(scale) == 2 and all(map(_number, scale)) and scale[0] < scale[1]):
            found.append(("scale", "two numbers, the lowest score first: [1, 5]"))
    if kind == "check_python" and isinstance(block.get("code"), str):
        found += [("code", problem) for problem in [python_problem(block["code"])] if problem]
    if kind == "check_js" and isinstance(block.get("code"), str) and "check" not in block["code"]:
        found.append(("code", "define function check(value, row) returning true / false (or [ok, reason])"))
    if kind == "check_sql" and isinstance(block.get("setup"), str) and block["setup"].strip():
        from engine.domains.science.mlresearch.data_builder.checks import sql_setup_problem

        found += [("setup", problem) for problem in [sql_setup_problem(block["setup"])] if problem]
    return found


def python_problem(code: str) -> str:
    """The check's Python compiled, never run here (it runs in the sandbox)."""
    if len(code) > MAX_CODE:
        return f"over {MAX_CODE} characters"
    try:
        compile(code, "<check>", "exec")
    except SyntaxError as exc:
        return f"line {exc.lineno}: {exc.msg}"
    return "" if "def check" in code else "define check(value, row) returning True / False (or (ok, reason))"
