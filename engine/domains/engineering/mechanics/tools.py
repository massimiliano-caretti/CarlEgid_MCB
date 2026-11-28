"""
Tools of the Mechanics domain agent (engine/domains/engineering/mechanics/agent.py). Every number is COMPUTED by
engine/domains/engineering/mechanics (numpy and the standard library, in CarlEgid's own process), never by the model: inputs are read
as quantities with units (a wrong unit is refused, a bare number is SI and the tool says so), and results carry a
"check" computed an independent way where one exists and "warnings" for physically absurd or unsafe values.

  mech_compute   (read-only) units, sections, beams / frames / trusses / buckling, stresses and fatigue, machine
                 elements, ISO fits and stack-ups, vibrations, mechanisms, robotics, fluids, thermodynamics,
                 materials, reliability, quality, sheet metal, machining, vehicles, tribology, uncertainty budgets
  mech_plot      (writes PNG charts in the chat's outputs folder) shear / moment / deflection diagrams, linkage and
                 cam curves, trajectories, pump and system curves, Haigh (Goodman) diagram, Mohr's circle, Weibull
                 plot, control chart, any x-y series
  mech_drawing   (writes DXF + PNG + PDF in the outputs folder) a technical drawing sheet: frame, title block,
                 views at a scale, computed dimensions (the DXF is written by the create_dxf machinery)
  mech_fit       (main loop, keyword-only, read-only) ISO 286 limits of a fit such as 25 H7/g6 without delegating
"""

from __future__ import annotations

import asyncio
import inspect  # noqa: F401
import json
import math  # noqa: F401
from pathlib import Path
from typing import Any, Callable

import numpy as np

from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult, truncate  # noqa: F401
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.framework.compute_catalogue import CATALOGUE, ComputeCatalogue, signature
from engine.domains.engineering.mechanics import tool_specs
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.engineering.mechanics.main_tools import (  # noqa: F401  (re-exported: every old name stays here)
    ERRORS, MAX_RESULT_CHARS, RESULT_NOTE, MechFitTool, _call, _clean, _fit, _flags, _result)


def _operations() -> dict[str, Callable]:
    from engine.domains.science.chemistry.stats import uncertainty_budget
    from engine.domains.engineering.mechanics import (dynamics, elements, fits, fluids, materials, mechanisms, practice, sections,
                                  strength, structures, thermo, units)

    return {
        # units and sections
        "convert": units.convert, "section": sections.section,
        # statics and structures
        "beam": structures.beam, "frame": structures.frame, "truss": structures.truss,
        "buckling": structures.buckling,
        # strength of materials
        "stress_state": strength.stress_state, "shaft_stress": strength.shaft_stress, "axial": strength.axial,
        "notch_sensitivity": strength.notch_sensitivity, "stress_concentration": strength.stress_concentration,
        "endurance_limit": strength.endurance_limit, "fatigue": strength.fatigue, "miner": strength.miner,
        "thick_cylinder": strength.cylinder, "shrink_fit": strength.shrink_fit, "hertz": strength.hertz,
        # machine elements
        "shaft_diameter": elements.shaft_diameter, "bearing_life": elements.bearing_life,
        "gear_pair": elements.gear_pair, "gear_train": elements.gear_train, "planetary": elements.planetary,
        "bolt": elements.bolt, "spring": elements.spring, "parallel_key": elements.parallel_key,
        "belt": elements.belt, "chain": elements.chain, "disc_clutch": elements.disc_clutch,
        "fillet_weld": elements.fillet_weld, "weld_group": elements.weld_group,
        # tolerances
        "fit": fits.fit, "tolerance_zone": fits.limits, "stack_up": fits.stack_up,
        "general_tolerance": fits.general_tolerance, "roughness": fits.roughness,
        # dynamics, rational mechanics, robotics
        "sdof": dynamics.sdof, "modes": dynamics.modes, "critical_speed": dynamics.critical_speed,
        "balancing": dynamics.balancing, "permissible_unbalance": dynamics.permissible_unbalance,
        "pendulum": dynamics.pendulum, "projectile": dynamics.projectile, "inertia": dynamics.inertia,
        "impact": dynamics.impact, "planar_fk": dynamics.planar_fk, "planar_ik": dynamics.planar_ik,
        "dh_chain": dynamics.dh_chain, "trajectory": dynamics.trajectory,
        # mechanisms
        "grashof": mechanisms.grashof, "four_bar": mechanisms.four_bar, "slider_crank": mechanisms.slider_crank,
        "cam": mechanisms.cam,
        # fluids
        "fluid_properties": fluids.fluid_properties, "friction_factor": fluids.friction_factor,
        "pipe": fluids.pipe, "pump_point": fluids.pump_point, "npsh_available": fluids.npsh_available,
        "affinity": fluids.affinity, "fluid_cylinder": fluids.cylinder, "orifice": fluids.orifice,
        # thermodynamics, heat transfer, building services
        "otto": thermo.otto, "diesel": thermo.diesel, "brayton": thermo.brayton, "carnot": thermo.carnot,
        "wall": thermo.wall, "exchanger": thermo.exchanger, "pipe_convection": thermo.pipe_convection,
        "heat_load": thermo.heat_load, "expansion": thermo.expansion,
        # materials
        "material": materials.lookup, "select_material": materials.select,
        # reliability, quality, workshop, vehicles, tribology
        "availability": practice.availability, "system_reliability": practice.system_reliability,
        "weibull": practice.weibull, "fmea": practice.fmea, "xbar_r": practice.xbar_r,
        "capability": practice.capability, "bend": practice.bend, "bending_force": practice.bending_force,
        "cutting": practice.cutting, "part_cost": practice.part_cost, "vehicle": practice.vehicle,
        "braking": practice.braking, "engine": practice.engine, "archard": practice.archard,
        "plain_bearing": practice.plain_bearing, "oil_viscosity": practice.oil_viscosity,
        "uncertainty": uncertainty_budget,
    }


