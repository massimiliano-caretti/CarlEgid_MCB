"""The SpacePlotTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import numpy as np

from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.engineering.astronautics import tool_specs
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.engineering.mechanics.main_tools import _call

from engine.domains.engineering.astronautics.tools.common import _errors, _result


# --------------------------------------------------------------------------- #
# space_plot
# --------------------------------------------------------------------------- #

PLOT_OPERATIONS = ("orbit", "ground_track", "porkchop", "ascent", "decay", "reentry", "xy")


def _charts(operation: str, args: dict, folder: Path, stem: str) -> tuple[list[Path], Any, list[str]]:
    from engine.domains.engineering.astronautics import interplanetary, orbits, rockets, spacecraft
    from engine.domains.engineering.astronautics.bodies import body
    from engine.domains.engineering.astronautics.formats import track_geodata
    from engine.domains.engineering.astronautics.plots import heatmap
    from engine.domains.science.chemistry.plots import chart
    from engine.domains.engineering.mechanics import units
    from engine.formats.scientific_files.plot import unique_output

    files: list[Path] = []

    def draw(series, name, title, xlabel, ylabel, vlines=()):
        files.append(chart(series, folder, f"{stem}_{name}" if name else stem, title, xlabel, ylabel,
                           vlines=vlines))

    with units.recording() as inputs:
        if operation == "orbit":
            data = _call(orbits.propagate, args)
            r = np.array([s[0] for s in data["_states"]]) / 1e3
            radius = body(str(args.get("body") or "earth")).radius / 1e3
            angle = np.linspace(0, 2 * np.pi, 181)
            for name, (a, b) in (("xy", (0, 1)), ("xz", (0, 2))):
                draw([{"x": r[:, a], "y": r[:, b], "label": "orbit"},
                      {"x": radius * np.cos(angle), "y": radius * np.sin(angle), "label": "body"}], name,
                     f"Orbit, {name[0]}-{name[1]} plane (axes not to scale)", f"{name[0]} (km)", f"{name[1]} (km)")
        elif operation == "ground_track":
            from engine.formats.geodata.render import map_preview

            data = _call(orbits.ground_track, args)
            target = unique_output(folder, stem, ".png")
            files.append(map_preview(track_geodata(data["_points"], "Ground track"), target, 1400,
                                     "Ground track (no background map)"))
        elif operation == "porkchop":
            data = _call(interplanetary.porkchop, args)
            days = (data["_departures"] - data["_departures"][0])
            flights = data["_flights"] / 86400
            best = data["min_c3"]
            start = str(args.get("departure_start"))
            i = int(np.nanargmin(np.nanmin(data["_c3"], axis=0)))
            j = int(np.nanargmin(data["_c3"][:, i]))
            files.append(heatmap(data["_c3"], days, flights, folder, f"{stem}_c3",
                                 f"Departure C3 {data['departure']} -> {data['arrival']} (min {best['c3_km2_s2']:.2f} "
                                 f"km²/s² on {best['departure_date'][:10]})", f"days after {start}",
                                 "flight time (days)", "km²/s²", mark=(days[i], flights[j])))
            files.append(heatmap(data["_vinf"], days, flights, folder, f"{stem}_vinf",
                                 f"Arrival v-infinity at {data['arrival']}", f"days after {start}",
                                 "flight time (days)", "km/s"))
        elif operation == "ascent":
            data = _call(rockets.ascent, args)
            ev = data["_events"]
            draw([{"x": [e["downrange_km"] for e in ev], "y": [e["altitude_km"] for e in ev], "label": "trajectory"}],
                 "profile", "Ascent profile", "downrange (km)", "altitude (km)")
            draw([{"x": [e["t_s"] for e in ev], "y": [e["speed_km_s"] for e in ev], "label": "speed (km/s)"},
                  {"x": [e["t_s"] for e in ev], "y": [e["flight_path_deg"] / 10 for e in ev],
                   "label": "flight-path angle / 10 (deg)"}], "speed", "Speed and flight-path angle", "t (s)", "")
        elif operation == "decay":
            data = _call(orbits.decay, args)
            history = data["_history"]
            draw([{"x": [h[0] / 86400 for h in history], "y": [h[1] / 1e3 for h in history], "label": "altitude"}],
                 "", "Orbit decay (static mean atmosphere: order of magnitude)", "days", "altitude (km)")
        elif operation == "reentry":
            data = _call(spacecraft.reentry, args)
            track = data["_track"]
            draw([{"x": [p["speed_km_s"] for p in track], "y": [p["altitude_km"] for p in track],
                   "label": "trajectory"}], "altitude", "Re-entry: altitude vs speed", "speed (km/s)", "altitude (km)")
            draw([{"x": [p["t_s"] for p in track], "y": [p["deceleration_g"] for p in track], "label": "g"},
                  {"x": [p["t_s"] for p in track], "y": [p["heat_flux_kW_m2"] / 100 for p in track],
                   "label": "heat flux (100 kW/m²)"}], "loads", "Deceleration and heat flux", "t (s)", "")
        elif operation == "xy":
            series = args.get("series") or []
            if not series:
                raise ValueError("give series [{x, y, label, style}]")
            data = {"series": len(series)}
            draw(series, "", str(args.get("title") or ""), str(args.get("xlabel") or ""), str(args.get("ylabel") or ""))
        else:
            raise ValueError(f"unknown chart {operation!r}")
    return files, data, list(inputs)


class SpacePlotTool(DomainTool):
    name = "space_plot"
    group = "science"
    read_only = False                   # writes new PNG files in the chat's outputs folder
    description = (
        "Draws astronautics charts as new PNG files in the chat's outputs folder (an existing name gets a numbered "
        "suffix, nothing is overwritten), computed by CarlEgid's code from the same args as space_compute: orbit "
        "(x-y and x-z projections), ground_track (plain lat / lon map), porkchop (C3 and v-infinity heat maps), "
        "ascent, decay and reentry profiles, xy series. Numbers alone: space_compute. Each chart's arguments: "
        "find_tools 'space_plot <operation>'.")
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": list(PLOT_OPERATIONS), "description": "The chart"},
        "args": {"type": "object", "description": "Arguments of the computation (as in space_compute)"},
        "filename": {"type": "string", "description": "File name without extension (space_<operation> when "
                                                      "absent)"}}, "required": ["operation"]}
    operations = tool_specs.plot_catalogue()
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Astronautics chart ({operation}) in the chat's outputs folder",
                   operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in PLOT_OPERATIONS:
            return ToolResult.failure(f"unknown chart {operation!r}: one of {', '.join(PLOT_OPERATIONS)}")
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        stem = str(arguments.get("filename") or f"space_{operation}")
        await context.status(msg("Astronautics: drawing {operation}", operation=operation.replace("_", " ")))
        try:
            files, data, inputs = await asyncio.to_thread(_charts, operation, dict(args),
                                                          context.workspace / "outputs", stem)
        except _errors() as exc:
            return ToolResult.failure(f"not drawn: {exc}")
        return _result(f"astronautics chart {operation}", data, inputs, files)
