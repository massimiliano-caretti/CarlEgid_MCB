"""
Objects of the project's own classes as arguments (agent.test_evidence).

The classes a module can receive: its own, and those it imports from other files of the project (Python `from
.inventory import Item`, JavaScript `import { Card } from "./card.js"` / `require("./card")`), read the same way
(api.py / js_api.py), at most two levels deep.

An object is built from its constructor, or from the fields of a dataclass / NamedTuple, each field sampled like a
parameter (inputs.py) with the facts of both modules (the class's own and the caller's, which compares
`item.kind` or `tariff.grace_minutes`):
  - the normal object: every required field at its normal value, a relation the code checks (`if daily_cap <
    hourly_rate: raise`) kept in the allowed order;
  - then one field changed at a time, the boundary values first (both sides of `grace_minutes`, each choice of
    `kind`), and the related fields made equal and one step apart;
  - per identifier ("a", "b"), the normal object carrying it (a prepared object then holds two different ones).
A class whose constructor cannot be fed uses a classmethod / static factory, or a module function returning it.
Lists: two objects, none, one, the list lengths the code compares, and single objects with a changed field.
"""

from __future__ import annotations

from pathlib import Path

from engine.coding.assist.test_evidence.api import read_module
from engine.coding.assist.test_evidence.api_types import Func, ModuleApi
from engine.coding.assist.test_evidence.inputs import ClassRef, Ctx, distinct, merged, param_sample
from engine.coding.assist.test_evidence.values import IDS, PY, ParamSamples, as_number, dec, tag

MAX_VARIANTS = 10
PER_FIELD = 3
MAX_IMPORTED = 6


def sibling_bases(root: Path | None, base: str) -> list[str]:
    """A package imported from its own folder (packages/route_planner) and the other packages next to it
    (packages/geo_core): a monorepo's packages import one another."""
    if not base or root is None:
        return [base] if base else []
    found = [base]
    parent = (Path(root) / base).parent
    try:
        for folder in sorted(parent.iterdir())[:20]:
            rel = folder.relative_to(root).as_posix()
            if rel != base and folder.is_dir() and any((c / "__init__.py").is_file() for c in folder.iterdir()
                                                       if c.is_dir()):
                found.append(rel)
    except OSError:
        pass
    return found[:8]


def _module_file(root: Path, dotted: str, homes: list[str] | None = None) -> str:
    parts = dotted.split(".")
    for base in ["", "src/"] + [f"{home}/" for home in homes or []]:
        for candidate in (f"{base}{'/'.join(parts)}.py", f"{base}{'/'.join(parts)}/__init__.py"):
            if (root / candidate).is_file():
                return candidate
    return ""


def _script_file(root: Path, target: str) -> str:
    """The file a relative JS import points at ('./money' -> 'src/money.js'), or ''."""
    for candidate in (target, *(target + ext for ext in (".js", ".mjs", ".cjs")),
                      *(f"{target}/index{ext}" for ext in (".js", ".mjs", ".cjs"))):
        if (root / candidate).is_file():
            return candidate
    return ""


def registry(root: Path | None, api: ModuleApi, cache: dict | None = None, depth: int = 0) -> dict[str, ClassRef]:
    """name -> ClassRef of the classes the module defines or imports from the project."""
    cache = {} if cache is None else cache
    found = {k.name: ClassRef(k, api) for k in api.classes}
    if root is None or depth > 1:
        return found
    files: dict[str, list[str]] = {}
    for name, source in list(api.imports.items())[:40]:
        rel = _script_file(Path(root), source) if api.language != PY else \
            _module_file(Path(root), source, sibling_bases(Path(root), api.base))
        if rel and rel != api.path:
            files.setdefault(rel, []).append(name)
    for rel, names in list(files.items())[:MAX_IMPORTED]:
        if rel not in cache:
            cache[rel] = read_module(Path(root), rel)
        other = cache[rel]
        if other is None:
            continue
        for klass in other.classes:
            if klass.name in names or "*" in names:
                found.setdefault(klass.name, ClassRef(klass, other))
        for inner_name, ref in registry(root, other, cache, depth + 1).items():
            found.setdefault(inner_name, ref)
    return found


def _tagged(ref: ClassRef, args: list, kw: dict, factory: Func | None = None, free: bool = False) -> dict:
    value = {"$": "new", "cls": ref.klass.name, "mod": ref.api.module, "path": ref.api.path,
             "cjs": int(ref.api.commonjs), "args": list(args), "kw": dict(kw)}
    if factory is not None:
        value["fn"] = factory.name
        if free:
            value["free"] = 1
    return value


def _factories(ref: ClassRef) -> list[tuple[Func, bool]]:
    found = [(f, False) for f in ref.klass.factories]
    found += [(f, True) for f in ref.api.functions if ref.klass.name in (f.returns or "").split("|")[0]]
    return found


def _field_samples(ctx: Ctx, home: ModuleApi, func: Func | None) -> list[tuple] | None:
    """[(param, samples, required)] for the constructor's parameters; None when a required one cannot be built."""
    if func is None:
        return []
    sub = Ctx(ctx.api, ctx.root, ctx.classes, ctx.depth + 1)
    found, counter, times = [], [0], [0]
    for param in func.params:
        if param.name.startswith("*"):
            continue
        sample = param_sample(sub, home, param, counter, times)
        required = not param.has_default
        if sample is None:
            if required:
                return None
            continue
        if not required and param.default is not None:
            default = param.default
            sample.values = [v for v in sample.values if v != default]
        found.append((param, sample, required))
    distinct([sample for _, sample, required in found if required])
    return found