COMPUTE_OPERATIONS = (
    "convert", "section", "beam", "frame", "truss", "buckling", "stress_state", "shaft_stress", "axial",
    "notch_sensitivity", "stress_concentration", "endurance_limit", "fatigue", "miner", "thick_cylinder",
    "shrink_fit", "hertz", "shaft_diameter", "bearing_life", "gear_pair", "gear_train", "planetary", "bolt",
    "spring", "parallel_key", "belt", "chain", "disc_clutch", "fillet_weld", "weld_group", "fit", "tolerance_zone",
    "stack_up", "general_tolerance", "roughness", "sdof", "modes", "critical_speed", "balancing",
    "permissible_unbalance", "pendulum", "projectile", "inertia", "impact", "planar_fk", "planar_ik", "dh_chain",
    "trajectory", "grashof", "four_bar", "slider_crank", "cam", "fluid_properties", "friction_factor", "pipe",
    "pump_point", "npsh_available", "affinity", "fluid_cylinder", "orifice", "otto", "diesel", "brayton", "carnot",
    "wall", "exchanger", "pipe_convection", "heat_load", "expansion", "material", "select_material", "availability",
    "system_reliability", "weibull", "fmea", "xbar_r", "capability", "bend", "bending_force", "cutting",
    "part_cost", "vehicle", "braking", "engine", "archard", "plain_bearing", "oil_viscosity", "uncertainty",
)


_signature = signature            # the electrical and other tools import it from here


def _compute(operation: str, args: dict) -> tuple[Any, list[str]]:
    from engine.domains.engineering.mechanics import units

    with units.recording() as inputs:
        data = _call(_operations()[operation], args)
    return data, list(inputs)


# the operations most runs use, described in full; the others by name (their arguments: operation="catalogue")
COMMON_OPERATIONS = ("convert", "section", "beam", "buckling", "stress_state", "fatigue", "shaft_diameter",
                     "bearing_life", "gear_pair", "bolt", "spring", "fit", "sdof", "pipe", "material", "capability",
                     "weibull")
CATALOGUE_OF = ComputeCatalogue(_operations, COMMON_OPERATIONS)


