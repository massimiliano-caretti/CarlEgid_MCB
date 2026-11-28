"""The ChemPlotTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path

import numpy as np

from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.science.chemistry import tool_specs
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.chemistry.tools.common import ERRORS, _call, _existing, _nested_paths, _result


# --------------------------------------------------------------------------- #
# chem_plot
# --------------------------------------------------------------------------- #

PLOT_OPERATIONS = tool_specs.PLOT_OPERATIONS


def _plot(operation: str, args: dict, context: ToolContext) -> tuple[Path, dict]:
    from engine.domains.science.chemistry import equilibria as eq
    from engine.domains.science.chemistry import signals, stats
    from engine.domains.science.chemistry.plots import chart

    folder = context.workspace / "outputs"
    stem = str(args.pop("filename", "") or operation)
    title = str(args.pop("title", "") or "")
    if operation == "titration_acid_base":
        data = _call(eq.titration_acid_base, args)
        lines = [(e["volume"], f"eq. {e['volume']:.2f} mL") for e in data["equivalence_points"]]
        path = chart([{"x": data["volumes_ml"], "y": data["pH"], "label": "pH"}], folder, stem,
                     title or "Acid-base titration", "titrant volume (mL)", "pH", vlines=lines)
        return path, {"equivalence_points": data["equivalence_points"], "inflections": data["inflections"]}
    if operation in ("titration_redox", "titration_precipitation", "titration_complexometric"):
        function = {"titration_redox": eq.titration_redox, "titration_precipitation": eq.titration_precipitation,
                    "titration_complexometric": eq.titration_complexometric}[operation]
        data = _call(function, args)
        key, label = {"titration_redox": ("E_volts", "E (V)"), "titration_precipitation": ("pX", "pX"),
                      "titration_complexometric": ("pM", "pM")}[operation]
        path = chart([{"x": data["volumes_ml"], "y": data[key], "label": label}], folder, stem,
                     title or operation.replace("_", " ").capitalize(), "titrant volume (mL)", label,
                     vlines=[(data["equivalence_volume_ml"], f"eq. {data['equivalence_volume_ml']:.2f} mL")])
        return path, {"equivalence_volume_ml": data["equivalence_volume_ml"]}
    if operation == "speciation":
        data = _call(eq.speciation, args)
        rows = np.asarray(data["fractions"])
        series = [{"x": data["pH"], "y": rows[:, j], "label": name} for j, name in enumerate(data["species"])]
        path = chart(series, folder, stem, title or f"Speciation of {data['system']}", "pH", "fraction α",
                     vlines=[(p, f"pKa {p:g}") for p in data["pka"]])
        return path, {"pka": data["pka"], "species": data["species"]}
    if operation == "calibration":
        if args.get("path"):
            table = signals.read_xy(_existing(args["path"], context), args.get("x_column"), args.get("y_column"))
            x, y = table["x"], table["y"]
        else:
            x, y = np.asarray(args.get("x") or [], dtype=float), np.asarray(args.get("y") or [], dtype=float)
        fit = stats.linear_fit(x, y, args.get("weights"))
        grid = np.linspace(float(np.min(x)), float(np.max(x)), 50)
        path = chart([{"x": x, "y": y, "label": "standards", "style": "points"},
                      {"x": grid, "y": fit["intercept"] + fit["slope"] * grid,
                       "label": f"y = {fit['slope']:.5g} x + {fit['intercept']:.5g}"}], folder, stem,
                     title or "Calibration", str(args.get("xlabel") or "concentration"),
                     str(args.get("ylabel") or "signal"))
        return path, {"slope": fit["slope"], "intercept": fit["intercept"], "r2": fit["r2"]}
    if operation in ("chromatogram", "spectrum"):
        source = _existing(args.get("path"), context)
        table = signals.read_xy(source, args.get("x_column"), args.get("y_column"))
        x, y = table["x"], table["y"]
        reverse = bool(args.get("reverse_x", False))
        xlabel = str(args.get("xlabel") or table["x_label"] or "x")
        if operation == "spectrum" and table.get("spectrum") is not None:
            from engine.formats.scientific_files.ftir import wavenumbers

            x, unit, _note = wavenumbers(table["spectrum"])
            if unit == "cm-1":
                reverse, xlabel = True, "wavenumber (cm-1)"
        path = chart([{"x": x, "y": y, "label": source.name}], folder, stem or source.stem,
                     title or source.name, xlabel, str(args.get("ylabel") or table["y_label"] or "signal"),
                     reverse_x=reverse)
        return path, {"points": int(np.asarray(x).size)}
    if operation == "xy":
        series = args.get("series") or []
        if not series:
            raise ValueError("series: [{x, y, label, style: line|points}]")
        path = chart(series, folder, stem, title, str(args.get("xlabel") or ""), str(args.get("ylabel") or ""),
                     reverse_x=bool(args.get("reverse_x", False)))
        return path, {"series": len(series)}
    raise ValueError(f"unknown operation {operation!r}")


class ChemPlotTool(DomainTool):
    name = "chem_plot"
    group = "science"
    path_scope = "file_read"
    description = (
        "Draws a chemistry chart (Pillow, offline) as a NEW PNG in the chat's outputs folder (never overwrites): "
        "titration_acid_base / titration_redox / titration_precipitation / titration_complexometric (simulated "
        "curve with the equivalence lines; the chem_compute arguments plus title / filename), speciation (fractions "
        "vs pH), calibration (points and fitted line, from x / y or a table file), chromatogram and spectrum (from "
        "a file; IR drawn high to low cm-1), xy (any series). Returns the file and the key numbers (equivalence "
        "volumes, slope / intercept / r2...). Each operation's arguments: find_tools 'chem_plot <operation>'. "
        "Numbers without a chart: chem_compute / chem_analyze."
    )
    input_schema = tool_specs.PLOT_SCHEMA
    operations = tool_specs.PLOT_SPECS
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return _nested_paths(self, arguments, context, ("path",))

    def permission_summary(self, arguments: dict) -> str:
        return msg("Chemistry chart ({operation}) in the chat's outputs folder",
                   operation=str(arguments.get("operation") or "").replace("_", " "))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in PLOT_OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(PLOT_OPERATIONS)}")
        args = dict(arguments.get("args") if isinstance(arguments.get("args"), dict) else {})
        try:
            path, data = await asyncio.to_thread(_plot, operation, args, context)
        except ERRORS as exc:
            return ToolResult.failure(f"not drawn: {exc}")
        return _result(f"chem chart {operation}", data, [path])
