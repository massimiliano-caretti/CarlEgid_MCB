"""
Random instances of a JSON Schema and hostile mutations of them, for the strict argument validator fuzz (T14 / AR-25).

  instance(rng, schema)        a value meant to satisfy the schema (types, enum / const, required, items, bounds,
                               lengths; anyOf / oneOf: one branch). It is a candidate: the test asks jsonschema
                               whether it really is valid (patterns, formats and combinations are not solved here).
  mutations(rng, value, schema) (label, value, must_fail) variants: a required key dropped, an unknown key under
                               additionalProperties false, a value of a type no coercion can turn into the right one,
                               NaN / Infinity for numbers, huge strings, deep nests, odd keys. must_fail: a strict
                               check has to refuse it, whatever the normalisations.
"""

from __future__ import annotations

import math
from typing import Any, Mapping

HUGE = 300_000
ODD_KEYS = ("", " ", "__proto__", "constructor", "ключ", "k" * 500, "a.b", "$ref", "null")
WEIRD_VALUES = (None, "", " ", "\x00", "e\u0301", [], {}, [[]], {"": None}, True, 0, -1, 1e308,
                -0.0, "NaN", "[1,", "{\"a\":", "true ", "0x10")


def _types(schema: Mapping[str, Any]) -> list[str]:
    kind = schema.get("type")
    if isinstance(kind, str):
        return [kind]
    if isinstance(kind, list):
        return [item for item in kind if isinstance(item, str)]
    if "properties" in schema or "required" in schema:
        return ["object"]
    if "items" in schema:
        return ["array"]
    return []


def instance(rng, schema: Any, depth: int = 0) -> Any:
    """A candidate valid value (module docstring)."""
    if not isinstance(schema, Mapping) or depth > 8:
        return "x"
    if "const" in schema:
        return schema["const"]
    if isinstance(schema.get("enum"), list) and schema["enum"]:
        return rng.choice(schema["enum"])
    for key in ("anyOf", "oneOf"):
        options = [option for option in schema.get(key) or [] if isinstance(option, Mapping)]
        if options:
            merged = {k: v for k, v in schema.items() if k not in ("anyOf", "oneOf")}
            return instance(rng, {**merged, **rng.choice(options)}, depth + 1)
    if isinstance(schema.get("allOf"), list):
        merged = dict(schema)
        for part in merged.pop("allOf"):
            if isinstance(part, Mapping):
                merged.update(part)
        return instance(rng, merged, depth + 1)
    types = [kind for kind in _types(schema) if kind != "null"] or (["null"] if "null" in _types(schema) else [])
    kind = rng.choice(types) if types else "string"
    if kind == "object":
        properties = schema.get("properties") if isinstance(schema.get("properties"), Mapping) else {}
        required = [name for name in schema.get("required") or [] if isinstance(name, str)]
        value = {name: instance(rng, properties.get(name, {}), depth + 1) for name in required}
        for name, spec in properties.items():
            if name not in value and rng.random() < 0.3:
                value[name] = instance(rng, spec, depth + 1)
        return value
    if kind == "array":
        items = schema.get("items") if isinstance(schema.get("items"), Mapping) else {}
        low = int(schema.get("minItems") or 0)
        high = max(low, min(int(schema.get("maxItems") or low + 3), low + 3))
        return [instance(rng, items, depth + 1) for _ in range(rng.randint(low, high))]
    if kind in ("integer", "number"):
        low = schema.get("minimum", schema.get("exclusiveMinimum", -50))
        high = schema.get("maximum", schema.get("exclusiveMaximum", 50))
        low, high = (float(low), float(high)) if low <= high else (float(high), float(low))
        if kind == "integer":
            start, end = math.ceil(low) + ("exclusiveMinimum" in schema), math.floor(high) - ("exclusiveMaximum" in schema)
            return rng.randint(start, end) if start <= end else int(low)
        return round(rng.uniform(low, high), 3)
    if kind == "boolean":
        return rng.random() < 0.5
    if kind == "null":
        return None
    low = int(schema.get("minLength") or 1)
    high = max(low, min(int(schema.get("maxLength") or low + 8), low + 8))
    return "".join(rng.choice("abcxyz019 ") for _ in range(rng.randint(low, high))).strip() or "a" * max(low, 1)


def _deep(depth: int, kind: str) -> Any:
    value: Any = 1
    for _ in range(depth):
        value = [value] if kind == "array" else {"k": value}
    return value


def _incompatible(types: list[str]) -> Any | None:
    """A value of a type none of `types` accepts and no coercion converts ({} for scalars, a number for objects)."""
    if not types:
        return None
    if "object" not in types:
        return {"nested": [1, 2]}
    if "array" not in types and "boolean" not in types:
        return True if "integer" not in types and "number" not in types else [True]
    return None


def mutations(rng, value: Any, schema: Mapping[str, Any], protected: tuple[str, ...] = ()) -> list[tuple[str, Any, bool]]:
    """Hostile variants of one valid object (module docstring). `protected`: keys never dropped (the operation)."""
    if not isinstance(value, dict):
        return []
    properties = schema.get("properties") if isinstance(schema.get("properties"), Mapping) else {}
    required = [name for name in schema.get("required") or [] if name in value and name not in protected]
    found: list[tuple[str, Any, bool]] = []
    if required:
        name = rng.choice(required)
        found.append((f"missing:{name}", {k: v for k, v in value.items() if k != name}, True))
    if schema.get("additionalProperties") is False:
        key = rng.choice(ODD_KEYS[1:]) + "_extra"
        found.append((f"extra:{key[:20]}", {**value, key: rng.choice(WEIRD_VALUES)}, True))
    typed = [(name, spec) for name, spec in properties.items()
             if isinstance(spec, Mapping) and name not in protected and _types(spec)
             and not any(key in spec for key in ("anyOf", "oneOf", "allOf", "enum", "const"))]
    if typed:
        name, spec = rng.choice(typed)
        wrong = _incompatible(_types(spec))
        if wrong is not None:
            found.append((f"type:{name}", {**value, name: wrong}, True))
        numeric = [kind for kind in _types(spec) if kind in ("integer", "number")]
        if numeric:
            found.append((f"nonfinite:{name}", {**value, name: rng.choice((math.nan, math.inf, -math.inf))},
                          "string" not in _types(spec)))     # a text-or-number argument takes it as the text "nan"
        if "string" in _types(spec) and "maxLength" not in spec:
            found.append((f"huge:{name}", {**value, name: "é" * HUGE}, False))
        if "array" in _types(spec):
            found.append((f"deep:{name}", {**value, name: _deep(rng.randint(50, 400), "array")}, False))
    found.append(("odd_keys", {**value, **{rng.choice(ODD_KEYS): rng.choice(WEIRD_VALUES) for _ in range(3)}},
                  schema.get("additionalProperties") is False))
    found.append(("deep_extra", {**value, "zz_deep": _deep(rng.randint(50, 400), rng.choice(("array", "object")))},
                  schema.get("additionalProperties") is False))
    return found
