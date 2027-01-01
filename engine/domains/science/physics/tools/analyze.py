"""The PhysAnalyzeTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.science.chemistry.tools import _existing, _nested_paths
from engine.domains.science.physics import tool_specs
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.physics.tools.common import (
    ERRORS,
    _format_dependencies,
    _helper_failure,
    _is_helper_format,
    _require,
    _result,
    _table_data,
)


def _columns_fit(args: dict, context: ToolContext) -> dict:
    from engine.domains.science.physics import experiment

    table, x, y, sy, sx = _table_data(args, context)
    result = experiment.fit(x, y, sy, sx, str(args.get("model") or "linear"), int(args.get("degree", 2)),
                            args.get("expression"), args.get("parameters"), args.get("p0"))
    return {**table, **result}


ANALYZE_OPERATIONS = ("columns", "fit_file", "audio", "fringes", "measure", "digitize", "tracker", "fits", "data_file")


def _analyze(operation: str, args: dict, context: ToolContext) -> Any:
    from engine.domains.science.physics import experiment, signals

    if operation == "measure":
        return signals.measure(args.get("points_px") or [], args.get("reference_px") or [],
                               float(args.get("reference_length", 1.0)), str(args.get("unit") or "m"))
    path = _existing(args.get("path"), context)
    if operation == "columns":
        table = experiment.read_columns(path)
        return {"file": str(path), "columns": table["header"], "rows": table["rows"],
                "first_rows": [[float(table["columns"][c][i]) for c in table["header"]]
                               for i in range(min(5, table["rows"]))]}
    if operation == "fit_file":
        return _columns_fit({**args, "path": str(path)}, context)
    if operation == "audio":
        return signals.audio(path, float(args.get("start_s", 0.0)), args.get("duration_s"),
                             int(args.get("peaks", 6)), float(args.get("min_frequency_Hz", 20.0)))
    if operation == "fringes":
        return signals.fringes(path, str(args.get("direction") or "horizontal"), args.get("band"),
                               args.get("metres_per_pixel"), args.get("wavelength_nm"), args.get("screen_m"))
    if operation == "digitize":
        return signals.digitize(path, args.get("x_calibration") or [], args.get("y_calibration") or [],
                                args.get("points_px"), args.get("colour"), int(args.get("tolerance", 40)),
                                bool(args.get("x_log")), bool(args.get("y_log")), int(args.get("samples", 100)))
    if operation == "tracker":
        return signals.tracker(path)
    if operation == "fits":
        from engine.formats.scientific_files.fits import describe

        text, _files = describe(path, None)
        return {"file": str(path), "description": text, "reader": "CarlEgid's FITS reader (shared with the Astronomy "
                "agent); WCS, photometry and spectra in depth: astropy / photutils / specutils with run_python"}
    raise ValueError(f"unknown operation {operation!r}")


class PhysAnalyzeTool(DomainTool):
    name = "phys_analyze"
    group = "science"
    read_only = True
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path",)
    description = (
        "Measures the user's physics files with CarlEgid's code (nothing written): columns (CSV / TSV / Excel: "
        "names, first rows), fit_file (weighted fit of two columns with error bars: chi^2, p-value, residuals), "
        "audio (a recording: frequencies, beats, echo), fringes (photo of interference fringes), measure (distances on a "
        "photo from a reference), digitize (data from a photo of a plot: show it and have it confirmed), tracker "
        "(.trk), fits (headers, HDUs, WCS), data_file (.h5 .nxs .nc .mat .ibw .pxp .sNp .root arrays, read by the "
        "sandboxed helper with the optional library of the format: availability: doctor / capability discovery). "
        "Each operation's arguments: find_tools 'phys_analyze <operation>'."
    )
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": list(ANALYZE_OPERATIONS), "description": "What to measure"},
        "path": {"type": "string", "description": "The file (every operation except measure)"},
        "args": {"type": "object", "description": "Other arguments of the operation"}}, "required": ["operation"]}
    operations = tool_specs.ANALYZE_SPECS
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return _nested_paths(self, arguments, context, ("path",))

    def permission_summary(self, arguments: dict) -> str:
        return msg("Physics analysis of {path}", path=str(arguments.get("path") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.physics import PhysicsHelperError, run_helper

        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in ANALYZE_OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(ANALYZE_OPERATIONS)}")
        args = dict(arguments.get("args") if isinstance(arguments.get("args"), dict) else {})
        if arguments.get("path"):
            args["path"] = arguments["path"]
        await context.status(msg("Physics: {operation}", operation=operation.replace("_", " ")))
        try:
            if operation == "data_file":
                path = _existing(args.get("path"), context)
                if not _is_helper_format(path):
                    return ToolResult.failure("data_file reads .h5 .hdf5 .nxs .nc .mat .ibw .pxp .sNp .root; tables: "
                                              "use columns, FITS: fits")
                problem = _require(context, _format_dependencies(path))
                if problem:
                    return ToolResult.failure(problem)
                answer = await run_helper(context, "read_data", {"path": str(path)}, [path.parent])
                if not answer.get("ok"):
                    return _helper_failure(answer)
                return _result(f"physics data file {path.name}", {**answer.get("result", {}),
                                                                   "notes": answer.get("notes")})
            data = await asyncio.to_thread(_analyze, operation, args, context)
        except (PhysicsHelperError, *ERRORS) as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result(f"phys {operation}", data)
