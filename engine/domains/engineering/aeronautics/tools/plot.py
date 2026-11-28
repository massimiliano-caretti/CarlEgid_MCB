"""The AeroPlotTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import numpy as np

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target
from engine.domains.engineering.aeronautics import tool_specs
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.engineering.mechanics.main_tools import _call
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.aeronautics.tools.common import _errors, _outputs, _result, _settings, _track_points


# --------------------------------------------------------------------------- #
# aero_plot
# --------------------------------------------------------------------------- #

PLOT_KINDS = ("airfoil", "cp", "polar", "lift_distribution", "constraint", "power_curve", "climb", "vn", "rotor_power",
              "log", "track", "pid", "xy")


def _plot(kind: str, args: dict, source: Path | None, context: ToolContext, stem: str) \
        -> tuple[list[Path], Any, list[str]]:
    from engine.domains.engineering.aeronautics import AeroError, airfoils, design, logs, performance, rotors, stability, wings
    from engine.domains.science.chemistry.plots import chart
    from engine.domains.engineering.mechanics import units

    folder = _outputs(context)
    files: list[Path] = []

    def draw(series, name, title, xlabel, ylabel, vlines=(), reverse_x=False):
        files.append(chart(series, folder, f"{stem}_{name}" if name else stem, title, xlabel, ylabel, vlines=vlines,
                           reverse_x=reverse_x))

    with units.recording() as inputs:
        if kind == "airfoil":
            name, coords = airfoils.coordinates(args.get("airfoil"), args.get("naca"), int(args.get("points") or 101))
            data = {"airfoil": name, **airfoils.geometry(coords)}
            draw([{"x": coords[:, 0], "y": coords[:, 1], "label": name}], "", f"{name} (axes not to scale)",
                 "x/c", "y/c")
        elif kind == "cp":
            data = _call(airfoils.panel, args)
            draw([{"x": data["_x"], "y": data["_cp"], "label": f"Cp, α = {data['alpha_deg']:g}°"}], "",
                 f"Pressure coefficient — {data['airfoil']} (inviscid panel method)", "x/c", "Cp (up = suction)")
        elif kind == "polar":
            if source is not None:
                parsed = airfoils.read_polar(source.read_text(encoding="utf-8", errors="replace"))
                columns = parsed.pop("_columns")
                data = parsed
            else:
                columns = {"alpha": np.asarray(args["alpha"], dtype=float), "CL": np.asarray(args["CL"], dtype=float)}
                if args.get("CD") is not None:
                    columns["CD"] = np.asarray(args["CD"], dtype=float)
                data = airfoils.polar_summary(columns["alpha"], columns["CL"], columns.get("CD"))
            draw([{"x": columns["alpha"], "y": columns["CL"], "label": "CL"}], "cl_alpha", "Lift curve", "α (deg)",
                 "CL")
            if "CD" in columns:
                draw([{"x": columns["CD"], "y": columns["CL"], "label": "polar"}], "drag_polar", "Drag polar", "CD",
                     "CL")
                ld = np.where(columns["CD"] > 0, columns["CL"] / np.where(columns["CD"] > 0, columns["CD"], 1), np.nan)
                draw([{"x": columns["alpha"], "y": ld, "label": "L/D"}], "l_over_d", "Lift-to-drag ratio", "α (deg)",
                     "L/D")
            if "CM" in columns:
                draw([{"x": columns["alpha"], "y": columns["CM"], "label": "Cm"}], "cm", "Pitching moment",
                     "α (deg)", "Cm")
        elif kind == "lift_distribution":
            function = wings.vlm if args.pop("method", "lifting_line") == "vlm" else wings.lifting_line
            data = _call(function, args)
            draw([{"x": data["_y"], "y": data["_cl"], "label": "local cl"}], "", "Spanwise lift coefficient",
                 "y (m)", "cl")
        elif kind == "constraint":
            data = _call(design.constraint_diagram, args)
            ws = data["_ws"]
            series = [{"x": ws, "y": c, "label": name} for name, c in data["_curves"].items()]
            vlines = [(v, f"{k} limit") for k, v in data["wing_loading_limits_Pa"].items()]
            draw(series, "", "Constraint diagram", "W/S (N/m²)", "T/W", vlines=vlines)
        elif kind == "power_curve":
            data = _call(performance.level_flight, args)
            series = [{"x": data["_v"], "y": data["_power"] / 1e3, "label": "power required"}]
            if "_available" in data:
                series.append({"x": data["_v"], "y": data["_available"] / 1e3, "label": "power available"})
            draw(series, "", "Power curve (level flight)", "V (m/s)", "P (kW)")
        elif kind == "climb":
            data = _call(performance.climb, args)
            draw([{"x": data["_v"], "y": data["_roc"], "label": "rate of climb"}], "", "Rate of climb", "V (m/s)",
                 "RoC (m/s)", vlines=[(data["Vy_m_s"], "Vy"), (data["Vx_m_s"], "Vx")])
        elif kind == "vn":
            data = _call(performance.vn_diagram, args)
            draw(performance.vn_series(data["_curve"]), "", f"V-n diagram ({data['category']})", "V EAS (m/s)", "n")
        elif kind == "rotor_power":
            data = _call(rotors.forward_flight, args)
            v = data["_v"]
            draw([{"x": v, "y": data["_total"] / 1e3, "label": "total"},
                  {"x": v, "y": data["_induced"] / 1e3, "label": "induced"},
                  {"x": v, "y": data["_profile"] / 1e3, "label": "profile"},
                  {"x": v, "y": data["_parasite"] / 1e3, "label": "parasite"}], "", "Rotor power vs airspeed",
                 "V (m/s)", "P (kW)")
        elif kind == "log":
            path = _need(source)
            options = _settings(context)
            log = logs.read_log(path, int(options.max_log_rows), int(options.max_log_mb) * 1024 * 1024)
            fields = args.get("fields") or []
            table = logs.table(log, str(args.get("topic") or ""), fields)
            columns = table["columns"]
            if log.time_field not in columns:
                raise AeroError("this topic has no time field")
            t = np.asarray([row[0] for row in table["rows"]], dtype=float) / 1e6
            series = [{"x": t, "y": [row[i] for row in table["rows"]], "label": name}
                      for i, name in enumerate(columns) if name != log.time_field]
            data = {"topic": table["topic"], "fields": columns[1:], "stats": table["stats"]}
            draw(series, "", f"{table['topic']} ({path.name})", "time (s)", "")
        elif kind == "track":
            from engine.domains.engineering.aeronautics import formats

            path = _need(source)
            with path.open("rb") as handle:
                track_kind = formats.detect(path, handle.read(8192))
            if track_kind == "mission":
                from engine.domains.engineering.aeronautics import navigation

                mission = navigation.read_mission(path.read_text(encoding="utf-8", errors="replace"))
                points = [it for it in mission["items"] if it.get("lat")]
            else:
                points = _track_points(path, track_kind, context)
            if not points:
                raise AeroError("no positions to draw")
            data = {"points": len(points)}
            draw([{"x": [p["lon"] for p in points], "y": [p["lat"] for p in points], "label": path.name}],
                 "", "Track (axes not to scale; geo_web_map draws it on a map)", "longitude", "latitude")
            altitudes = [p.get("alt") for p in points]
            if all(a is not None for a in altitudes) and len(points) > 1:
                draw([{"x": list(range(len(points))), "y": altitudes, "label": "altitude (m)"}], "altitude",
                     "Altitude along the track", "fix", "m")
        elif kind == "pid":
            data = _call(stability.pid_step, args)
            draw([{"x": data["_t"], "y": data["_y"], "label": "output"},
                  {"x": data["_t"], "y": np.full_like(data["_t"], float(args.get("setpoint", 1.0))),
                   "label": "setpoint"}], "", "Closed-loop step response", "t (s)", "")
        elif kind == "xy":
            series = args.get("series") or []
            if not series:
                raise AeroError("give series [{x, y, label, style}]")
            data = {"series": len(series)}
            draw(series, "", str(args.get("title") or ""), str(args.get("xlabel") or ""), str(args.get("ylabel") or ""))
        else:
            raise AeroError(f"unknown chart {kind!r}")
    if isinstance(data, dict):
        data = {k: v for k, v in data.items() if k not in ("table",)}
    return files, data, list(inputs)


def _need(source: Path | None) -> Path:
    from engine.domains.engineering.aeronautics import AeroError

    if source is None:
        raise AeroError("give path: the file to draw")
    return source


class AeroPlotTool(DomainTool):
    name = "aero_plot"
    group = "science"
    read_only = False                   # writes new PNG files in the chat's outputs folder
    description = (
        "Draws aeronautics charts as new PNG files in the chat's outputs folder (an existing name gets a numbered "
        "suffix, nothing is overwritten), computed by CarlEgid's code from the same args as aero_compute: airfoil "
        "shape, cp (panel method), polar (an XFOIL polar file or arrays), lift_distribution, constraint diagram, "
        "power_curve, climb, vn, rotor_power, log channels (.ulg / .bin), track (IGC / .ulg / .bin / mission), pid "
        "step response, xy series. Numbers alone: aero_compute. Each chart's arguments: find_tools "
        "'aero_plot <kind>'.")
    input_schema = {"type": "object", "properties": {
        "kind": {"type": "string", "enum": list(PLOT_KINDS), "description": "The chart"},
        "path": {"type": "string", "description": "The file of polar / log / track"},
        "args": {"type": "object", "description": "The chart's arguments"},
        "filename": {"type": "string", "description": "File name without extension (aero_<kind> when absent)"}},
        "required": ["kind"]}
    operation_key = "kind"
    operations = tool_specs.plot_catalogue()
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Aeronautics chart ({kind}) in the chat's outputs folder", kind=str(arguments.get("kind") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        kind = str(arguments.get("kind") or "").strip().lower()
        if kind not in PLOT_KINDS:
            return ToolResult.failure(f"unknown chart {kind!r}: one of {', '.join(PLOT_KINDS)}")
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        stem = str(arguments.get("filename") or f"aero_{kind}")
        source = None
        if str(arguments.get("path") or "").strip():
            source = resolve_target(str(arguments["path"]).strip(), self.path_base(context))
            if not source.is_file():
                return ToolResult.failure(f"file not found: {source}")
        await context.status(msg("Aeronautics: drawing {kind}", kind=kind.replace("_", " ")))
        try:
            files, data, inputs = await asyncio.to_thread(_plot, kind, dict(args), source, context, stem)
        except (*_errors(), OSError) as exc:
            return ToolResult.failure(f"not drawn: {exc}")
        return _result(f"aeronautics chart {kind}", data, inputs, files)
