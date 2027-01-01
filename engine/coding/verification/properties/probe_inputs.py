"""
Inputs of the property checks (LAB-3): copied beside probe_script.py into the chat's scratch folder as
carlegid_probe_inputs.py and imported by it; standard library only.

values_for(type, ...)       edge cases first, then seeded random values of a parameter's type (typing generics,
                            Optional / Union, Literal, Enum, dataclasses built from their fields' types)
by_name(name, ...)          an unannotated parameter: its name says the type (NAME_HINTS of cues.py, given in the spec),
                            else a mixed pool
examples_for / class_examples   the argument tuples of a function: ordinary inputs, or one input class ("empty",
                            "negative", "invalid" of a family: dates, JSON, numbers...) one parameter at a time
big_input(required, size)   the input of a performance bound ("for 10,000 items")
"""

from __future__ import annotations

import collections.abc as abc
import contextlib
import dataclasses
import datetime as dt
import enum
import inspect
import random
import re
import types
import typing

UTC = dt.timezone.utc


def tz(hours: int, minutes: int = 0) -> dt.timezone:
    return dt.timezone(dt.timedelta(hours=hours, minutes=minutes if hours >= 0 else -minutes))


DATE_STRINGS = ["2024-03-10T12:30:00+02:00", "2024-03-10T12:30:00Z", "2024-01-01T00:00:00+00:00",
                "2024-07-01 08:15:00", "2024-02-29", "1999-12-31T23:59:59-05:00"]
STRINGS = ["", "a", "Hello World", "  padded  ", "àéîõü", "日本語", "a-b_c d", "MiXeD Case", "123", "x" * 40,
           "line\nbreak", "Ünïcödé Ça", "emoji 🙂", '{"a": 1}', "a < b & c"] + DATE_STRINGS[:3]
INTS = [0, 1, -1, 2, 7, -13, 100, 1000, 2 ** 31 - 1, -(2 ** 31)]
FLOATS = [0.0, 1.0, -1.0, 0.5, -2.75, 1e-9, 3.14159, 1e6]
DATETIMES = [dt.datetime(2024, 3, 10, 12, 30, tzinfo=UTC), dt.datetime(2024, 3, 10, 12, 30, tzinfo=tz(2)),
             dt.datetime(2024, 10, 27, 1, 30, tzinfo=tz(-5)), dt.datetime(2024, 3, 10, 12, 30),
             dt.datetime(1970, 1, 1, tzinfo=UTC), dt.datetime(2024, 12, 31, 23, 59, 59, 999999, tzinfo=tz(5, 30)),
             dt.datetime(2000, 2, 29, 6, 0)]
DATES = [dt.date(2024, 2, 29), dt.date(1970, 1, 1), dt.date(2024, 12, 31), dt.date(1999, 1, 1)]
MALFORMED = {"date": ["not a date", "2024-13-45", "2024-02-30", "31/02/2024", ""],
             "json": ["{", "{'a': 1}", "[1,", "", "nope"],
             "number": ["abc", "1.2.3", "", "--1", "1e"],
             "email": ["no-at-sign", "a@", "@b.com", "", "a b@c.d"],
             "url": ["not a url", "http//x", "://", "", "ftp:/x"],
             "": ["", "abc", "not valid", "{", "2024-13-45"]}
CLASS_VALUES = {
    "empty": {"str": [""], "list": [[]], "dict": [{}], "bytes": [b""], "tuple": [()], "set": [set()],
              "*": ["", [], {}]},
    "none": {"*": [None]},
    "negative": {"int": [-1, -100, -(2 ** 31)], "float": [-0.5, -1e6], "*": [-1, -2.5]},
    "zero": {"int": [0], "float": [0.0], "*": [0, 0.0]},
    "unicode": {"str": ["àèìòù", "日本語テキスト", "emoji 🙂👍", "Ça va? Ünïcödé", "zero​width"],
                "*": ["àèìòù", "日本語"]},
    "whitespace": {"str": [" ", "   ", "\t\n", "  x  "], "*": [" ", "\t\n"]},
    "large": {"int": [10 ** 18, 2 ** 63], "float": [1e308], "str": ["x" * 100_000], "list": [list(range(100_000))],
              "*": [10 ** 18, "x" * 100_000]},
}
NAMED_TYPES = {"int": int, "str": str, "float": float, "bool": bool, "list": list, "dict": dict, "bytes": bytes,
               "datetime": dt.datetime, "date": dt.date, "tuple": tuple, "set": set}



def random_string(rng: random.Random) -> str:
    alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 -_.,àéü"
    return "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 16)))


