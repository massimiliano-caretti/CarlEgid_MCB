"""
What the harness calls (agent.test_evidence): the cases of every public function and method of a module, as JSON.

Functions: the normal tuple, then one parameter changed at a time (values.cases), at most MAX_CASES.
Classes: a stateful object needs a state, so every method is called on objects PREPARED the same way each time:
  - an object is built (the constructor with its normal arguments);
  - every other method that can prepare it runs once per known identifier ("a", "b"), with its normal arguments,
    in source order: the first candidate that returns nothing (None / undefined) is kept, so `open("a")`,
    `deposit("a", 100)` prepare a ledger and `withdraw` (it returns the fee) does not. Two passes, so a method
    defined before the one it needs is still applied;
  - with boundaries, a second preparation uses a large amount (ten times the largest boundary), so a method is seen
    both on a small and on a rich object;
  - the "queries" (methods taking only an identifier, or nothing, and returning a value) are read before and after
    each call, as are the object's public attributes: the table shows what a call changed.
Identifiers: the first identifier parameter of a call is "a", the second "b"; the changed values are the other one
(the same identifier twice) and "zz", which nothing prepared.
"""

from __future__ import annotations

import re

from engine.coding.assist.test_evidence.api import Func, Klass, ModuleApi
from engine.coding.assist.test_evidence.values import (IDS, UNKNOWN_ID, NumberStyle, ParamSamples, kind_of,
                                                       edge_flags, param_samples, varied_cases)

MAX_CASES = 14
MAX_METHOD_CASES = 14
MAX_TARGETS = 8
MAX_METHODS = 10
EXCEPTION_BASES = ("Exception", "Error")


def _style(api: ModuleApi, param) -> NumberStyle:
    annotation = param.annotation or ""
    if api.decimal and ("Decimal" in annotation or not annotation):
        return NumberStyle(decimal=True, scale=api.scale)
    return NumberStyle(floats="float" in annotation)


def _samples(api: ModuleApi, func: Func) -> list[ParamSamples] | None:
    """The samples of the parameters to pass (the required ones); None when one cannot be generated."""
    found: list[ParamSamples] = []
    identifiers = 0
    for position, param in enumerate(func.params):
        if param.has_default:
            optional = _optional_samples(api, func, position, found)
            if optional is None:
                break                                      # the later parameters keep their defaults too
            found.append(optional)
            continue
        kind = kind_of(param.name, param.annotation, param.default)
        if kind == "str" and not param.annotation and \
                any(b.subject == param.name and b.measure != "length" for b in api.boundaries):
            kind = "number"                                # compared with a number in the code ("score >= LIMIT")
        key_samples = {}
        if kind == "dict" and param.keys:
            for key in param.keys:
                sample = param_samples(key, kind_of(key), api.boundaries, _style(api, param))
                if sample is not None:
                    key_samples[key] = sample.values
        sample = param_samples(param.name, kind, api.boundaries, _style(api, param), param.keys, key_samples)
        if sample is None:
            return None
        if sample.identifier:
            first = IDS[min(identifiers, len(IDS) - 1)]
            others = [i for i in IDS if i != first] + [UNKNOWN_ID]
            sample.values = [first, *others]
            identifiers += 1
        found.append(sample)
    return found


def _optional_samples(api: ModuleApi, func: Func, position: int, before: list[ParamSamples]) -> ParamSamples | None:
    """
    A positional parameter with a literal default: its default first (the call means the same as leaving it out),
    then a few values. A text parameter also gets a part of an earlier text argument with the case changed (the "the
    password contains the user name" kind of rule). None: leave it and the following ones out (keyword-only,
    JavaScript options, a default that is not a literal).
    """
    param = func.params[position]
    default = param.default
    if param.keyword_only or param.options or len(before) != position or \
            not isinstance(default, (str, int, float, bool)) and not (isinstance(default, dict) and default.get("$") == "dec"):
        return None
    kind = kind_of(param.name, param.annotation, default)
    if kind == "str":
        texts = [s.values[0] for s in before if s.values and isinstance(s.values[0], str) and s.values[0]]
        values = [default]
        for text in texts[:1]:
            word = re.split(r"[^A-Za-z]+", text)[0]
            if len(word) >= 3:
                values += [word.lower() if word != word.lower() else word.upper(), word]
        values += [v for v in ("abc", "") if v not in values]
        return ParamSamples(param.name, values)
    sample = param_samples(param.name, kind, api.boundaries, _style(api, param))
    if sample is None:
        return None
    sample.values = [default] + [v for v in sample.values if v != default]
    sample.identifier = False
    return sample


def function_target(api: ModuleApi, func: Func) -> dict | None:
    samples = _samples(api, func)
    if samples is None:
        return None
    built = varied_cases(samples, MAX_CASES)
    return {"kind": "function", "name": func.name, "async": func.is_async, "params": [s.name for s in samples],
            "cases": [args for args, _ in built], "varied": [index for _, index in built],
            "edges": edge_flags(samples, built)}


def _setup_candidates(samples: list[ParamSamples], variant: int) -> list[list[list]]:
    """Per known identifier, the arguments that may prepare an object (variant 1: the large amounts)."""
    def args_for(identifier: str) -> list:
        return [identifier if s.identifier else (s.big if variant and s.numeric and s.big is not None else s.values[0])
                for s in samples]
    if any(s.identifier for s in samples):
        return [[args_for(identifier)] for identifier in IDS]
    return [[args_for("")]]


def class_target(api: ModuleApi, klass: Klass) -> dict | None:
    init_samples = _samples(api, klass.init) if klass.init is not None else []
    if init_samples is None:
        return None
    methods = []
    variants = 1
    for method in klass.methods[:MAX_METHODS]:
        samples = _samples(api, method)
        if samples is None:
            continue
        if any(s.numeric and s.big is not None for s in samples):
            variants = 2
        query = bool(samples) and all(s.identifier for s in samples) and len(samples) == 1 or not samples
        built = varied_cases(samples, MAX_METHOD_CASES)
        methods.append({"name": method.name, "async": method.is_async, "params": [s.name for s in samples],
                        "cases": [args for args, _ in built], "varied": [index for _, index in built],
                        "edges": edge_flags(samples, built), "query": query,
                        "setup": [_setup_candidates(samples, v) for v in (0, 1)]})
    if not methods:
        return None
    return {"kind": "class", "name": klass.name, "init": [s.values[0] for s in init_samples],
            "init_params": [s.name for s in init_samples], "variants": variants, "methods": methods,
            "query_args": [[i] for i in IDS]}


def is_exception(klass: Klass) -> bool:
    return not klass.methods and klass.init is None


def module_plan(api: ModuleApi) -> dict:
    """The harness's plan of one module (its targets in source order)."""
    targets = []
    for func in api.functions:
        target = function_target(api, func)
        if target is not None:
            targets.append(target)
    for klass in api.classes:
        if is_exception(klass):
            continue
        target = class_target(api, klass)
        if target is not None:
            targets.append(target)
    return {"path": api.path, "language": api.language, "module": api.module, "commonjs": api.commonjs,
            "targets": targets[:MAX_TARGETS]}


__all__ = ["MAX_CASES", "class_target", "function_target", "is_exception", "module_plan"]
