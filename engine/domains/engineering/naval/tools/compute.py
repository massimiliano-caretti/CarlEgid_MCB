"""The NavalComputeTool tool."""

from __future__ import annotations

import asyncio


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.engineering.naval import tool_specs
from engine.domains.framework.compute_catalogue import CATALOGUE
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.framework.operation_specs import catalogue_answer
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.naval.tools.common import (
    HULL_OPERATIONS,
    _errors,
    _input_path,
    _loaded_hull,
    _plain_operations,
    _result,
    compute,
)


COMPUTE_OPERATIONS = tuple(HULL_OPERATIONS) + (
    "free_surface", "holtrop", "savitsky", "friction", "hull_speed", "froude_scale", "power_chain", "crouch",
    "electric", "sail_ratios", "rig", "sail_balance", "plate", "stiffener", "ply", "laminate", "wave_spectrum",
    "encounter", "natural_periods", "accelerations", "anchor", "wind_load", "tonnage", "rcd_category", "weights",
    "ownership", "develop", "nest")


class NavalComputeTool(DomainTool):
    name = "naval_compute"
    group = "science"
    read_only = True                    # computes only (reads an offsets CSV when given): nothing written or sent
    path_scope = "file_read"
    description = (
        "Naval architecture numbers computed by CarlEgid's code (deterministic, numpy in-process): hull forms and "
        "offsets, hydrostatics, curves, Bonjean, trim equilibrium, GZ curves with the IMO 2008 criteria, loading and "
        "damage conditions, resistance (Holtrop & Mennen and Savitsky empirical methods, ITTC-57, Froude scaling), "
        "power chain, Crouch's empirical formula, electric boats, sailing ratios and balance, plating (Roark's "
        "coefficients), stiffeners, laminates, wave spectra and motions, anchoring, wind loads, tonnage, RCD "
        "categories, weights, ownership costs, plate development and nesting. Use it instead of estimating; charts: "
        "naval_plot; DXF / CSV files: naval_files. Quantities with units ('12 kn', '8.5 m', '2.4 t', '25 kPa'); a "
        "bare number is SI and reported as assumed. Hull operations take args.hull (generated form or offsets "
        "table) or an offsets CSV as `path`. Each operation's arguments: operation='catalogue' with args "
        "{operation: '<name>'}. The result lists the inputs understood, an independent check where one exists and "
        "ATTENTION lines for warnings and failed criteria; empirical methods are approximations within their "
        "validity ranges. Writes nothing.")
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": [CATALOGUE, *COMPUTE_OPERATIONS],
                      "description": "The computation ('catalogue': the arguments of one operation)"},
        "args": {"type": "object", "description": "The operation's keyword arguments (operation='catalogue')"},
        "path": {"type": "string", "description": "Offsets CSV of the hull (hull operations only)"}},
        "required": ["operation"]}
    operations = tool_specs.compute_catalogue(_plain_operations)
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Naval architecture computation: {operation}", operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation == CATALOGUE:
            return ToolResult(catalogue_answer(self, arguments.get("args")))
        if operation not in COMPUTE_OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(COMPUTE_OPERATIONS)}")
        args = dict(arguments.get("args") if isinstance(arguments.get("args"), dict) else {})
        await context.status(msg("Naval architecture: computing {operation}", operation=operation.replace("_", " ")))
        try:
            path = _input_path(arguments, context)
            if path is not None and operation not in HULL_OPERATIONS:
                return ToolResult.failure("path (an offsets CSV) is used only by the hull operations")
            loaded = await asyncio.to_thread(_loaded_hull, path, args)
            data, inputs = await asyncio.to_thread(compute, operation, args, loaded)
        except _errors() as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result(f"naval {operation}", data, inputs)
