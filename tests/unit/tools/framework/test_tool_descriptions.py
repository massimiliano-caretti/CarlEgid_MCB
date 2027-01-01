"""
Description lint of every registered tool (docs/TOOL_MODEL.md "Writing descriptions and schemas"): a ratchet like the
structure one (tests/test_structure.py). Findings per tool:

  claim:<word>            a claim of exactness in the description ("exactly", "guaranteed", "always"...): say what
                          the code really guarantees ("computed by CarlEgid's code, deterministic; empirical model")
  undescribed:<path>      a property without a description (an enum alone does not explain itself either)
  prose-default:<path>    a property whose description states a default the schema does not declare (`default`)
  untyped-items:<path>    an array whose items have no type (or no items schema at all)
  shapeless-object:<path> an object (a property or array items) with no properties: its keys live only in prose. The
                          `args` object of a tool with an operation catalogue (operations.py) is exempt: its shape is
                          the catalogue's
  long-description        a description over DESCRIPTION_BUDGET characters (move the detail to the operation
                          catalogue, operations.py, or to the property descriptions)

tests/support/tool_description_baseline.json lists the findings accepted today. A finding that is not there fails
(a new tool or schema must be clean); a listed finding that is gone fails too until the baseline is shrunk:
`python tests/unit/tools/framework/test_tool_descriptions.py --shrink` removes the entries that are done (it never
adds one). The description agents work this list down; the baseline only shrinks.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
BASELINE = ROOT / "tests" / "support" / "tool_description_baseline.json"
DESCRIPTION_BUDGET = 1200
CLAIM = re.compile(r"\b(computed exactly|exactly|guaranteed?|guarantees|always|never wrong)\b", re.IGNORECASE)
PROSE_DEFAULT = re.compile(r"\bdefault(?:s)?\b", re.IGNORECASE)


def _shapeless(spec) -> bool:
    kinds = spec.get("type")
    is_object = kinds == "object" or (isinstance(kinds, list) and "object" in kinds)
    return is_object and not spec.get("properties") and not isinstance(spec.get("additionalProperties"), dict) and not any(
        key in spec for key in ("anyOf", "oneOf", "allOf", "$ref", "patternProperties"))


def _walk(schema, path: str, found: set[str], exempt: str = "") -> None:
    """Findings of the properties of an object schema, at every depth (array items, nested objects)."""
    if not isinstance(schema, dict):
        return
    for name, spec in (schema.get("properties") or {}).items():
        here = f"{path}.{name}" if path else name
        if not isinstance(spec, dict):
            continue
        description = str(spec.get("description") or "")
        if not description.strip():
            found.add(f"undescribed:{here}")
        elif PROSE_DEFAULT.search(description) and "default" not in spec:
            found.add(f"prose-default:{here}")
        if _shapeless(spec) and here != exempt:
            found.add(f"shapeless-object:{here}")
        _items(spec, here, found)
        _walk(spec, here, found)


def _items(spec: dict, path: str, found: set[str]) -> None:
    kinds = spec.get("type")
    if kinds != "array" and not (isinstance(kinds, list) and "array" in kinds):
        return
    items = spec.get("items")
    typed = isinstance(items, dict) and any(key in items for key in ("type", "$ref", "anyOf", "oneOf", "enum", "const"))
    if not typed:
        found.add(f"untyped-items:{path}")
    elif isinstance(items, dict):
        if _shapeless(items):
            found.add(f"shapeless-object:{path}[]")
        _walk(items, f"{path}[]", found)


def findings_of(definition, catalogue_args: str = "") -> set[str]:
    """The lint findings of one tool definition (module docstring); catalogue_args: the exempt `args` property."""
    found = {f"claim:{match.lower()}" for match in CLAIM.findall(definition.description or "")}
    if len(definition.description or "") > DESCRIPTION_BUDGET:
        found.add("long-description")
    _walk(definition.input_schema, "", found, catalogue_args)
    return found


def _catalogue_args(tool) -> str:
    from engine.tools.framework.operations import operation_keys, operation_specs

    return operation_keys(tool)[1] if operation_specs(tool) else ""


def current_findings() -> dict[str, list[str]]:
    from tests.support.registered_tools import unique_tools

    findings = {name: sorted(findings_of(tool.definition(), _catalogue_args(tool)))
                for name, tool in unique_tools().items()}
    return {name: items for name, items in sorted(findings.items()) if items}


def load_baseline() -> dict[str, list[str]]:
    return json.loads(BASELINE.read_text(encoding="utf-8"))["tools"] if BASELINE.exists() else {}


def write_baseline(tools: dict[str, list[str]]) -> None:
    BASELINE.write_text(json.dumps({
        "note": "Accepted description-lint findings per tool (tests/unit/tools/framework/test_tool_descriptions.py). "
                "The list only shrinks: fix a finding, then run `python tests/unit/tools/framework/"
                "test_tool_descriptions.py --shrink`.",
        "tools": dict(sorted(tools.items()))}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def test_no_new_description_findings_and_the_baseline_only_shrinks():
    current, baseline = current_findings(), load_baseline()
    new = {name: sorted(set(items) - set(baseline.get(name, []))) for name, items in current.items()}
    new = {name: items for name, items in new.items() if items}
    assert not new, ("description lint (see the module docstring for each finding; fix it, never add it to the "
                     f"baseline): {new}")
    done = {name: sorted(set(items) - set(current.get(name, []))) for name, items in baseline.items()}
    done = {name: items for name, items in done.items() if items}
    assert not done, ("fixed findings still in tests/support/tool_description_baseline.json: run "
                      f"`python tests/unit/tools/framework/test_tool_descriptions.py --shrink`: {done}")


def test_the_lint_sees_each_finding():
    from engine.tools.framework.definition import ToolDefinition

    definition = ToolDefinition(name="x", description="Always computed exactly. " + "y" * DESCRIPTION_BUDGET,
                                input_schema={"type": "object", "properties": {
                                    "a": {"type": "integer"},
                                    "b": {"type": "integer", "description": "Count (default 3)"},
                                    "c": {"type": "integer", "description": "Count (default 3)", "default": 3},
                                    "d": {"type": "array", "description": "Things", "items": {"type": "object",
                                          "properties": {"e": {"type": "string"}}}},
                                    "f": {"type": "array", "description": "Untyped", "items": {}},
                                    "g": {"type": "object", "description": "Keys in prose"},
                                    "args": {"type": "object", "description": "Catalogue arguments"}}})
    assert findings_of(definition, "args") == {
        "claim:always", "claim:computed exactly", "long-description", "undescribed:a", "prose-default:b",
        "undescribed:d[].e", "untyped-items:f", "shapeless-object:g"}


if __name__ == "__main__":
    if sys.argv[1:] == ["--shrink"]:
        sys.path.insert(0, str(ROOT))
        found = current_findings()
        kept = {name: sorted(set(items) & set(found.get(name, []))) for name, items in load_baseline().items()}
        write_baseline({name: items for name, items in kept.items() if items})
        print("baseline shrunk:", sum(map(len, kept.values())), "findings kept")
    elif sys.argv[1:] == ["--create"] and not BASELINE.exists():       # first run only: never overwrites
        sys.path.insert(0, str(ROOT))
        write_baseline(current_findings())
        print("baseline created")
    else:
        print("usage: test_tool_descriptions.py --shrink")
