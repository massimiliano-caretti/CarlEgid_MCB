"""
Operation catalogues (engine/tools/framework/operations.py) for domain tools whose operations do not all map one to
one onto a Python function, so ComputeCatalogue (compute_catalogue.py) alone cannot derive them: hull operations that
read an `args` dict, chart kinds that add a key of their own, file writers...

    operations = LazyCatalogue(lambda: {"hull": OperationSpec("...", obj({...})),
                                        **signature_specs(_plain_operations())})
    if operation == CATALOGUE: return ToolResult(catalogue_answer(self, arguments.get("args")))

  obj()              a JSON Schema object from its properties (required, closed = additionalProperties false)
  from_signature()   the OperationSpec of one function's keyword arguments (signature_schema), with descriptions
  signature_specs()  from_signature() of every function of a map
  LazyCatalogue      specs() built once, when first asked (the engine modules are imported then), optionally with
                     the "catalogue" operation of compute_catalogue.py first
  catalogue_answer() the text of operation="catalogue": one operation's summary and argument schema, or the list
"""

from __future__ import annotations

from typing import Any, Callable, Iterable, Mapping

from engine.domains.framework.compute_catalogue import CATALOGUE, CATALOGUE_SPEC, signature, signature_schema
from engine.tools.framework.operations import OperationSpec, operation_help


def obj(properties: Mapping[str, Any] | None = None, required: Iterable[str] = (), closed: bool = False) -> dict:
    """A JSON Schema object; closed: no other key accepted (only where the code really refuses or ignores extras)."""
    schema: dict[str, Any] = {"type": "object", "properties": dict(properties or {})}
    required = list(required)
    if required:
        schema["required"] = required
    if closed:
        schema["additionalProperties"] = False
    return schema


def from_signature(function: Callable, summary: str = "", describe: Mapping[str, str] | None = None,
                   extra: Mapping[str, Any] | None = None, drop: Iterable[str] = (),
                   optional: Iterable[str] = ()) -> OperationSpec:
    """
    The spec of an operation that calls `function(**args)`: its keyword arguments (signature_schema: required ones,
    simple defaults, no other key unless it takes **kwargs), descriptions for some of them, `extra` keys the tool
    reads itself, `drop` keys the tool fills in itself, `optional` required ones the tool can fill in itself.
    The summary: `summary`, else the docstring's first line, else the signature.
    """
    schema = signature_schema(function)
    properties = schema["properties"]
    for name in drop:
        properties.pop(name, None)
    gone = set(drop) | set(optional)
    schema["required"] = [key for key in schema.get("required", []) if key not in gone]
    for name, text in (describe or {}).items():
        if name in properties:
            properties[name] = {**properties[name], "description": text}
    properties.update(extra or {})
    if not schema["required"]:
        schema.pop("required")
    doc = (function.__doc__ or "").strip().split("\n")[0].strip()
    return OperationSpec(summary or doc or f"keyword arguments {{{signature(function)}}}", schema)


def signature_specs(functions: Mapping[str, Callable], summaries: Mapping[str, str] | None = None
                    ) -> dict[str, OperationSpec]:
    """from_signature() of every function of a map (summaries: one line per operation; else the docstring's)."""
    return {name: from_signature(function, (summaries or {}).get(name, "")) for name, function in functions.items()}


class LazyCatalogue:
    """An operation catalogue built when first asked (operations.py reads `specs()`)."""

    def __init__(self, build: Callable[[], Mapping[str, OperationSpec]], with_catalogue: bool = True):
        self._build = build
        self._with_catalogue = with_catalogue
        self._specs: dict[str, OperationSpec] | None = None

    def specs(self) -> dict[str, OperationSpec]:
        if self._specs is None:
            built = dict(self._build())
            self._specs = {CATALOGUE: CATALOGUE_SPEC, **built} if self._with_catalogue else built
        return self._specs


def function_catalogue(functions: Callable[[], Mapping[str, Callable]], names: Iterable[str] | None = None,
                       with_catalogue: bool = True) -> LazyCatalogue:
    """The catalogue of a map {operation: function called with **args} (names: only these operations)."""
    def build() -> dict[str, OperationSpec]:
        found = functions()
        wanted = list(names) if names is not None else list(found)
        return {name: from_signature(found[name]) for name in wanted}
    return LazyCatalogue(build, with_catalogue)


def catalogue_answer(tool: Any, args: Any) -> str:
    """operation="catalogue": the arguments of one operation (args {operation}) or the list of every operation."""
    wanted = str((args or {}).get("operation") or "").strip().lower() if isinstance(args, Mapping) else ""
    return operation_help(tool, wanted) if wanted else operation_help(tool)
