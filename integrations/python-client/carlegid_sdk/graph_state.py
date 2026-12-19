"""
The typed shared state of a graph (carlegid_sdk.graph): its schema, checked before a run starts, after every step and
on every edit a person makes at a pause.

    class Review(TypedDict, total=False):      # a TypedDict (required / optional keys as declared)
        topic: str
        plan: str
        tries: int

    @dataclass
    class Review:                              # or a dataclass (a field with a default is optional)
        topic: str
        plan: str = ""

    {"topic": str, "plan": str}                # or a plain mapping (every key optional)

Types understood: str, int, float (an int is accepted), bool, None, Any, list[X], dict[str, X], X | None / Optional,
Union, Literal, a nested TypedDict. Anything else is refused when the graph is built: the state is saved as JSON
after every step, so it holds JSON values only (a tuple, a set, an object would not come back as it was).
A key the schema does not declare is refused (a typo never adds a silent key); a value of the wrong type is refused
with its path ("plan.steps[2]: expected str, got int").
"""

from __future__ import annotations

import dataclasses
import json
import math
import types
import typing
from typing import Any, Literal, Union

JSON_SCALARS = (str, int, float, bool, type(None))


class GraphStateError(ValueError):
    """A state, an update or an edit that breaks the graph's state schema; .problems lists every reason."""

    def __init__(self, problems: list[str]):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems) if self.problems else "invalid state")


# --------------------------------------------------------------------------- #
# Reading a schema
# --------------------------------------------------------------------------- #

def _is_typeddict(value: Any) -> bool:
    return isinstance(value, type) and issubclass(value, dict) and hasattr(value, "__required_keys__")


def _hints(owner: Any) -> dict[str, Any]:
    try:
        return typing.get_type_hints(owner)
    except Exception as exc:                               # a forward reference that cannot be resolved
        raise GraphStateError([f"state schema {getattr(owner, '__name__', owner)!r}: {exc}"]) from exc


def _type_name(annotation: Any) -> str:
    if annotation is type(None):
        return "None"
    if isinstance(annotation, type) and typing.get_origin(annotation) is None:
        return annotation.__name__
    return str(annotation).replace("typing.", "")


def _check_annotation(annotation: Any, where: str, problems: list[str]) -> None:
    """Refuses an annotation whose values are not JSON values (see the module docstring)."""
    if annotation is Any or annotation in JSON_SCALARS or annotation in (list, dict):
        return
    if _is_typeddict(annotation):
        for name, inner in _hints(annotation).items():
            _check_annotation(inner, f"{where}.{name}", problems)
        return
    origin, args = typing.get_origin(annotation), typing.get_args(annotation)
    if origin is Literal:
        if not all(isinstance(arg, JSON_SCALARS) for arg in args):
            problems.append(f"{where}: Literal values must be JSON scalars")
        return
    if origin in (Union, types.UnionType):
        for arg in args:
            _check_annotation(arg, where, problems)
        return
    if origin is list and len(args) == 1:
        _check_annotation(args[0], f"{where}[]", problems)
        return
    if origin is dict and len(args) == 2:
        if args[0] is not str:
            problems.append(f"{where}: dict keys must be str (JSON object keys)")
        _check_annotation(args[1], f"{where}{{}}", problems)
        return
    problems.append(f"{where}: {_type_name(annotation)} is not a JSON type (use str, int, float, bool, None, list, "
                    "dict, Literal, a union or a TypedDict)")


