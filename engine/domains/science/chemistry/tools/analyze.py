"""The ChemAnalyzeTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.science.chemistry import tool_specs
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.chemistry.tools.common import ERRORS, _existing, _nested_paths, _result, chemistry_settings


ANALYZE_OPERATIONS = tuple(tool_specs.ANALYZE_SPECS)


def _analyze(operation: str, args: dict, context: ToolContext) -> Any:
    from engine.domains.science.chemistry import equilibria, physical, signals, stats

    if operation == "ir_spectrum":
        return signals.ir_spectrum(_existing(args.get("path"), context), int(args.get("max_peaks", 25)))
    if operation == "library_match":
        library = args.get("library") or chemistry_settings(context).spectral_library
        if not library:
            raise ValueError("give the folder of the reference spectra (library), or set chemistry.spectral_library")
        return signals.library_match(_existing(args.get("path"), context), _existing(library, context, "library"),
                                     str(args.get("preprocessing") or "snv"), int(args.get("top", 10)))
    if operation == "msms_match":
        library = args.get("library") or chemistry_settings(context).ms_library
        library_path = _existing(library, context, "MS/MS library (.msp / .mgf)")
        peaks = args.get("peaks")
        if not peaks and args.get("path"):
            first = next(iter(signals.spectra_of(_existing(args.get("path"), context))), None)
            if first is None:
                raise ValueError("no spectrum in the query file")
            peaks = first["peaks"]
            args.setdefault("precursor_mz", float(first["precursormz"]) if first.get("precursormz") else None)
        return signals.msms_match(peaks or [], library_path, float(args.get("tolerance", 0.01)),
                                  args.get("precursor_mz"), float(args.get("precursor_tolerance", 0.02)),
                                  int(args.get("top", 10)))
    table = signals.read_xy(_existing(args.get("path"), context), args.get("x_column"), args.get("y_column"))
    x, y = table["x"], table["y"]
    header = {"file": str(args.get("path")), "x_column": table["x_label"], "y_column": table["y_label"],
              "points": int(x.size)}
    if operation == "calibration":
        result = stats.calibration(x, y, args.get("weights"), args.get("unknowns"),
                                   float(args.get("confidence", 0.95)))
    elif operation == "end_point":
        result = equilibria.end_point(x, y, str(args.get("gran") or "none"), args.get("v0"))
    elif operation == "chromatogram":
        result = signals.chromatogram(x, y, str(args.get("baseline") or "linear"), int(args.get("smoothing", 1)),
                                      float(args.get("min_prominence_percent", 1.0)), args.get("t0"))
    elif operation == "peaks":
        result = signals.peak_list(x, y, float(args.get("min_prominence_percent", 3.0)))
    elif operation == "kinetics":
        result = physical.rate_law(x, y)
    else:
        raise ValueError(f"unknown operation {operation!r}")
    return {**header, **result}


class ChemAnalyzeTool(DomainTool):
    name = "chem_analyze"
    group = "science"
    read_only = True
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path", "library")
    description = (
        "Analyses the user's chemistry data FILES with CarlEgid's code (numpy, offline; reads only): CSV / TSV / TXT "
        "/ Excel columns, JCAMP-DX / .spa / .spc / OPUS spectra, .msp / .mgf MS/MS spectra. Operations: calibration "
        "(standards table), end_point (measured titration curve, optional Gran), chromatogram (peaks, areas, "
        "plates, resolution, tailing), ir_spectrum (FTIR peaks, TENTATIVE assignments), peaks (any spectrum), "
        "library_match (against a folder of reference spectra), msms_match (against an .msp / .mgf library), "
        "kinetics (concentration vs time: order 0 / 1 / 2). Give path (or library) first-level or in args; columns "
        "by name or 0-based index (default 0 and 1); each operation's arguments: find_tools 'chem_analyze "
        "<operation>'. Numbers given as values, not files: chem_compute; charts: chem_plot."
    )
    input_schema = tool_specs.ANALYZE_SCHEMA
    operations = tool_specs.ANALYZE_SPECS
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return _nested_paths(self, arguments, context, ("path", "library"))

    def permission_summary(self, arguments: dict) -> str:
        return msg("Chemistry analysis of {path}", path=str(arguments.get("path") or arguments.get("library") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in ANALYZE_OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(ANALYZE_OPERATIONS)}")
        args = dict(arguments.get("args") if isinstance(arguments.get("args"), dict) else {})
        for key in ("path", "library"):
            if arguments.get(key):
                args[key] = arguments[key]
        await context.status(msg("Chemistry: {operation}", operation=operation.replace("_", " ")))
        try:
            data = await asyncio.to_thread(_analyze, operation, args, context)
        except ERRORS as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result(f"chem {operation}", data)