def base_kind(tp) -> str:
    origin = typing.get_origin(tp) or tp
    for name, kind in ((str, "str"), (bool, "bool"), (int, "int"), (float, "float"), (bytes, "bytes"),
                       (dt.datetime, "datetime"), (dt.date, "date"), (dict, "dict"), (tuple, "tuple"),
                       (set, "set"), (frozenset, "set"), (list, "list")):
        if origin is name:
            return kind
    if origin in (abc.Mapping, abc.MutableMapping):
        return "dict"
    if origin in (abc.Sequence, abc.MutableSequence, abc.Iterable, abc.Collection, abc.Iterator):
        return "list"
    return "*"


def values_for(tp, rng: random.Random, name: str, hints: list, depth: int = 0) -> list:
    """Values of a parameter: edge cases first, then seeded random ones ([] = none could be made)."""
    if isinstance(tp, str):
        tp = NAMED_TYPES.get(tp.split("[")[0].strip())
    if tp is None or tp is inspect.Parameter.empty or tp is typing.Any:
        return by_name(name, rng, hints, depth)
    origin, args = typing.get_origin(tp), typing.get_args(tp)
    if origin is typing.Union or (hasattr(types, "UnionType") and isinstance(tp, getattr(types, "UnionType"))):
        pool = []
        for arm in args:
            pool += [None] if arm is type(None) else values_for(arm, rng, name, hints, depth)[:8]
        return pool
    if origin is typing.Literal:
        return list(args)
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return list(tp)
    if isinstance(tp, type) and dataclasses.is_dataclass(tp):
        return instances_of(tp, rng, hints, depth)
    kind = base_kind(tp)
    if kind == "bool":
        return [True, False]
    if kind == "int":
        return INTS + [rng.randint(-1000, 1000) for _ in range(6)]
    if kind == "float":
        return FLOATS + [round(rng.uniform(-1e3, 1e3), 3) for _ in range(6)]
    if kind == "str":
        return STRINGS + [random_string(rng) for _ in range(6)]
    if kind == "bytes":
        return [b"", b"abc", bytes(range(10)), "àé".encode()] + [rng.randbytes(8) if hasattr(rng, "randbytes")
                                                                 else b"xyz"]
    if kind == "datetime":
        return DATETIMES + [dt.datetime(rng.randint(1971, 2037), rng.randint(1, 12), rng.randint(1, 28),
                                        rng.randint(0, 23), rng.randint(0, 59), tzinfo=rng.choice([None, UTC, tz(1)]))
                            for _ in range(5)]
    if kind == "date":
        return DATES + [dt.date(rng.randint(1971, 2037), rng.randint(1, 12), rng.randint(1, 28)) for _ in range(4)]
    if depth >= 2:
        return []
    if kind in ("list", "set", "tuple"):
        if kind == "tuple" and args and args[-1] is not Ellipsis:
            columns = [values_for(arm, rng, name, hints, depth + 1) for arm in args]
            if any(not column for column in columns):
                return []
            return [tuple(column[(i + j) % len(column)] for j, column in enumerate(columns)) for i in range(8)]
        element = args[0] if args else int
        pool = values_for(element, rng, name, hints, depth + 1)
        if not pool:
            return []
        lists = [[], [pool[0]], [pool[1 % len(pool)], pool[0], pool[1 % len(pool)]]]
        lists += [[rng.choice(pool) for _ in range(rng.randint(2, 8))] for _ in range(7)]
        with contextlib.suppress(TypeError):
            lists.append(sorted(lists[-1]))
            lists.append(sorted(lists[-2], reverse=True))
        if kind == "set":
            return [set(item) for item in lists if all(_hashable(x) for x in item)]
        return [tuple(item) for item in lists] if kind == "tuple" else lists
    if kind == "dict":
        keys = values_for(args[0] if args else str, rng, name, hints, depth + 1)
        vals = values_for(args[1] if len(args) > 1 else int, rng, name, hints, depth + 1)
        keys = [key for key in keys if _hashable(key)]
        if not keys or not vals:
            return []
        return [{}, {keys[1 % len(keys)]: vals[0]}] + [
            {rng.choice(keys): rng.choice(vals) for _ in range(rng.randint(1, 5))} for _ in range(6)]
    return []