class MechComputeTool(DomainTool):
    name = "mech_compute"
    group = "science"
    read_only = True                    # computes only, in CarlEgid's process: no file written, nothing sent
    description = (
        "Mechanical engineering numbers computed by CarlEgid's code (deterministic, numpy in-process): units, "
        "sections, beams / frames / trusses / buckling, stress states and fatigue, machine elements (shafts, "
        "bearings, gears, bolts, springs, keys, belts, chains, welds), ISO fits and stack-ups, vibrations, "
        "mechanisms, planar robotics, fluids, thermodynamics and heat transfer, materials (a table of EN minimum "
        "or typical values), reliability, quality, sheet metal, machining, vehicles, tribology, uncertainty budgets. Use it "
        "instead of estimating; charts: mech_plot; drawings: mech_drawing. Quantities with units ('12 kN', '300 "
        "MPa', '25 mm', '1500 rpm'); a bare number is SI and reported as assumed; temperatures need a unit. Beam "
        "loads are positive downward. Common operations: " + ", ".join(COMMON_OPERATIONS) + ". Each operation's "
        "arguments: operation='catalogue' with args {operation: '<name>'}. The result lists the inputs understood, "
        "a check computed another way where one exists and ATTENTION lines.")
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": [CATALOGUE, *COMPUTE_OPERATIONS],
                      "description": "The computation ('catalogue': the arguments of one operation)"},
        "args": {"type": "object", "description": "The operation's keyword arguments (operation='catalogue')"}},
        "required": ["operation"]}
    operations = CATALOGUE_OF             # per-operation arguments, validated and shown on demand
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Mechanics computation: {operation}", operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation == CATALOGUE:
            return ToolResult(CATALOGUE_OF.lookup(arguments.get("args") if isinstance(arguments.get("args"), dict)
                                                  else {}))
        if operation not in COMPUTE_OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(COMPUTE_OPERATIONS)}")
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        await context.status(msg("Mechanics: computing {operation}", operation=operation.replace("_", " ")))
        try:
            data, inputs = await asyncio.to_thread(_compute, operation, dict(args))
        except ERRORS as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result(f"mechanics {operation}", data, inputs)


# --------------------------------------------------------------------------- #
# mech_plot
# --------------------------------------------------------------------------- #

PLOT_OPERATIONS = ("beam", "four_bar", "slider_crank", "cam", "trajectory", "pump", "haigh", "mohr", "weibull",
                   "control_chart", "xy")


