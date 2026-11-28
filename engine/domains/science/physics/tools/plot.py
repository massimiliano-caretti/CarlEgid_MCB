"""The PhysPlotTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path

import numpy as np

from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.science.chemistry.tools import _existing, _nested_paths
from engine.domains.science.physics import tool_specs
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.physics.tools.common import ERRORS, _result, _table_data


# --------------------------------------------------------------------------- #
# phys_plot
# --------------------------------------------------------------------------- #

PLOT_OPERATIONS = ("fit", "theory_vs_data", "function", "wavefunctions", "diffraction", "xy", "fits_image")


def _grid(args: dict) -> np.ndarray:
    low, high = float(args.get("x_min", 0.0)), float(args.get("x_max", 1.0))
    if high <= low:
        raise ValueError("x_max must be > x_min")
    return np.linspace(low, high, int(min(max(int(args.get("points", 500)), 10), 20000)))


def _plot(operation: str, args: dict, context: ToolContext) -> tuple[list[Path], dict]:
    from engine.domains.science.physics import experiment, simulate
    from engine.domains.science.physics.expressions import compile_expression
    from engine.domains.science.physics.plots import chart

    folder = context.workspace / "outputs"
    stem = str(args.get("filename") or f"physics_{operation}")
    title = str(args.get("title") or "")
    xlabel, ylabel = str(args.get("xlabel") or "x"), str(args.get("ylabel") or "y")
    if operation in ("fit", "theory_vs_data"):
        if args.get("path"):
            _table, x, y, sy, sx = _table_data(args, context)
        else:
            x, y = np.asarray(args.get("x") or [], float), np.asarray(args.get("y") or [], float)
            sy, sx = args.get("sigma_y"), args.get("sigma_x")
        if np.size(x) < 2 or np.shape(x) != np.shape(y):
            raise ValueError("give x and y of the same length (or path and columns)")
        sy_array = np.broadcast_to(np.asarray(sy if sy is not None else 0.0, float), np.shape(x))
        grid = np.linspace(float(np.min(x)), float(np.max(x)), 400)
        sx_array = np.broadcast_to(np.asarray(sx if sx is not None else 0.0, float), np.shape(x))
        series = [{"x": x, "y": y, "sy": sy_array, "sx": sx_array, "style": "points",
                   "label": str(args.get("data_label") or "data")}]
        if operation == "fit":
            fitted = experiment.fit(x, y, sy, sx, str(args.get("model") or "linear"), int(args.get("degree", 2)),
                                    args.get("expression"), args.get("parameters"), args.get("p0"))
            values = {p["name"]: p["value"] for p in fitted["parameters"]}
            if fitted["model"].startswith("c0"):
                curve = np.polynomial.polynomial.polyval(grid, [values[f"c{i}"] for i in range(len(values))])
            else:
                curve = np.broadcast_to(np.asarray(compile_expression(fitted["model"])({"x": grid, **values}),
                                                   float), grid.shape)
            series.append({"x": grid, "y": curve, "style": "line", "label": f"fit: {fitted['model']}"[:44]})
            residuals = {"x": x, "r": fitted["normalised_residuals"]}
            summary = {"parameters": fitted["parameters"], "chi2": fitted["chi2"], "dof": fitted["dof"],
                       "reduced_chi2": fitted["reduced_chi2"], "p_value": fitted["p_value"],
                       "check": fitted["check"]}
        else:
            expression = str(args.get("expression") or "")
            if not expression:
                raise ValueError("theory_vs_data needs expression (the theory, in x, with numbers or constants "
                                 "given in values)")
            theory = compile_expression(expression)
            constants = {str(k): float(v) for k, v in (args.get("values") or {}).items()}
            curve = np.broadcast_to(np.asarray(theory({"x": grid, **constants}), float), grid.shape)
            at_points = np.broadcast_to(np.asarray(theory({"x": np.asarray(x, float), **constants}), float),
                                        np.shape(x))
            series.append({"x": grid, "y": curve, "style": "line", "label": f"theory: {expression}"[:44]})
            if np.all(sy_array > 0):
                normalised = (np.asarray(y) - at_points) / sy_array
                residuals = {"x": x, "r": normalised}
                chi2 = float(np.sum(normalised ** 2))
                summary = {"chi2": chi2, "points": int(np.size(x)), "p_value": experiment.chi2_sf(chi2, int(np.size(
                    x))), "max_deviation_sigmas": float(np.max(np.abs(normalised))),
                    "compatible_points_within_2_sigma": int(np.sum(np.abs(normalised) <= 2))}
            else:
                residuals = None
                summary = {"note": "no error bars: compatibility cannot be judged"}
        path = chart(series, folder, stem, title, xlabel, ylabel, residuals=residuals)
        return [path], summary
    if operation == "function":
        grid = _grid(args)
        curves = args.get("expressions") or ([args["expression"]] if args.get("expression") else [])
        if not curves:
            raise ValueError("give expression (in x) or expressions")
        constants = {str(k): float(v) for k, v in (args.get("values") or {}).items()}
        series = [{"x": grid, "y": np.broadcast_to(np.asarray(compile_expression(e)({"x": grid, **constants}), float),
                                                    grid.shape), "style": "line", "label": str(e)[:44]}
                  for e in curves]
        return [chart(series, folder, stem, title, xlabel, ylabel)], {"curves": len(series)}
    if operation == "wavefunctions":
        result = simulate.schroedinger_1d(str(args.get("potential") or "0*x"), float(args.get("x_min_nm", -5)),
                                          float(args.get("x_max_nm", 5)), float(args.get("mass_me", 1.0)),
                                          int(args.get("states", 4)))
        wave = result["wavefunctions"]
        x = np.asarray(wave["x_nm"])
        scale = 0.4 * (np.diff(result["levels_eV"]).min() if len(result["levels_eV"]) > 1 else 1.0)
        series = [{"x": x, "y": np.asarray(compile_expression(result["potential_eV"])({"x": x}), float) *
                   np.ones_like(x), "style": "line", "label": "V(x)"}]
        for n, psi in enumerate(wave["psi"]):
            psi = np.asarray(psi)
            series.append({"x": x, "y": result["levels_eV"][n] + scale * psi / (np.abs(psi).max() or 1),
                           "style": "line", "label": f"n={n}: {result['levels_eV'][n]:.4g} eV"})
        return ([chart(series, folder, stem, title or "Bound states", "x (nm)", "energy (eV)")],
                {"levels_eV": result["levels_eV"], "check": result["check"]})
    if operation == "diffraction":
        result = simulate.diffraction(float(args["wavelength_nm"]), float(args["slit_width_um"]),
                                      int(args.get("slits", 1)), args.get("spacing_um"),
                                      float(args.get("screen_m", 1.0)), args.get("half_width_mm"))
        series = [{"x": result["y_mm"], "y": result["relative_intensity"], "style": "line", "label": "I / I0"}]
        return ([chart(series, folder, stem, title or "Fraunhofer pattern", "position on the screen (mm)",
                       "relative intensity")], {"envelope_minima_mm": result["envelope_minima_mm"]})
    if operation == "xy":
        series = args.get("series") or []
        if not series:
            raise ValueError("series: [{x, y, sy, sx, label, style: line|points}]")
        return [chart(series, folder, stem, title, xlabel, ylabel)], {"series": len(series)}
    if operation == "fits_image":
        from engine.formats.scientific_files.fits import describe

        text, files = describe(_existing(args.get("path"), context), folder)
        if not files:
            raise ValueError(f"no image or spectrum drawn: {text[-300:]}")
        return files, {"description": text}
    raise ValueError(f"unknown operation {operation!r}")


class PhysPlotTool(DomainTool):
    name = "phys_plot"
    group = "science"
    path_scope = "file_read"
    description = (
        "Draws a physics chart as a new PNG in the chat's outputs folder (an existing name gets a numbered suffix), "
        "computed by CarlEgid's code: fit (points with error bars, fitted curve, normalised residuals), "
        "theory_vs_data (overlay, chi^2, deviations in sigmas), function (curves of expressions in x), "
        "wavefunctions (bound states of a 1D potential), diffraction (Fraunhofer pattern), xy series, fits_image "
        "(zscale preview and spectrum of a FITS file). Numbers alone: phys_compute / phys_analyze. Each chart's "
        "arguments: find_tools 'phys_plot <operation>'."
    )
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": list(PLOT_OPERATIONS), "description": "The chart"},
        "args": {"type": "object", "description": "The chart's arguments (title, labels and filename optional)"}},
        "required": ["operation"]}
    operations = tool_specs.PLOT_SPECS
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return _nested_paths(self, arguments, context, ("path",))

    def permission_summary(self, arguments: dict) -> str:
        return msg("Physics chart ({operation}) in the chat's outputs folder",
                   operation=str(arguments.get("operation") or "").replace("_", " "))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in PLOT_OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(PLOT_OPERATIONS)}")
        args = dict(arguments.get("args") if isinstance(arguments.get("args"), dict) else {})
        try:
            files, data = await asyncio.to_thread(_plot, operation, args, context)
        except ERRORS as exc:
            return ToolResult.failure(f"not drawn: {exc}")
        return _result(f"physics chart {operation}", data, files)
