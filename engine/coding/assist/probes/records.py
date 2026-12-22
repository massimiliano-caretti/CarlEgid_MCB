"""
Record-shaped inputs for the differential probe (agent.kept_behaviour_check, OFF until a GPU run).

Why. A rewrite "for speed, same results" (dedup, grouping, joins) breaks on records whose fields COLLIDE: two
customers with the same e-mail AND the same phone, a field missing, the same value spelt with other case and spaces.
The type-driven inputs of inputs.py give a `list[dict]` parameter dicts like {'abc': 3}: the function reads
`record.get("email")`, gets None every time, and the old and new versions agree on nothing at all (night trial
2026-12-20, v2/15: the probes ran, "2 probed, 0 findings", and the rewrite that emits the pair (i, j) twice when both
keys match was delivered as done; the minimal loop broke the same task the same way).

What. The constant keys the changed module (old and new text) reads from mappings - `x.get("k")`, `x["k"]` - are the
record's fields. A small population of records is built from them, by field name (an e-mail looks like one, a phone
like one, an id is an int), with every collision a dedup or a grouping can get wrong:
  r0, r1           two distinct records
  one per field    a record equal to r1 but for that field, which takes r0's value (one key collides)
  r0 again         every field collides
  a missing field  the first field None
  r0 respelt       the first text field upper-cased with spaces around it (normalisation)
Each `list[dict]`-like parameter of a changed function gets one extra case with that population (the others keep
their normal value). No model call; the old and the new version run on the same records (differential.py).
"""

from __future__ import annotations

import ast
import re

from engine.coding.assist.probes.inputs import Case, Signature, Value, _case, _collection, _mapping, lit, normal_items

MAX_KEYS = 4
SOURCE_RECORDS = "records"
MAX_RECORDS = 8
_FIELD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,40}$")
_INT_FIELD = re.compile(r"(^|_)(id|ids|count|qty|quantity|amount|cents|price|age|year|n|num|number|total|score|"
                        r"rank|index|size|level)$", re.IGNORECASE)
_DATE_FIELD = re.compile(r"(date|day|_at$|^at$|when|time)", re.IGNORECASE)


def record_keys(*sources: str | None) -> list[str]:
    """The constant string keys read from mappings in the sources, in first-seen order (at most MAX_KEYS)."""
    found: list[str] = []
    for source in sources:
        if not source:
            continue
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            key = None
            getter = isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr in ("get", "pop")
            if getter and node.args and isinstance(node.args[0], ast.Constant):
                key = node.args[0].value
            elif isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
                key = node.slice.value
            if isinstance(key, str) and _FIELD.match(key) and key not in found:
                found.append(key)
    return found[:MAX_KEYS]


def _value(key: str, index: int) -> object:
    lowered = key.lower()
    if "mail" in lowered:
        return f"user{index}@example.org"
    if any(word in lowered for word in ("phone", "tel", "mobile", "cell")):
        return f"+39 333 000 00{index:02d}"
    if _INT_FIELD.search(lowered):
        return index + 1
    if _DATE_FIELD.search(lowered):
        return f"2024-03-{index + 1:02d}"
    return f"{key}{index}"


def _record(values: dict[str, object]) -> Value:
    pairs = [(Value(lit(k), repr(k)), Value(lit(v), repr(v))) for k, v in values.items()]
    return _mapping(pairs)


def population(keys: list[str]) -> Value | None:
    """The records (a list of dicts) with every collision of the module docstring; None without keys."""
    if not keys:
        return None
    r0 = {k: _value(k, 0) for k in keys}
    r1 = {k: _value(k, 1) for k in keys}
    rows = [r0, r1]
    rows += [{**r1, k: r0[k]} for k in keys]                     # one field collides with r0
    rows.append(dict(r0))                                         # every field collides
    rows.append({**{k: _value(k, 5) for k in keys}, keys[0]: None})   # the first field missing
    text = next((k for k in keys if isinstance(r0[k], str)), None)
    if text is not None:                                          # the same value, other case and spaces
        rows.append({**{k: _value(k, 6) for k in keys}, text: f"  {str(r0[text]).upper()} "})
    rows = rows[:MAX_RECORDS]
    value = _collection("list", [_record(row) for row in rows])
    return Value(value.spec, f"[{len(rows)} records: {', '.join(keys)}; colliding fields]", value.heavy)


def _is_record_list(shape: dict | None) -> bool:
    return bool(shape) and shape.get("t") in ("list", "tuple") and (shape.get("of") or {}).get("t") == "dict"


def record_cases(signature: Signature, function: str, keys: list[str]) -> list[Case]:
    """One case per list-of-dict parameter: the population there, the normal value for the others."""
    records = population(keys)
    if records is None or signature.skip_reason:
        return []
    params = signature.generated
    base = {p.name: normal_items(p.shape, 3)[i % 3] for i, p in enumerate(params)}
    cases = []
    for param in params:
        if _is_record_list(param.shape):
            values = dict(base)
            values[param.name] = records
            case = _case(function, signature, values, param.name)
            case.source = SOURCE_RECORDS          # never "typed": a crash on these made-up records is never blocking
            cases.append(case)
    return cases