def _charts(operation: str, args: dict, folder: Path, stem: str) -> tuple[list[Path], Any, list[str]]:
    from engine.domains.science.chemistry.plots import chart
    from engine.domains.engineering.mechanics import dynamics, fluids, mechanisms, practice, strength, structures, units

    files: list[Path] = []

    def draw(series, name, title, xlabel, ylabel, vlines=()):
        files.append(chart(series, folder, f"{stem}_{name}" if name else stem, title, xlabel, ylabel,
                           vlines=vlines))

    with units.recording() as inputs:
        if operation == "beam":
            data = _call(structures.beam, args)
            x = data["_x"]
            draw([{"x": x, "y": data["_V"] / 1e3, "label": "V (kN)"}], "shear", "Shear force", "x (m)", "V (kN)")
            draw([{"x": x, "y": data["_M"] / 1e3, "label": "M (kN·m), sagging +"}], "moment", "Bending moment",
                 "x (m)", "M (kN·m)")
            draw([{"x": x, "y": data["_v"] * 1e3, "label": "v (mm)"}], "deflection", "Deflection", "x (m)", "v (mm)")
        elif operation == "four_bar":
            data = _call(mechanisms.four_bar, {k: v for k, v in args.items() if k != "crank_angle"})
            rows = data["_rows"]
            crank = [r["crank_deg"] for r in rows]
            draw([{"x": crank, "y": [r["rocker_deg"] for r in rows], "label": "rocker (deg)"},
                  {"x": crank, "y": [r["transmission_angle_deg"] for r in rows], "label": "transmission angle"}],
                 "angles", "Four-bar linkage", "crank angle (deg)", "deg")
            draw([{"x": crank, "y": [r["omega4_rad_s"] for r in rows], "label": "ω4 (rad/s)"},
                  {"x": crank, "y": [r["omega3_rad_s"] for r in rows], "label": "ω3 (rad/s)"}],
                 "velocities", "Angular velocities", "crank angle (deg)", "rad/s")
            if rows and "coupler_point_m" in rows[0]:
                draw([{"x": [r["coupler_point_m"][0] * 1e3 for r in rows],
                       "y": [r["coupler_point_m"][1] * 1e3 for r in rows], "label": "coupler point", "style":
                       "points"}], "coupler", "Coupler curve (axes not to scale)", "x (mm)", "y (mm)")
        elif operation == "slider_crank":
            data = _call(mechanisms.slider_crank, {k: v for k, v in args.items() if k != "crank_angle"})
            rows = data["_rows"]
            crank = [r["crank_deg"] for r in rows]
            draw([{"x": crank, "y": [r["x_mm"] for r in rows], "label": "x (mm)"}], "position", "Slider position",
                 "crank angle (deg)", "mm")
            draw([{"x": crank, "y": [r["v_m_s"] for r in rows], "label": "v (m/s)"}], "velocity", "Slider velocity",
                 "crank angle (deg)", "m/s")
            draw([{"x": crank, "y": [r["a_m_s2"] for r in rows], "label": "a (m/s²)"}], "acceleration",
                 "Slider acceleration", "crank angle (deg)", "m/s²")
        elif operation == "cam":
            data = _call(mechanisms.cam, args)
            theta = data["_theta"]
            draw([{"x": theta, "y": data["_s"] * 1e3, "label": "s (mm)"}], "displacement", "Follower displacement",
                 "cam angle (deg)", "mm")
            draw([{"x": theta, "y": data["_v"] * 1e3, "label": "ds/dθ (mm/rad)"}], "velocity",
                 "Follower velocity (per radian)", "cam angle (deg)", "mm/rad")
            draw([{"x": theta, "y": data["_a"] * 1e3, "label": "d²s/dθ² (mm/rad²)"}], "acceleration",
                 "Follower acceleration (per radian²)", "cam angle (deg)", "mm/rad²")
        elif operation == "trajectory":
            data = _call(dynamics.trajectory, args)
            t = data["_t"]
            draw([{"x": t, "y": data["_q"], "label": "q"}, {"x": t, "y": data["_v"], "label": "dq/dt"},
                  {"x": t, "y": data["_a"], "label": "d²q/dt²"}], "", "Joint trajectory", "t (s)", "")
        elif operation == "pump":
            data = _call(fluids.pump_point, args)
            fit = data["pump_fit"]
            unit = args.get("flow_unit", "m3/h")
            factor = units.q(f"1 {unit}", "flow")
            top = max(p[0] for p in args["pump_curve"]) * 1.1
            flows = np.linspace(0, top, 100)
            si = flows * factor
            hstat = units.q(args.get("static_head", 0), "length")
            k = (data["check"]["system_head_m"] - hstat) / (data["flow"] * factor) ** 2
            draw([{"x": flows, "y": fit["a"] + fit["b"] * si + fit["c"] * si ** 2, "label": "pump"},
                  {"x": flows, "y": hstat + k * si ** 2, "label": "system"},
                  {"x": [p[0] for p in args["pump_curve"]], "y": [p[1] for p in args["pump_curve"]],
                   "label": "pump data", "style": "points"}], "", "Pump and system curves", f"Q ({unit})", "H (m)",
                 vlines=[(data["flow"], f"Q = {data['flow']:.3g}")])
        elif operation == "haigh":
            data = _call(strength.fatigue, args)
            se, sut, sy = data["Se_MPa"], data["Sut_MPa"], data["Sy_MPa"]
            m = np.linspace(0, sut, 200)
            draw([{"x": m, "y": se * (1 - m / sut), "label": "Goodman"},
                  {"x": m, "y": se * (1 - (m / sut) ** 2), "label": "Gerber"},
                  {"x": m[m <= sy], "y": se * (1 - m[m <= sy] / sy), "label": "Soderberg"},
                  {"x": m[m <= sy], "y": sy - m[m <= sy], "label": "Langer (yield)"},
                  {"x": [data["sigma_m_MPa"]], "y": [data["sigma_a_MPa"]], "label": "load point", "style": "points"}],
                 "", "Haigh diagram", "σm (MPa)", "σa (MPa)")
        elif operation == "mohr":
            data = _call(strength.stress_state, args)
            if "mohr_circle" not in data:
                raise ValueError("Mohr's circle is drawn for plane stress (sx, sy, txy)")
            c, r = data["mohr_circle"]["centre_MPa"], data["mohr_circle"]["radius_MPa"]
            angle = np.linspace(0, 2 * np.pi, 361)
            sx, sy_ = units.q(args.get("sx", 0), "stress") / 1e6, units.q(args.get("sy", 0), "stress") / 1e6
            txy = units.q(args.get("txy", 0), "stress") / 1e6
            draw([{"x": c + r * np.cos(angle), "y": r * np.sin(angle), "label": "Mohr's circle"},
                  {"x": [sx, sy_], "y": [txy, -txy], "label": "x / y faces", "style": "points"}], "",
                 "Mohr's circle (axes not to scale)", "σ (MPa)", "τ (MPa)")
        elif operation == "weibull":
            data = _call(practice.weibull, args)
            t = np.sort(np.asarray(args["times"], dtype=float))
            n = t.size
            ranks = (np.arange(1, n + 1) - 0.3) / (n + 0.4)
            line = np.linspace(np.log(t.min()), np.log(t.max()), 50)
            draw([{"x": np.log(t), "y": np.log(-np.log(1 - ranks)), "label": "data (median ranks)", "style": "points"},
                  {"x": line, "y": data["beta"] * (line - np.log(data["eta"])), "label": "fit"}], "",
                 f"Weibull plot β = {data['beta']:.3g}, η = {data['eta']:.4g}", "ln t", "ln(-ln(1-F))")
        elif operation == "control_chart":
            data = _call(practice.xbar_r, args)
            index = list(range(1, len(data["means"]) + 1))
            limits = data["limits"]["xbar"]
            draw([{"x": index, "y": data["means"], "label": "subgroup mean", "style": "points"},
                  {"x": index, "y": data["means"], "label": ""},
                  {"x": index, "y": [limits["UCL"]] * len(index), "label": "UCL"},
                  {"x": index, "y": [limits["CL"]] * len(index), "label": "CL"},
                  {"x": index, "y": [limits["LCL"]] * len(index), "label": "LCL"}], "", "X̄ chart", "subgroup", "")
        elif operation == "xy":
            series = args.get("series") or []
            if not series:
                raise ValueError("give series [{x, y, label, style}]")
            data = {"series": len(series)}
            draw(series, "", str(args.get("title") or ""), str(args.get("xlabel") or ""), str(args.get("ylabel") or ""))
        else:
            raise ValueError(f"unknown chart {operation!r}")
    return files, data, list(inputs)