def _call_parts(fields: list[tuple], chosen: dict[str, object], language: str, keywords: bool) -> tuple[list, dict]:
    """Positional / keyword arguments: Python passes fields by name, JavaScript in order (defaults filled in)."""
    if language == PY and keywords:
        return [], {p.name: chosen[p.name] for p, _, _ in fields if p.name in chosen}
    last = max((i for i, (p, _, _) in enumerate(fields) if p.name in chosen), default=-1)
    args = []
    for index, (param, sample, _) in enumerate(fields[:last + 1]):
        args.append(chosen.get(param.name, param.default if param.has_default else sample.values[0]))
    return args, {}


def _keep_relations(home: ModuleApi, chosen: dict, fields: list[tuple]) -> list[tuple[str, object]]:
    """Fix the normal values so no `if a < b: raise` fires; return the (field, value) edges of each relation."""
    edges = []
    names = {p.name for p, _, _ in fields}
    for left, operator, right, raises in home.relations:
        if left not in names or right not in names or left not in chosen or right not in chosen:
            continue
        a, b = as_number(chosen[left]), as_number(chosen[right])
        if a is None or b is None:
            continue
        fires = {"Lt": a < b, "LtE": a <= b, "Gt": a > b, "GtE": a >= b}.get(operator)
        if fires and raises:
            chosen[left], chosen[right] = chosen[right], chosen[left]
            if {"Lt": b < a, "LtE": b <= a, "Gt": b > a, "GtE": b >= a}.get(operator):
                chosen[left] = _scaled(chosen[right], 10 if operator.startswith("Lt") else 0)
        base = chosen[right]
        for delta in (-1, 0, 1):
            edges.append((left, _shifted(base, delta)))
    return edges


def _shifted(value, delta: int):
    if tag(value) == "dec":
        step = "0.01" if "." in value["v"] else "1"
        from decimal import Decimal
        return dec(format(Decimal(value["v"]) + Decimal(step) * delta, "f"))
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value + delta
    return value


def _scaled(value, factor: int):
    if tag(value) == "dec":
        from decimal import Decimal
        return dec(format(Decimal(value["v"]) * factor, "f"))
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value * factor
    return value


def instance_samples(ctx: Ctx, ref: ClassRef, name: str) -> ParamSamples | None:
    if ref.klass.exception:
        return None
    home = merged(ctx, ref.api)
    plans: list[tuple[Func | None, Func | None, bool]] = [(ref.klass.init, None, False)]
    plans += [(f, f, free) for f, free in _factories(ref)]
    for signature, factory, free in plans:
        fields = _field_samples(ctx, home, signature)
        if fields is not None:
            break
    else:
        return None
    keywords = factory is None and (ref.klass.record or ref.api.language == PY)
    normal = {p.name: s.values[0] for p, s, required in fields if required}
    edges = _keep_relations(home, normal, fields)

    def build(chosen: dict) -> dict:
        args, kw = _call_parts(fields, chosen, ref.api.language, keywords)
        return _tagged(ref, args, kw, factory, free)

    values, marked = [build(normal)], []
    variants: list[tuple[dict, bool]] = [({**normal, f: v}, True) for f, v in edges]
    for param, sample, required in fields:
        alternatives = [v for v in sample.values if v in sample.edges] + \
                       [v for v in sample.values[1 if required else 0:] if v not in sample.edges]
        for value in alternatives[:PER_FIELD]:
            variants.append(({**normal, param.name: value}, value in sample.edges))
    variants.sort(key=lambda item: not item[1])
    for chosen, edge in variants:
        built = build(chosen)
        if built not in values and len(values) <= MAX_VARIANTS:
            values.append(built)
            if edge:
                marked.append(built)
    by_id = {}
    identifiers = [p.name for p, s, _ in fields if s.identifier]
    if identifiers:
        for identifier in IDS:
            by_id[identifier] = build({**normal, **{field: identifier for field in identifiers}})
    return ParamSamples(name, values, edges=marked, by_id=by_id)


def list_samples(ctx: Ctx, ref: ClassRef, name: str, api: ModuleApi) -> ParamSamples | None:
    one = instance_samples(ctx, ref, name)
    if one is None:
        return None
    first = one.by_id.get(IDS[0], one.values[0])
    second = one.by_id.get(IDS[1]) or (one.values[1] if len(one.values) > 1 else first)
    values: list = [[first, second], [], [first]]
    edges = []
    for boundary in api.boundaries:
        if boundary.subject == name and boundary.measure == "length":
            limit = as_number(boundary.value)
            for size in (int(limit) - 1, int(limit), int(limit) + 1) if limit is not None and limit < 40 else ():
                if size >= 0:
                    item = [first] * size
                    if item not in values:
                        values.append(item)
                        edges.append(item)
    for variant in one.values[1:7]:
        values.append([first, variant] if variant in one.edges else [variant])
    return ParamSamples(name, values[:14], edges=edges)


__all__ = ["instance_samples", "list_samples", "registry", "sibling_bases"]
