"""
The arguments of a call (agent.test_evidence): what each parameter IS, then its samples, the normal one first.

The kind of a parameter, in this order (none names a task):
  1. its annotation: a class of the project (`Tariff`, `list[Parcel]`, `Iterable[MatchResult]`), a date / datetime /
     time / timedelta, or a plain type;
  2. what the code does with it (py_facts / js_flow): read as a date (`.weekday()`, `+ timedelta(...)`), parsed as
     a text (split, a regular expression, int()), compared with literals (choices) or with numbers;
  3. its name: a class of the project (`card` -> Card, `parcels` -> a list of Parcel), a date-like name in a module
     that uses dates, the name palettes of values.py;
  4. the attributes read from it, when they are the fields of one class of the project (`p.weight_kg`, `p.zone`).
Objects are built by objects.py from their constructor (or dataclass fields), each field sampled the same way.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from engine.coding.assist.test_evidence import temporal
from engine.coding.assist.test_evidence.api_types import Func, Klass, ModuleApi, Param
from engine.coding.assist.test_evidence.texts import text_samples
from engine.coding.assist.test_evidence.values import (ID_NAME, IDS, UNKNOWN_ID, string_samples_marked, NumberStyle,
                                                     ParamSamples,
                                                       as_number, kind_of, param_samples)

TEMPORAL = re.compile(r"\b(timedelta|datetime|date|time)\b")
FIXED_TUPLE = re.compile(r"^(?:typing\.)?(?:tuple|Tuple)\[([^\[\]]+)\]$")
CONTAINER = re.compile(r"^(?:typing\.)?(list|List|Sequence|Iterable|Collection|tuple|Tuple|set|Set|frozenset|"
                       r"Iterator)\[(\w+)(?:,\s*\.\.\.)?\]$")
MAX_CHOICES = 6


@dataclass
class ClassRef:
    klass: Klass
    api: ModuleApi                                    # the module that defines it


@dataclass
class Ctx:
    """What the generator knows while building the arguments of one module's calls."""
    api: ModuleApi
    root: Path | None = None
    classes: dict[str, ClassRef] = field(default_factory=dict)
    depth: int = 0


def snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def merged(ctx: Ctx, other: ModuleApi) -> ModuleApi:
    """The class's module facts plus the caller's (the caller compares `item.kind`, the class defines kind)."""
    if other is ctx.api:
        return other
    choices = {**ctx.api.choices}
    for key, values in other.choices.items():
        choices[key] = list(dict.fromkeys(list(values) + list(choices.get(key, []))))
    time = temporal.TimeFacts(list(dict.fromkeys(other.time.durations + ctx.api.time.durations)),
                              list(dict.fromkeys(other.time.parts + ctx.api.time.parts)),
                              other.time.aware or ctx.api.time.aware, other.time.utc or ctx.api.time.utc)
    return replace(other, boundaries=other.boundaries + [b for b in ctx.api.boundaries if b not in other.boundaries],
                   choices=choices, time=time, relations=other.relations + ctx.api.relations,
                   decimal=other.decimal or ctx.api.decimal, scale=other.scale if other.decimal else ctx.api.scale)


def style_of(api: ModuleApi, param: Param) -> NumberStyle:
    annotation = param.annotation or ""
    if api.decimal and ("Decimal" in annotation or not annotation or annotation == "number"):
        return NumberStyle(decimal=True, scale=api.scale)
    return NumberStyle(floats="float" in annotation)


def resolve(ctx: Ctx, api: ModuleApi, param: Param) -> tuple[str, object]:
    """(kind, detail): instance / list_of (a ClassRef), date / datetime / time / timedelta, text (a format spec),
    ids (a list of identifiers), or a values.kind_of kind."""
    annotation = (param.annotation or "").strip(" '\"").replace("| None", "").replace("None |", "").strip()
    if annotation.startswith("Optional[") and annotation.endswith("]"):
        annotation = annotation[len("Optional["):-1]
    container = CONTAINER.match(annotation)
    inner = container.group(2) if container else ""
    if inner in ctx.classes:
        return "list_of", ctx.classes[inner]
    names = re.findall(r"[A-Za-z_]\w*", annotation)
    for name in names:
        if name in ctx.classes and not ctx.classes[name].klass.exception:
            return "instance", ctx.classes[name]
    fixed = FIXED_TUPLE.match(annotation)
    if fixed and "..." not in fixed.group(1):
        items = [item.strip() for item in fixed.group(1).split(",")]
        if 1 < len(items) <= 4 and all(kind_of("", item) in ("number", "str", "bool") for item in items):
            return "tuple_of", items
    found = TEMPORAL.search(annotation)
    if found and not container:
        return found.group(1), None
    if param.temporal:
        return param.temporal, None
    if param.format and (not annotation or "str" in annotation):
        return "text", param.format
    if not annotation or annotation == "Any":
        by_name = class_by_name(ctx, param.name)
        if by_name is not None:
            return by_name
    if container and inner in ("str", "") and ID_NAME.search(singular(param.name)) or \
            not annotation and singular(param.name) != param.name and ID_NAME.search(singular(param.name)) \
            and param.name not in api.choices:
        return "ids", None
    if param.attrs and not annotation:
        by_attrs = class_by_attrs(ctx, param.attrs)
        if by_attrs is not None:
            return "instance", by_attrs
    return kind_of(param.name, param.annotation, param.default), None


