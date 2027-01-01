"""
Catalogue style for the big "operation + args" compute tools (mech_compute, phys_compute, elec_compute).

A tool with dozens of operations used to list every operation with all its arguments in its description: thousands of
tokens in every run of every agent holding it, mostly for operations a run never uses. In catalogue style the
description keeps the rules of the inputs (units...) and ONE line per COMMON operation; every other operation stays
in the `operation` enum by name only, and the model asks for its arguments with operation="catalogue" (args
{"operation": "<name>"}, or {} for the whole list). The catalogue answer is computed from the functions' signatures,
so it is always in step with the code; a hand-written hint (enum values, alternatives "a | b") is used when the tool
gives one.

    catalogue = ComputeCatalogue(operations, COMMON, HINTS)
    Tool.description = catalogue.description(header)
    Tool.input_schema["properties"]["operation"]["enum"] = ["catalogue", *COMPUTE_OPERATIONS]
    if operation == "catalogue": return ToolResult(catalogue.lookup(args))
    Tool.operations = catalogue          # the operation catalogue convention (engine/tools/framework/operations.py)

As an operation catalogue (specs()) every operation gets an OperationSpec derived from its signature: the keyword
arguments it accepts (no others unless it takes **kwargs), the required ones, the simple defaults. The call is then
validated before it runs (a missing or unknown argument is refused with the accepted list, as the signature check of
the tools did after it), and find_tools "<tool> <operation>" shows that schema.
"""

from __future__ import annotations

import inspect
from typing import Any, Callable

from engine.tools.framework.operations import OperationSpec

CATALOGUE = "catalogue"
CATALOGUE_SPEC = OperationSpec(
    "The arguments of one operation (args {operation: '<name>'}) or of all of them (args {})",
    {"type": "object", "properties": {"operation": {"type": "string", "description": "The operation to describe"}}})


def signature(function: Callable, brief: bool = False) -> str:
    """
    The keyword arguments of an operation: "name" (required), "name?" (optional), "name=default" (a short default;
    brief: every optional argument as "name?", the one-line form of the description).
    """
    parts = []
    for name, parameter in inspect.signature(function).parameters.items():
        if parameter.kind in (parameter.VAR_KEYWORD, parameter.VAR_POSITIONAL):
            parts.append("...")
        elif parameter.default is inspect.Parameter.empty:
            parts.append(name)
        elif parameter.default is None or brief:
            parts.append(f"{name}?")
        else:
            parts.append(f"{name}={parameter.default!r}" if len(repr(parameter.default)) < 20 else f"{name}?")
    return ", ".join(parts)


def _plain_default(value: Any) -> bool:
    """A default worth stating in a JSON Schema (short JSON scalar)."""
    return isinstance(value, (bool, int, float)) or (isinstance(value, str) and len(value) < 40)


def signature_schema(function: Callable) -> dict[str, Any]:
    """
    The JSON Schema of an operation's keyword arguments from its signature: properties without a type (quantities may
    be numbers or strings with units), `default` for the simple defaults, `required` for the arguments without one,
    no other argument unless the function takes **kwargs.
    """
    properties: dict[str, Any] = {}
    required: list[str] = []
    open_ended = False
    for name, parameter in inspect.signature(function).parameters.items():
        if parameter.kind == parameter.VAR_KEYWORD:
            open_ended = True
            continue
        if parameter.kind in (parameter.VAR_POSITIONAL, parameter.POSITIONAL_ONLY):
            continue
        if parameter.default is inspect.Parameter.empty:
            properties[name] = {}
            required.append(name)
        else:
            properties[name] = {"default": parameter.default} if _plain_default(parameter.default) else {}
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    if not open_ended:
        schema["additionalProperties"] = False
    return schema


class ComputeCatalogue:
    def __init__(self, operations: Callable[[], dict[str, Callable]], common: tuple[str, ...],
                 hints: dict[str, str] | None = None):
        self._operations = operations                # a factory: the engine modules are imported when needed
        self.common = common
        self.hints = dict(hints or {})
        self._specs: dict[str, OperationSpec] | None = None

    def specs(self) -> dict[str, OperationSpec]:
        """The operation catalogue (operations.py): "catalogue" and every operation, derived once from the code."""
        if self._specs is None:
            functions = self._operations()
            specs = {CATALOGUE: CATALOGUE_SPEC}
            for name, function in functions.items():
                specs[name] = OperationSpec(f"keyword arguments {{{self.hint(name, functions)}}}",
                                            signature_schema(function))
            self._specs = specs
        return self._specs

    def hint(self, name: str, functions: dict[str, Callable] | None = None, brief: bool = False) -> str:
        if name in self.hints:
            return self.hints[name]
        functions = functions if functions is not None else self._operations()
        return signature(functions[name], brief) if name in functions else ""

    def description(self, header: str) -> str:
        functions = self._operations()
        missing = [name for name in self.common if name not in functions]
        if missing:
            raise ValueError(f"common operations not implemented: {', '.join(missing)}")
        common = "; ".join(f"{name} {{{self.hint(name, functions, brief=True)}}}" for name in self.common)
        return (f"{header} Common operations (? = optional): {common}. Every other operation of the enum, or the "
                f"defaults: call operation='{CATALOGUE}' with args {{operation: '<name>'}} first.")

    def lookup(self, args: dict | None) -> str:
        """The arguments of one operation (args {operation}) or of all of them (args {})."""
        functions = self._operations()
        wanted = str((args or {}).get("operation") or "").strip().lower()
        if wanted:
            if wanted not in functions:
                return f"unknown operation {wanted!r}: one of {', '.join(functions)}"
            text = f"{wanted} {{{self.hint(wanted, functions)}}}"
            full = signature(functions[wanted])
            if wanted in self.hints and full != self.hints[wanted]:
                text += f"; every keyword argument: {full}"
            return text + (". Arguments ending in ? are optional, name=value gives the default; call the operation "
                           "with these keyword arguments.")
        return "Operations and their arguments (? = optional): " + "; ".join(
            f"{name} {{{self.hint(name, functions)}}}" for name in functions) + "."
