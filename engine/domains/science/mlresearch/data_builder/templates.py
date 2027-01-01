"""
The recipe's templates and expressions: Jinja in a SANDBOXED, immutable environment (jinja2.sandbox, as
dataset_import/tokens.py renders chat templates), undefined names an error (StrictUndefined), each source compiled
once. references() reads a source's syntax tree: the names it reads (not the ones it sets itself) and the first
field read from each (fix.corrected, verdict["score"]), so a recipe's graph and its type checks need no row.
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from jinja2 import StrictUndefined, TemplateSyntaxError, meta, nodes
from jinja2.parser import Parser
from jinja2.sandbox import ImmutableSandboxedEnvironment

COMPILED = 2048                         # templates / expressions kept compiled


class TemplateProblem(ValueError):
    """A template or expression that does not parse (the message says where)."""


def _tojson(value: Any, indent: int | None = None) -> str:
    return json.dumps(value, ensure_ascii=False, indent=indent, default=str)


def _environment() -> ImmutableSandboxedEnvironment:
    env = ImmutableSandboxedEnvironment(undefined=StrictUndefined, autoescape=False, trim_blocks=True,
                                        lstrip_blocks=True, extensions=["jinja2.ext.loopcontrols"])
    env.filters["tojson"] = _tojson
    return env


ENV = _environment()


# --------------------------------------------------------------------------- #
# Compiled once
# --------------------------------------------------------------------------- #

@lru_cache(maxsize=COMPILED)
def template(source: str):
    try:
        return ENV.from_string(source)
    except TemplateSyntaxError as exc:
        raise TemplateProblem(f"line {exc.lineno}: {exc.message}") from None


@lru_cache(maxsize=COMPILED)
def expression(source: str):
    try:
        return ENV.compile_expression(source, undefined_to_none=False)
    except TemplateSyntaxError as exc:
        raise TemplateProblem(exc.message or "not an expression") from None


def render(source: str, context: dict) -> str:
    return template(source).render(context)


def evaluate(source: str, context: dict) -> Any:
    return expression(source)(**context)


# --------------------------------------------------------------------------- #
# What a source reads
# --------------------------------------------------------------------------- #

def _tree(source: str, is_expression: bool) -> nodes.Template:
    try:
        if not is_expression:
            return ENV.parse(source)
        parser = Parser(ENV, source, state="variable")
        body = parser.parse_expression()
        if not parser.stream.eos:
            raise TemplateProblem("unexpected text after the expression")
        tree = nodes.Template([nodes.Output([body])], lineno=1)
        tree.set_environment(ENV)
        return tree
    except TemplateSyntaxError as exc:
        raise TemplateProblem(f"line {exc.lineno}: {exc.message}") from None


@lru_cache(maxsize=COMPILED)
def references(source: str, is_expression: bool = False) -> tuple[frozenset[str], frozenset[tuple[str, str]]]:
    """(names read, (name, first field read) pairs); TemplateProblem when it does not parse."""
    tree = _tree(source, is_expression)
    names = frozenset(meta.find_undeclared_variables(tree))
    fields = set()
    for node in tree.find_all((nodes.Getattr, nodes.Getitem)):
        inner = node.node
        if not isinstance(inner, nodes.Name) or inner.name not in names:
            continue
        if isinstance(node, nodes.Getattr):
            fields.add((inner.name, node.attr))
        elif isinstance(node.arg, nodes.Const) and isinstance(node.arg.value, str):
            fields.add((inner.name, node.arg.value))
    return names, frozenset(fields)