@dataclasses.dataclass(frozen=True)
class StateSchema:
    """The keys of the state, their types and which ones are required."""
    name: str
    fields: dict[str, Any]
    required: frozenset[str]
    defaults: dict[str, Any]
    model: Any = None                                      # the dataclass the nodes receive (None: a dict)

    @classmethod
    def of(cls, spec: Any) -> "StateSchema":
        """The schema of a TypedDict, a dataclass, a {key: type} mapping or a StateSchema (GraphStateError)."""
        if isinstance(spec, StateSchema):
            return spec
        if _is_typeddict(spec):
            schema = cls(spec.__name__, _hints(spec), frozenset(spec.__required_keys__), {})
        elif dataclasses.is_dataclass(spec) and isinstance(spec, type):
            hints, required, defaults = _hints(spec), set(), {}
            for item in dataclasses.fields(spec):
                if item.default is not dataclasses.MISSING:
                    defaults[item.name] = item.default
                elif item.default_factory is not dataclasses.MISSING:        # type: ignore[misc]
                    defaults[item.name] = item.default_factory()             # type: ignore[misc]
                else:
                    required.add(item.name)
            schema = cls(spec.__name__, {item.name: hints[item.name] for item in dataclasses.fields(spec)},
                         frozenset(required), defaults, spec)
        elif isinstance(spec, dict) and all(isinstance(key, str) for key in spec):
            schema = cls("state", dict(spec), frozenset(), {})
        else:
            raise GraphStateError(["the state schema must be a TypedDict, a dataclass or a {key: type} mapping"])
        problems: list[str] = []
        for key, annotation in schema.fields.items():
            _check_annotation(annotation, key, problems)
        for key, value in schema.defaults.items():
            problems += _value_problems(value, schema.fields[key], key)
        if problems:
            raise GraphStateError(problems)
        return schema

    # -- checks -------------------------------------------------------------

    def validate(self, state: Any, *, partial: bool = False) -> dict[str, Any]:
        """A copy of the state (a dict, or an instance of the dataclass) as checked JSON values; GraphStateError."""
        if self.model is not None and isinstance(state, self.model):
            state = dataclasses.asdict(state)
        if not isinstance(state, dict):
            raise GraphStateError([f"the state must be a dict, got {type(state).__name__}"])
        problems = [f"{key}: not a key of the state schema {self.name}" for key in state if key not in self.fields]
        for key, value in state.items():
            if key in self.fields:
                problems += _value_problems(value, self.fields[key], key)
        if not partial:
            problems += [f"{key}: required by the state schema {self.name}" for key in sorted(self.required - set(state))]
        if problems:
            raise GraphStateError(problems)
        return json.loads(json.dumps(state, allow_nan=False))      # a copy no node can change behind the graph

    def initial(self, state: Any) -> dict[str, Any]:
        """The first state of a run: the defaults of the schema, then the given values (checked in full)."""
        values = dict(self.defaults)
        values.update(self.validate(state, partial=True))
        return self.validate(values)

    def merge(self, state: dict[str, Any], update: Any) -> dict[str, Any]:
        """The state after a step: its update (None, a partial dict, or a whole dataclass instance) applied."""
        if update is None:
            return state
        if self.model is not None and isinstance(update, self.model):
            return self.validate(update)
        changes = self.validate(update, partial=True)
        return self.validate({**state, **changes})

    def view(self, state: dict[str, Any]) -> Any:
        """What a node receives: a copy of the state (an instance of the dataclass when the schema is one)."""
        copy = json.loads(json.dumps(state))
        return self.model(**copy) if self.model is not None else copy

    def json_schemas(self, keys: Any) -> dict[str, Any]:
        """The JSON Schema of each of these keys (json_schema): what a form checks an edit against."""
        return {key: json_schema(self.fields[key]) for key in keys if key in self.fields}

    def describe(self) -> dict[str, Any]:
        """The schema as plain data (part of the graph's digest: a changed schema is a changed graph)."""
        return {"name": self.name, "fields": {key: _type_name(value) for key, value in sorted(self.fields.items())},
                "required": sorted(self.required)}


# --------------------------------------------------------------------------- #
# A type as a JSON Schema (the web card of a pause checks an edit with it as _value_problems does)
# --------------------------------------------------------------------------- #

