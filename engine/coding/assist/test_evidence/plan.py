"""
What the harness calls (agent.test_evidence): the cases of every public function and method of a module, as JSON.

Functions: the normal tuple, then one parameter changed at a time (values.varied_cases), at most MAX_CASES; the
arguments come from inputs.py (objects of the project's classes, dates, parsed texts, choices, numbers).
Classes: a stateful object needs a state, so every method is called on objects PREPARED the same way each time:
  - an object is built (the constructor with its normal arguments);
  - every method that BUILDS state runs once per known identifier ("a", "b"), with its normal arguments (an
    object argument carries the identifier), in source order: a method that returns nothing, or whose name says it
    adds (add, open, hold, lend, deposit, ...), and never one whose name says it removes or closes (remove,
    release, confirm, withdraw, ...). Two passes, so a method defined before the one it needs is still applied;
  - with boundaries, a second preparation uses a large amount (ten times the largest boundary);
  - the "queries" (methods taking identifiers, dates or nothing, and properties) are read before and after each
    call, as are the object's public attributes: the table shows what a call changed.
Walks: a number or date parameter carries an "explore" spec, so the harness can find, one step at a time, where the
outcome changes between two samples (a derived boundary: `kg = grams / 1000`, a fee per started hour); the calls it
adds are written back into the plan (observe.py), so the same calls are made again on a changed copy.
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.coding.assist.test_evidence.api import Func, Klass, ModuleApi
from engine.coding.assist.test_evidence.inputs import Ctx, samples_for
from engine.coding.assist.test_evidence.values import IDS, UNKNOWN_ID, ParamSamples, edge_flags, varied_cases

MAX_CASES = 16
MAX_METHOD_CASES = 14
MAX_TARGETS = 12
MAX_METHODS = 12
MAX_QUERY_ARGS = 6
MAX_REPEATS = 3
EXCEPTION_BASES = ("Exception", "Error")
BUILDS = re.compile(r"^(add|open|create|register|deposit|put|push|insert|append|set|hold|reserve|book|lend|borrow|"
                    r"enqueue|schedule|assign|enrol|enroll|join|subscribe|record|load|place|post|submit|track|log|"
                    r"store|save|new|make|plan|start|check_?in|issue|admit|stock|receive|on)(_|[A-Z]|$)")
REMOVES = re.compile(r"^(remove|delete|del|withdraw|pop|cancel|release|close|clear|reset|discard|confirm|sell|pay|"
                     r"return|give|expire|move|transfer|take|dequeue|consume|finish|complete|archive|evict|drop|"
                     r"revoke|unsubscribe|off|extend|renew|renew|refund|purge|prune|shift|undo|check_?out|ship)"
                     r"(_|[A-Z]|$)")


def _setup_candidates(samples: list[ParamSamples], variant: int) -> list[list[list]]:
    """Per known identifier, the arguments that may prepare an object (variant 1: the large amounts)."""
    def args_for(identifier: str) -> list:
        found = []
        for s in samples:
            if s.identifier:
                found.append(identifier)
            elif s.by_id:
                found.append(s.by_id.get(identifier, s.values[0]))
            else:
                found.append(s.big if variant and s.numeric and s.big is not None else s.values[0])
        return found
    if any(s.identifier or s.by_id for s in samples):
        return [[args_for(identifier)] for identifier in IDS]
    return [[args_for("")]]


def _explore(samples: list[ParamSamples]) -> list[dict]:
    found = []
    for index, sample in enumerate(samples):
        if sample.explore:
            found.append({**sample.explore, "i": index})
    return found


def function_target(ctx: Ctx, api: ModuleApi, func: Func) -> dict | None:
    samples = samples_for(ctx, api, func)
    if samples is None:
        return None
    built = varied_cases(samples, MAX_CASES)
    return {"kind": "function", "name": func.name, "async": func.is_async, "params": [s.name for s in samples],
            "cases": [args for args, _ in built], "varied": [index for _, index in built],
            "edges": edge_flags(samples, built), "explore": _explore(samples),
            "kw": [p.name if p.keyword_only else None for p in func.params[:len(samples)]]}


def constructor_target(ctx: Ctx, api: ModuleApi, klass: Klass) -> dict | None:
    """The class called as a function: what its constructor accepts and refuses, and its properties."""
    target = function_target(ctx, api, klass.init)
    if target is None:
        return None
    target.update(name=klass.name, key=f"{klass.name}()", ctor=1, props=list(klass.props)[:6],
                  echo=int(not klass.checks))
    return target


def _query_args(samples: list[ParamSamples]) -> list[list] | None:
    """The arguments of a query: per identifier, per accepted literal (`canAdd("doing")`), at a date ([[]] without
    parameters); None when it takes something else."""
    if not samples:
        return [[]]
    if not all(s.identifier or s.choice or s.explore and s.explore.get("kind") == "time" for s in samples):
        return None
    found: list[list] = [[]]
    for s in samples:
        options = list(IDS) if s.identifier else s.values[:min(s.choice, 4)] if s.choice else s.values[:1]
        found = [args + [option] for args in found for option in options]
    return found[:MAX_QUERY_ARGS]


def _repeats(samples: list[ParamSamples], built: list[tuple[list, int]]) -> list[int]:
    """The cases called again and again on one object until it refuses (a capacity, a limit per person, a number
    of renewals): the normal one, then those that change an accepted literal."""
    found = [0]
    for case, (args, index) in enumerate(built):
        if index >= 0 and args[index] in samples[index].values[:samples[index].choice]:
            found.append(case)
    return found[:MAX_REPEATS]


ASSIGNED_ID = re.compile(r"(^|_)id$|[a-z]Id$")


def _made_ids(samples: list[ParamSamples]) -> None:
    """An `..._id` / `cardId` parameter of a method: the identifiers the object itself handed back while it was
    prepared ({"$": "ret"}: the first and the second), then one it never made."""
    for sample in samples:
        if sample.identifier and ASSIGNED_ID.search(sample.name):
            sample.values = [{"$": "ret", "v": 0}, {"$": "ret", "v": 1}, 999, UNKNOWN_ID]


def class_target(ctx: Ctx, api: ModuleApi, klass: Klass) -> dict | None:
    init_samples = samples_for(ctx, api, klass.init) if klass.init is not None else []
    if init_samples is None:
        return None
    methods = []
    variants = 1
    for method in klass.methods[:MAX_METHODS]:
        samples = samples_for(ctx, api, method)
        if samples is None:
            continue
        _made_ids(samples)
        if any(s.numeric and s.big is not None for s in samples):
            variants = 2
        required = sum(1 for p in method.params if not p.has_default)
        query = _query_args(samples[:required])
        prepares = not REMOVES.match(method.name)
        built = varied_cases(samples, MAX_METHOD_CASES)
        methods.append({"name": method.name, "async": method.is_async, "params": [s.name for s in samples],
                        "cases": [args for args, _ in built], "varied": [index for _, index in built],
                        "edges": edge_flags(samples, built), "query": query is not None, "qargs": query or [],
                        "builds": bool(BUILDS.match(method.name)), "explore": _explore(samples),
                        "repeat": _repeats(samples, built),
                        "setup": [_setup_candidates(samples, v) for v in (0, 1)] if prepares else [[], []]})
    if not methods:
        return None
    return {"kind": "class", "name": klass.name, "init": [s.values[0] for s in init_samples],
            "init_params": [s.name for s in init_samples],
            "init_kw": [p.name if p.keyword_only else None for p in klass.init.params[:len(init_samples)]]
            if klass.init is not None else [], "variants": variants, "methods": methods,
            "props": list(klass.props)[:6], "query_args": [[i] for i in IDS]}


def is_exception(klass: Klass) -> bool:
    return klass.exception or not klass.methods and klass.init is None and not klass.props


def _worth_building(klass: Klass) -> bool:
    """The constructor called on its own shows something: it checks its arguments, has properties, fills defaults
    of a record (`id: str = field(default=_next_id())`), or is an error that writes its own message."""
    if klass.exception:
        return not klass.record and bool(klass.init.params)
    return klass.checks or bool(klass.props) or klass.record and any(p.has_default for p in klass.init.params)


def module_plan(api: ModuleApi, root: Path | None = None) -> dict:
    """The harness's plan of one module (its targets in source order)."""
    from engine.coding.assist.test_evidence.objects import registry, sibling_bases
    ctx = Ctx(api, Path(root) if root is not None else None, registry(root, api))
    targets = []
    for func in api.functions:
        target = function_target(ctx, api, func)
        if target is not None:
            targets.append(target)
    built = []
    for klass in api.classes:
        if klass.init is not None and klass.init.params and _worth_building(klass):
            built.append(constructor_target(ctx, api, klass))
        if is_exception(klass):
            continue
        target = class_target(ctx, api, klass) if klass.methods else None
        if target is not None:
            targets.append(target)
    targets += [t for t in built if t is not None]
    return {"path": api.path, "language": api.language, "module": api.module, "bases": sibling_bases(root, api.base),
            "commonjs": api.commonjs,
            "targets": targets[:MAX_TARGETS]}


__all__ = ["MAX_CASES", "class_target", "constructor_target", "function_target", "is_exception", "module_plan"]