def singular(name: str) -> str:
    return name[:-1] if name.endswith("s") and not name.endswith("ss") and len(name) > 3 else name


def class_by_name(ctx: Ctx, name: str) -> tuple[str, ClassRef] | None:
    words = snake(name).split("_")
    for class_name, ref in ctx.classes.items():
        if ref.klass.exception:
            continue
        own = snake(class_name)
        if snake(name) == own or words[-1] == own:
            return "instance", ref
        if singular(snake(name)) == own or singular(words[-1]) == own:
            return "list_of", ref
    return None


def fields_of(klass: Klass) -> list[str]:
    return [p.name for p in (klass.init.params if klass.init else [])] + list(klass.props)


def class_by_attrs(ctx: Ctx, attrs: list[str]) -> ClassRef | None:
    best, score = None, 0
    for ref in ctx.classes.values():
        if ref.klass.exception:
            continue
        overlap = len(set(attrs) & set(fields_of(ref.klass)))
        if overlap > score and overlap * 2 >= len(set(attrs)):
            best, score = ref, overlap
    return best


def _identifier(samples: ParamSamples, counter: list[int]) -> None:
    first = IDS[min(counter[0], len(IDS) - 1)]
    others = [i for i in IDS if i != first] + [UNKNOWN_ID]
    samples.values = [first, *others]
    counter[0] += 1


def samples_for(ctx: Ctx, api: ModuleApi, func: Func, *, nested: bool = False) -> list[ParamSamples] | None:
    """The samples of the parameters to pass, in order; None when a required one cannot be generated.
    Optional parameters: a literal default is passed first as itself, then varied; keyword-only ones are left out."""
    found: list[ParamSamples] = []
    counter = [0]
    times = [0]
    for position, param in enumerate(func.params):
        if param.has_default:
            optional = optional_samples(ctx, api, func, position, found)
            if optional is None:
                break
            found.append(optional)
            continue
        sample = param_sample(ctx, api, param, counter, times)
        if sample is None:
            return None
        found.append(sample)
    distinct(found)
    timed = [(s, k) for s, k in ((s, resolve(ctx, api, p)[0]) for s, p in zip(found, func.params))
             if k in ("date", "datetime")]
    for sample, kind in timed[:-1]:                     # start, end: the offsets go to the later one
        sample.values = temporal.earlier(kind, api.time, api.language)
        sample.explore = None
    return found


OTHER_WORDS = ("xyz", "def", "ghi", "jkl")


def distinct(found: list[ParamSamples]) -> None:
    """Two plain text arguments of one call get different normal values ("abc", "xyz"): a rule that compares them
    (a team cannot play itself) is not hit by every call."""
    used: set = set()
    spare = list(OTHER_WORDS)
    for sample in found:
        first = sample.values[0] if sample.values else None
        if isinstance(first, str) and not sample.identifier and first in used and spare:
            word = spare.pop(0)
            sample.values = [word] + [v for v in sample.values[1:] if v != word] + [first]
        if isinstance(first, str):
            used.add(sample.values[0])


def _tuple_sample(api: ModuleApi, param: Param, items: list[str]) -> ParamSamples | None:
    """`Point = tuple[float, float]`: the normal tuple, then one element changed at a time."""
    parts = [param_samples(f"{param.name}{i}", kind_of("", item), api.boundaries, style_of(api, param))
             for i, item in enumerate(items)]
    if any(part is None or not part.values for part in parts):
        return None
    base = [part.values[1 if part.numeric and len(part.values) > 1 and i % 2 else 0] for i, part in enumerate(parts)]
    values = [base]
    for index, part in enumerate(parts):
        for value in part.values[:3]:
            if value != base[index]:
                values.append(base[:index] + [value] + base[index + 1:])
    return ParamSamples(param.name, [{"$": "tuple", "v": v} for v in values[:6]])