class MechPlotTool(DomainTool):
    name = "mech_plot"
    group = "science"
    read_only = False                   # writes new PNG files in the chat's outputs folder
    description = (
        "Draws mechanics charts as new PNG files in the chat's outputs folder (an existing name gets a numbered "
        "suffix, nothing is overwritten), computed by CarlEgid's code from the same args as mech_compute: beam "
        "(shear, moment, deflection), four_bar (angles, velocities, coupler curve), slider_crank, cam, trajectory, "
        "pump (pump and system curves), haigh (Goodman / Gerber / Soderberg / Langer with the load point), mohr "
        "(plane stress), weibull, control_chart (X-bar), xy series. Numbers alone: mech_compute. Each chart's "
        "arguments: find_tools 'mech_plot <operation>'."
    )
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": list(PLOT_OPERATIONS), "description": "The chart"},
        "args": {"type": "object", "description": "Arguments of the computation (as in mech_compute)"},
        "filename": {"type": "string", "description": "File name without extension (mechanics_<operation> when "
                                                      "absent)"}}, "required": ["operation"]}
    operations = tool_specs.plot_catalogue()
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Mechanics chart ({operation}) in the chat's outputs folder",
                   operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in PLOT_OPERATIONS:
            return ToolResult.failure(f"unknown chart {operation!r}: one of {', '.join(PLOT_OPERATIONS)}")
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        stem = str(arguments.get("filename") or f"mechanics_{operation}")
        await context.status(msg("Mechanics: drawing {operation}", operation=operation.replace("_", " ")))
        try:
            files, data, inputs = await asyncio.to_thread(_charts, operation, dict(args),
                                                          context.workspace / "outputs", stem)
        except ERRORS as exc:
            return ToolResult.failure(f"not drawn: {exc}")
        return _result(f"mechanics chart {operation}", data, inputs, files)


