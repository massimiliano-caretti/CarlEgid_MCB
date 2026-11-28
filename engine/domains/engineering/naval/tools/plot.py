"""The NavalPlotTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.engineering.naval import tool_specs
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.naval.tools.common import (
    _call,
    _errors,
    _input_path,
    _loaded_hull,
    _result,
    op_bonjean,
    op_curves,
    op_gz,
    op_lines,
)


# --------------------------------------------------------------------------- #
# naval_plot
# --------------------------------------------------------------------------- #

PLOT_OPERATIONS = ("curves", "bonjean", "gz", "resistance", "spectrum", "lines", "xy")


def _charts(operation: str, args: dict, loaded, folder: Path, stem: str) -> tuple[list[Path], Any, list[str]]:
    from engine.domains.science.chemistry.plots import chart
    from engine.domains.engineering.mechanics import units
    from engine.domains.engineering.naval import practice, resistance

    files: list[Path] = []

    def draw(series, name, title, xlabel, ylabel, vlines=()):
        files.append(chart(series, folder, f"{stem}_{name}" if name else stem, title, xlabel, ylabel,
                           vlines=vlines))

    with units.recording() as inputs:
        if operation == "curves":
            data = op_curves(args, loaded)
            rows = data["rows"]
            drafts = [r["draft_mid_m"] for r in rows]
            for key, label, unit in (("displacement_t", "Displacement", "t"), ("KB_m", "KB", "m"),
                                     ("KMt_m", "KMt", "m"), ("LCB_m", "LCB", "m"), ("LCF_m", "LCF", "m"),
                                     ("TPC_t_per_cm", "TPC", "t/cm"), ("MCT1cm_t_m", "MCT 1 cm", "t·m"),
                                     ("waterplane_area_m2", "Waterplane area", "m²"),
                                     ("wetted_surface_m2", "Wetted surface", "m²")):
                draw([{"x": [r[key] for r in rows], "y": drafts, "label": label}], key.split("_")[0].lower(),
                     f"{label} vs draft", f"{label} ({unit})", "draft (m)")
        elif operation == "bonjean":
            data = op_bonjean(args, loaded)
            heights = data["heights_m"]
            series = [{"x": s["areas_m2"], "y": heights, "label": f"x = {s['x_m']:.2f} m"}
                      for s in data["stations"][:: max(1, len(data["stations"]) // 8)]]
            draw(series, "", "Bonjean curves (sectional area vs height)", "area (m²)", "height (m)")
        elif operation == "gz":
            data = op_gz(args, loaded)
            angles = [r["heel_deg"] for r in data["curve"]]
            gz = [r["GZ_m"] for r in data["curve"]]
            series = [{"x": angles, "y": gz, "label": "GZ"},
                      {"x": [0, 57.3], "y": [0, data["GM0_m"]], "label": f"GM = {data['GM0_m']:.3g} m (tangent)"}]
            lines = []
            if args.get("downflooding_angle") is not None:
                lines.append((float(args["downflooding_angle"]), "downflooding"))
            draw(series, "", "Righting arm curve (GZ)", "heel (deg)", "GZ (m)", vlines=lines)
        elif operation == "resistance":
            method = str(args.get("method") or "holtrop")
            inner = {k: v for k, v in args.items() if k != "method"}
            function = resistance.savitsky if method == "savitsky" else resistance.holtrop
            data = _call(function, inner)
            rows = [r for r in data["speeds"] if "error" not in r]
            if len(rows) < 2:
                raise ValueError("give at least two speeds for a curve")
            key = "RT_kN" if method != "savitsky" else "resistance_kN"
            speeds = [r["speed_kn"] for r in rows]
            draw([{"x": speeds, "y": [r[key] for r in rows], "label": "total resistance"}], "resistance",
                 f"Resistance ({data['method']})", "speed (kn)", "R (kN)")
            draw([{"x": speeds, "y": [r["PE_kW"] for r in rows], "label": "effective power"}], "power",
                 "Effective power", "speed (kn)", "PE (kW)")
        elif operation == "spectrum":
            data = _call(practice.wave_spectrum, args)
            draw([{"x": data["_w"], "y": data["_s"], "label": data["spectrum"]}], "",
                 f"Wave spectrum Hs = {data['Hs_m']:.3g} m, Tp = {data['Tp_s']:.3g} s", "ω (rad/s)", "S (m²·s)")
        elif operation == "lines":
            data = op_lines(args, loaded)
            middle = (data["sheer"][0][0] + data["sheer"][-1][0]) / 2
            body = [{"x": [p[0] * (1 if s["x"] >= middle else -1) for p in s["points"]],
                     "y": [p[1] for p in s["points"]], "label": ""} for s in data["sections"] if s["points"]]
            draw(body, "body_plan", "Body plan (aft sections left, forward right)", "y (m)", "z (m)")
            draw([{"x": [p[0] for p in w["points"]], "y": [p[1] for p in w["points"]], "label": f"WL {w['z']:.2f}"}
                  for w in data["waterlines"]], "half_breadth", "Half-breadth plan (waterlines)", "x (m)", "y (m)")
            draw([{"x": [p[0] for p in b["points"]], "y": [p[1] for p in b["points"]], "label": f"BL {b['y']:.2f}"}
                  for b in data["buttocks"] if b["points"]] +
                 [{"x": [p[0] for p in data["keel"]], "y": [p[1] for p in data["keel"]], "label": "keel"},
                  {"x": [p[0] for p in data["sheer"]], "y": [p[1] for p in data["sheer"]], "label": "deck"}],
                 "profile", "Profile (buttocks)", "x (m)", "z (m)")
            data = {"sections": len(data["sections"]), "waterlines": len(data["waterlines"]),
                    "buttocks": len(data["buttocks"])}
        elif operation == "xy":
            series = args.get("series") or []
            if not series:
                raise ValueError("give series [{x, y, label, style}]")
            data = {"series": len(series)}
            draw(series, "", str(args.get("title") or ""), str(args.get("xlabel") or ""), str(args.get("ylabel") or ""))
        else:
            raise ValueError(f"unknown chart {operation!r}")
    return files, data, list(inputs)


class NavalPlotTool(DomainTool):
    name = "naval_plot"
    group = "science"
    read_only = False                   # writes new PNG files in the chat's outputs folder
    path_scope = "file_read"
    description = (
        "Draws naval architecture charts as new PNG files in the chat's outputs folder (an existing name gets a "
        "numbered suffix, nothing is overwritten), computed by CarlEgid's code from the same args as naval_compute: "
        "curves (hydrostatic curves vs draft, one PNG each), bonjean, gz (with the GM tangent and the downflooding "
        "angle), resistance and effective power vs speed (holtrop or savitsky, two speeds or more), wave spectrum, "
        "lines (body plan, half-breadth plan, profile), or any xy series. Use naval_compute for the numbers alone. "
        "Each chart's arguments: find_tools 'naval_plot <operation>'.")
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": list(PLOT_OPERATIONS), "description": "The chart"},
        "args": {"type": "object", "description": "Arguments of the computation (as in naval_compute)"},
        "path": {"type": "string", "description": "Offsets CSV of the hull (hull charts)"},
        "filename": {"type": "string", "description": "File name without extension (naval_<operation> when "
                                                      "absent)"}}, "required": ["operation"]}
    operations = tool_specs.plot_catalogue()
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Naval architecture chart ({operation}) in the chat's outputs folder",
                   operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in PLOT_OPERATIONS:
            return ToolResult.failure(f"unknown chart {operation!r}: one of {', '.join(PLOT_OPERATIONS)}")
        args = dict(arguments.get("args") if isinstance(arguments.get("args"), dict) else {})
        stem = str(arguments.get("filename") or f"naval_{operation}")
        await context.status(msg("Naval architecture: drawing {operation}", operation=operation))
        try:
            loaded = await asyncio.to_thread(_loaded_hull, _input_path(arguments, context), args)
            files, data, inputs = await asyncio.to_thread(_charts, operation, args, loaded,
                                                          context.workspace / "outputs", stem)
        except _errors() as exc:
            return ToolResult.failure(f"not drawn: {exc}")
        return _result(f"naval chart {operation}", data, inputs, files)