def param_sample(ctx: Ctx, api: ModuleApi, param: Param, counter: list[int], times: list[int]) -> ParamSamples | None:
    from engine.coding.assist.test_evidence.objects import instance_samples, list_samples
    kind, detail = resolve(ctx, api, param)
    if kind in ("instance", "list_of"):
        if ctx.depth >= 2:
            return None
        built = instance_samples(ctx, detail, param.name) if kind == "instance" else \
            list_samples(ctx, detail, param.name, api)
        return built
    if kind == "tuple_of":
        return _tuple_sample(api, param, detail)
    if kind in temporal.TEMPORAL_KINDS:
        values = temporal.samples(kind, api.time, times[0], api.language)
        spec = temporal.explore_spec(kind, -1, api.time, api.language)
        times[0] += kind in ("date", "datetime")
        return ParamSamples(param.name, values, explore=spec)
    if kind == "text":
        bounds = {}
        for boundary in api.boundaries:
            bounds.setdefault(boundary.subject, []).append(boundary.value)
        marked = text_samples(detail, api.choices, bounds)
        if marked:
            values, edges = [t for t, _ in marked], [t for t, e in marked if e]
            palette = string_samples_marked(param.name, [b for b in api.boundaries if b.subject == param.name],
                                            valid=values[0])
            for text, edge in palette:                  # the name palette and the length limits, from the valid one
                if text not in values:
                    values.append(text)
                    if edge:
                        edges.append(text)
            values = values[:1] + [v for v in values[1:] if v in edges] + [v for v in values[1:] if v not in edges]
            return ParamSamples(param.name, values, edges=edges)
        kind = "str"
    if kind == "ids":
        return ParamSamples(param.name, [list(IDS) + ["c"], [], [IDS[0]], [IDS[0], IDS[0]]])
    choices = api.choices.get(param.name) or []
    texts = [c for c in choices if isinstance(c, str)]
    if texts and kind in ("str", "any"):
        values = texts[:MAX_CHOICES]
        values += [v for v in (texts[0].upper() if texts[0].upper() != texts[0] else texts[0].lower(), UNKNOWN_ID, "")
                   if v not in values]
        return ParamSamples(param.name, values, edges=[values[-3]] if len(values) > 3 else [],
                            choice=min(len(texts), MAX_CHOICES))
    if kind in ("str", "list") and not param.annotation and \
            any(b.subject == param.name and b.measure != "length" for b in api.boundaries):
        kind = "number"
    key_samples = {}
    keys = param.keys or list(param.options)
    if kind == "dict" and keys:
        for key in keys:
            sample = param_samples(key, kind_of(key), api.boundaries, style_of(api, param))
            if sample is not None:
                key_samples[key] = sample.values
    sample = param_samples(param.name, kind, api.boundaries, style_of(api, param), keys, key_samples)
    if sample is None:
        return None
    if sample.identifier:
        _identifier(sample, counter)
    if sample.numeric:
        style = style_of(api, param)
        integral = all(as_number(v) is not None and float(as_number(v)).is_integer() for v in sample.values)
        if style.decimal or integral and not style.floats:
            sample.explore = {"i": -1, "kind": "num", "unit": style.scale if style.decimal else "1",
                              "dec": int(style.decimal)}
    return sample


def optional_samples(ctx: Ctx, api: ModuleApi, func: Func, position: int, before: list[ParamSamples]) \
        -> ParamSamples | None:
    """A parameter with a default: its default first (the call means the same as leaving it out), then a few
    values. A text parameter also gets a part of an earlier text argument with the case changed. None: leave it and
    the following ones out (keyword-only, JavaScript options, a default that is not a literal)."""
    param = func.params[position]
    default = param.default
    literal = isinstance(default, (str, int, float, bool)) or isinstance(default, dict) and default.get("$") == "dec"
    if param.keyword_only or param.options or len(before) != position:
        return None
    if not literal:
        texts = [c for c in api.choices.get(param.name, []) if isinstance(c, str)][:4]
        if texts and position == len(before) and kind_of(param.name, param.annotation) in ("str", "any"):
            return ParamSamples(param.name, texts + [UNKNOWN_ID], choice=len(texts))   # `column=this.columns[0]`
        if param.default_none and position == len(before):
            sample = param_sample(ctx, api, param, [0], [0]) if param.annotation or param.temporal else None
            if sample is not None:
                sample.values = [None] + [v for v in sample.values if v is not None]
                sample.identifier = False
                return sample
        return None
    kind = kind_of(param.name, param.annotation, default)
    if kind == "str":
        texts = [s.values[0] for s in before if s.values and isinstance(s.values[0], str) and s.values[0]]
        values = [default] + [c for c in api.choices.get(param.name, []) if c != default][:4]
        for text in texts[:1]:
            word = re.split(r"[^A-Za-z]+", text)[0]
            if len(word) >= 3:
                values += [word.lower() if word != word.lower() else word.upper(), word]
        values += [v for v in ("abc", "") if v not in values]
        return ParamSamples(param.name, values)
    sample = param_samples(param.name, kind, api.boundaries, style_of(api, param))
    if sample is None:
        return None
    sample.values = [default] + [v for v in sample.values if v != default]
    sample.identifier = False
    return sample


__all__ = ["distinct", "ClassRef", "Ctx", "class_by_attrs", "class_by_name", "fields_of", "merged", "optional_samples",
           "param_sample", "resolve", "samples_for", "snake", "style_of"]
