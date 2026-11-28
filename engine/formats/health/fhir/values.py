"""FHIR data types in words: codings, concepts, quantities, periods, ranges and value[x] choices."""

from __future__ import annotations

from typing import Any


from engine.formats.health.fhir.read import SYSTEMS


# --------------------------------------------------------------------------- #
# Values in words
# --------------------------------------------------------------------------- #

def as_list(value: Any) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _first(value: Any) -> Any:
    items = as_list(value)
    return items[0] if items else None


def _system(url: str) -> str:
    if not url:
        return ""
    return SYSTEMS.get(url, url.rstrip("/").rsplit("/", 1)[-1])


def coding(value: Any) -> str:
    if not isinstance(value, dict):
        return str(value or "")
    display, code = value.get("display") or "", value.get("code") or ""
    system = _system(value.get("system") or "")
    detail = ", ".join(p for p in (str(code), system) if p)
    if display:
        return f"{display} [{detail}]" if detail else str(display)
    return detail


def concept(value: Any) -> str:
    """A CodeableConcept (or an R5 CodeableReference with a concept) in words."""
    if isinstance(value, list):
        return "; ".join(concept(v) for v in value if v)
    if not isinstance(value, dict):
        return str(value or "")
    if "concept" in value and isinstance(value["concept"], dict):
        return concept(value["concept"])
    codings = [c for c in as_list(value.get("coding")) if isinstance(c, dict)]
    text = value.get("text") or ""
    if text:
        first = codings[0] if codings else {}
        detail = ", ".join(str(p) for p in (first.get("code"), _system(first.get("system") or "")) if p)
        return f"{text} [{detail}]" if detail else str(text)
    return "; ".join(c for c in (coding(c) for c in codings) if c)


def quantity(value: Any) -> str:
    if not isinstance(value, dict):
        return str(value or "")
    number = value.get("value")
    unit = value.get("unit") or value.get("code") or ""
    comparator = value.get("comparator") or ""
    return f"{comparator}{number if number is not None else '?'} {unit}".strip()


def period(value: Any) -> str:
    if not isinstance(value, dict):
        return str(value or "")
    start, end = value.get("start", ""), value.get("end", "")
    return f"{start} to {end}" if start and end else (f"from {start}" if start else (f"until {end}" if end else ""))


def _range(value: dict) -> str:
    low, high = value.get("low"), value.get("high")
    text = f"{quantity(low) if low else ''}-{quantity(high) if high else ''}".strip("-")
    return text or value.get("text", "")


def choice(resource: dict, prefix: str) -> str:
    """value[x], effective[x], onset[x]... in words."""
    for key, value in resource.items():
        if not key.startswith(prefix) or len(key) == len(prefix) or not key[len(prefix)].isupper():
            continue
        kind = key[len(prefix):]
        if kind in ("Quantity", "Age", "Duration", "Count", "Distance", "Money", "SimpleQuantity"):
            return quantity(value)
        if kind in ("CodeableConcept", "Coding"):
            return concept(value) if kind == "CodeableConcept" else coding(value)
        if kind == "Period":
            return period(value)
        if kind == "Range":
            return _range(value)
        if kind == "Ratio":
            return f"{quantity(value.get('numerator'))} / {quantity(value.get('denominator'))}"
        if kind == "SampledData":
            data = str(value.get("data", ""))
            return f"sampled data ({len(data.split())} values every {value.get('period', '?')} ms)"
        if kind == "Attachment":
            return f"attachment {value.get('contentType', '')} {value.get('title', '')}".strip()
        if kind == "Reference":
            return value.get("display") or value.get("reference", "")
        if kind == "Boolean":
            return "yes" if value is True or value == "true" else "no"
        if isinstance(value, (str, int, float)):
            return str(value)
    return ""