def instances_of(cls, rng: random.Random, hints: list, depth: int) -> list:
    """Instances of a dataclass from values of its fields' types ([] when a field has none, or deeper than 2)."""
    if depth >= 2:
        return []
    try:
        resolved = typing.get_type_hints(cls)
    except Exception:
        resolved = {}
    fields = [item for item in dataclasses.fields(cls) if item.init]
    columns = [values_for(resolved.get(item.name, item.type), rng, item.name, hints, depth + 1) for item in fields]
    if any(not column for column in columns):
        return []
    made = []
    for i in range(10):
        try:
            made.append(cls(**{item.name: column[(i + j) % len(column)]
                               for j, (item, column) in enumerate(zip(fields, columns))}))
        except Exception:
            continue
    return made


def _hashable(value) -> bool:
    try:
        hash(value)
        return True
    except TypeError:
        return False


def by_name(name: str, rng: random.Random, hints: list, depth: int) -> list:
    for pattern, kind in hints:
        if re.search(pattern, name or "", re.IGNORECASE):
            if kind == "list_str":
                return values_for(typing.List[str], rng, "", [], depth)
            if kind == "list":
                return values_for(typing.List[int], rng, "", [], depth)
            return values_for(NAMED_TYPES[kind], rng, "", [], depth)
    return (INTS[:4] + STRINGS[:6] + [[], [3, 1, 2], ["b", "a"], {}, {"a": 1}, None, 2.5] + DATETIMES[:2]
            + DATE_STRINGS[:2])


def parameters(func, hints_table: list) -> tuple[list, list]:
    """(required parameters [(name, type)], all names); types from the hints, else the default's type, else None."""
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return [], []
    try:
        resolved = typing.get_type_hints(func)
    except Exception:
        resolved = {}
    required = []
    for param in signature.parameters.values():
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD) or param.default is not param.empty:
            continue
        annotation = resolved.get(param.name, param.annotation)
        required.append((param.name, None if annotation is param.empty else annotation))
    return required, list(signature.parameters)


def examples_for(required: list, rng: random.Random, hints: list, limit: int) -> list[tuple] | None:
    """Argument tuples (None: a parameter has no value we can make)."""
    if not required:
        return [()]
    pools = [values_for(tp, rng, name, hints) for name, tp in required]
    if any(not pool for pool in pools):
        return None
    count = min(limit, max(len(pool) for pool in pools) + 6)
    rows = []
    for i in range(count):
        rows.append(tuple(pool[(i + 3 * j) % len(pool)] if i < len(pool) else rng.choice(pool)
                          for j, pool in enumerate(pools)))
    return rows


def class_examples(required: list, cls: str, family: str, rng: random.Random, hints: list,
                   exception: str = "") -> list[tuple] | None:
    """Arguments of an input class ("empty", "invalid"...): one parameter at a time takes the class, the others their
    first ordinary value. "invalid" keeps the declared type: malformed text (of the family the requirement names:
    dates, JSON, numbers...) for a text or unannotated parameter; a value of another type only for a parameter of
    another type, or when the requirement names TypeError. None: no value of that class fits."""
    if not required:
        return None
    pools = [values_for(tp, rng, name, hints) for name, tp in required]
    rows = []
    for index, (name, tp) in enumerate(required):
        kind = base_kind(tp) if tp is not None else "*"
        if cls == "invalid":
            values = list(MALFORMED.get(family) or MALFORMED[""]) if kind in ("str", "*") else []
            if kind not in ("str", "*") or exception == "TypeError":
                values += [None, 42 if kind in ("str", "list", "dict", "datetime", "date", "bytes") else "abc"]
        elif cls == "any":
            values = list(pools[index])
        else:
            table = CLASS_VALUES.get(cls) or {}
            values = list(table.get(kind) or table.get("*") or [])
        for value in values:
            rows.append(tuple(value if j == index else (pools[j][0] if pools[j] else None)
                              for j in range(len(required))))
    return rows or None


def big_input(required: list, size: int, rng: random.Random, hints: list):
    if not size:
        rows = examples_for(required, rng, hints, 12)
        return max(rows, key=lambda row: len(repr(row))) if rows else None
    values = []
    for index, (name, tp) in enumerate(required):
        kind = base_kind(tp) if tp is not None else by_name_kind(name, hints)
        if index == 0:
            if kind == "str":
                values.append("".join(rng.choice("abcdefghij ") for _ in range(size)))
            elif kind == "int":
                values.append(size)
            elif kind == "dict":
                values.append({f"k{i}": i for i in range(size)})
            else:
                values.append([rng.randint(0, size) for _ in range(size)])
        else:
            pool = values_for(tp, rng, name, hints)
            if not pool:
                return None
            values.append(pool[0])
    return tuple(values)


def by_name_kind(name: str, hints: list) -> str:
    for pattern, kind in hints:
        if re.search(pattern, name or "", re.IGNORECASE):
            return {"list_str": "list"}.get(kind, kind)
    return "list"