def json_schema(annotation: Any) -> dict[str, Any]:
    """The JSON Schema of a type the state accepts: {} for Any, integer for int (never a bool), number for float."""
    if annotation is Any:
        return {}
    scalars = {type(None): "null", bool: "boolean", int: "integer", float: "number", str: "string",
               list: "array", dict: "object"}
    if annotation in scalars:
        return {"type": scalars[annotation]}
    if _is_typeddict(annotation):
        hints = _hints(annotation)
        return {"type": "object", "properties": {key: json_schema(value) for key, value in hints.items()},
                "required": sorted(annotation.__required_keys__), "additionalProperties": False}
    origin, args = typing.get_origin(annotation), typing.get_args(annotation)
    if origin is Literal:
        return {"enum": list(args)}
    if origin in (Union, types.UnionType):
        return {"anyOf": [json_schema(arg) for arg in args]}
    if origin is list:
        return {"type": "array", "items": json_schema(args[0])}
    if origin is dict:
        return {"type": "object", "additionalProperties": json_schema(args[1])}
    return {}


# --------------------------------------------------------------------------- #
# Checking a value
# --------------------------------------------------------------------------- #

def _value_problems(value: Any, annotation: Any, where: str) -> list[str]:
    """Why the value does not match the annotation ([] = it does)."""
    if annotation is Any:
        return [] if _json_value(value) else [f"{where}: not a JSON value ({type(value).__name__})"]
    if annotation is type(None):
        return [] if value is None else [f"{where}: expected None, got {type(value).__name__}"]
    if annotation is bool:
        return [] if isinstance(value, bool) else [f"{where}: expected bool, got {type(value).__name__}"]
    if annotation is int:
        ok = isinstance(value, int) and not isinstance(value, bool)
        return [] if ok else [f"{where}: expected int, got {type(value).__name__}"]
    if annotation is float:
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        return [] if ok else [f"{where}: expected a finite float, got {type(value).__name__}"]
    if annotation is str:
        return [] if isinstance(value, str) else [f"{where}: expected str, got {type(value).__name__}"]
    if _is_typeddict(annotation):
        return _typeddict_problems(value, annotation, where)
    origin, args = typing.get_origin(annotation), typing.get_args(annotation)
    if origin is Literal:
        return [] if any(value == arg and type(value) is type(arg) for arg in args) else \
            [f"{where}: expected one of {list(args)}, got {value!r}"[:300]]
    if origin in (Union, types.UnionType):
        if any(not _value_problems(value, arg, where) for arg in args):
            return []
        return [f"{where}: expected {_type_name(annotation)}, got {type(value).__name__}"]
    if annotation is list or origin is list:
        if not isinstance(value, list):
            return [f"{where}: expected a list, got {type(value).__name__}"]
        inner = args[0] if args else Any
        return [problem for index, item in enumerate(value) for problem in _value_problems(item, inner, f"{where}[{index}]")]
    if annotation is dict or origin is dict:
        if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
            return [f"{where}: expected a dict with str keys, got {type(value).__name__}"]
        inner = args[1] if len(args) == 2 else Any
        return [problem for key, item in value.items() for problem in _value_problems(item, inner, f"{where}.{key}")]
    return [f"{where}: unsupported type {_type_name(annotation)}"]


def _typeddict_problems(value: Any, annotation: Any, where: str) -> list[str]:
    if not isinstance(value, dict):
        return [f"{where}: expected {annotation.__name__}, got {type(value).__name__}"]
    hints = _hints(annotation)
    problems = [f"{where}.{key}: not a key of {annotation.__name__}" for key in value if key not in hints]
    problems += [f"{where}.{key}: required by {annotation.__name__}" for key in sorted(annotation.__required_keys__ - set(value))]
    for key, item in value.items():
        if key in hints:
            problems += _value_problems(item, hints[key], f"{where}.{key}")
    return problems


def _json_value(value: Any) -> bool:
    try:
        json.dumps(value, allow_nan=False)
        return True
    except (TypeError, ValueError):
        return False