# --------------------------------------------------------------------------- #
# mech_drawing
# --------------------------------------------------------------------------- #

class MechDrawingTool(DomainTool):
    name = "mech_drawing"
    group = "documents"
    read_only = False                   # writes a new DXF, its preview and a PDF in the chat's outputs folder
    description = (
        "Technical drawing sheet (ISO 5457-style frame, ISO 7200-style title block) written as a new DXF + PNG "
        "preview + PDF (from the preview) in the chat's outputs folder (an existing name gets a numbered suffix). "
        "Views place create_dxf entities given in part millimetres at a scale on the sheet; dimension values are "
        "computed from the part coordinates. For a free-form DXF use create_dxf; for the numbers mech_compute."
    )
    input_schema = {"type": "object", "properties": {
        "size": {"type": "string", "enum": ["A4", "A3", "A2", "A1", "A0"], "description": "Sheet size",
                 "default": "A3"},
        "orientation": {"type": "string", "description": "Sheet orientation: 'portrait', anything else landscape",
                        "default": "landscape"},
        "views": tool_specs.VIEWS, "dimensions": tool_specs.DIMENSIONS, "title": tool_specs.TITLE,
        "notes": {"type": "array", "items": {"type": "string"}, "description": "Notes written on the sheet"},
        "version": {"type": "string", "enum": ["R12", "R2000"], "description": "DXF version", "default": "R2000"},
        "filename": {"type": "string", "description": "File name without extension", "default": "drawing"}}}
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Technical drawing {name} (DXF and PDF) in the chat's outputs folder",
                   name=str(arguments.get("filename") or "drawing"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.mechanics.drawing import DrawingError, sheet
        from engine.formats.scientific_files.plot import unique_output
        from engine.tools.formats.cad import CreateDxfTool

        try:
            built = sheet(str(arguments.get("size") or "A3"), str(arguments.get("orientation") or "landscape"),
                          arguments.get("views") or [], arguments.get("dimensions") or [],
                          arguments.get("title") if isinstance(arguments.get("title"), dict) else None,
                          [str(n) for n in arguments.get("notes") or []])
        except (DrawingError, KeyError, TypeError, ValueError) as exc:
            return ToolResult.failure(f"drawing not built: {exc}")
        await context.status(msg("Mechanics: drawing the sheet"))
        written = await CreateDxfTool().run({"entities": built["entities"], "layers": built["layers"], "units": "mm",
                                             "version": arguments.get("version") or "R2000",
                                             "check_layers": ["FRAME"],
                                             "filename": arguments.get("filename") or "drawing"}, context)
        if not written.ok:
            return written
        files = list(written.files)
        preview = next((f for f in files if Path(f).suffix == ".png"), None)
        if preview is not None:
            try:
                from PIL import Image

                pdf = unique_output(Path(preview).parent, Path(files[0]).stem, ".pdf")
                with Image.open(preview) as image:
                    image.convert("RGB").save(pdf, "PDF", resolution=150)
                files.append(pdf)
            except OSError as exc:
                written = ToolResult(written.output + f"\nPDF not written: {exc}", files=files)
        report = _clean(built["dimensions"])
        text = (f"Technical drawing sheet {built['sheet_mm'][0]:g} x {built['sheet_mm'][1]:g} mm.\n"
                f"Dimensions (values computed from the part coordinates): {json.dumps(report, ensure_ascii=False)}\n"
                f"{written.output}")
        if len(files) > len(written.files):
            text += f"\nPDF (from the preview): {files[-1]}"
        return ToolResult(text, files=files)


AGENT_TOOLS = (MechComputeTool, MechPlotTool, MechDrawingTool)
