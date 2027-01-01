"""
Tools of the "Architecture & Civil Engineering" domain agent (engine/domains/engineering/architecture/agent.py). Every
number is COMPUTED by engine/domains/engineering/architecture (numpy and the standard library, in CarlEgid's own process), never by the
model; each result names the norm clause it applies, carries an independent "check" where one exists and the
warnings of the failed checks, and says that it does not replace the signing professional.

  arch_compute  (read-only) seismic action and analyses (NTC 2018), loads and combinations, RC / timber / CLT
                sections, geotechnics, building physics (U, Glaser, mould, energy, acoustics, daylight), dwelling
                rules, urban indices, condominium tables, valuations, survey (traverses, levelling, polar,
                setting out, coordinate systems), computo metrico, SAL, CPM schedules
  arch_plot     (writes PNG charts in the chat's outputs folder) response spectra, Glaser diagram, Gantt chart,
                traverse, slope with the critical circle, reverberation times
  arch_read     (read-only, file read scope) survey and model files: Leica GSI, LandXML, RINEX, LAS / LAZ
                headers, IFC summaries, Sweet Home 3D homes (summary + plan PNG / SVG in outputs), price lists (CSV / Excel), the NTC seismic grid at a point
  arch_export   (writes NEW files in the outputs folder) schedules as MS Project XML; DWG -> DXF and DXF -> DWG
                with the converter installed for this OS (ODA File Converter, else LibreDWG), never in place
"""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable

import numpy as np

from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.domains.engineering.architecture import tool_specs
from engine.domains.framework.compute_catalogue import CATALOGUE
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.framework.operation_specs import catalogue_answer, function_catalogue
from engine.domains.engineering.mechanics.main_tools import _call, _clean, _flags
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView

MAX_RESULT_CHARS = 24_000
RESULT_NOTE = ("Report these computed values as they are (never add numbers of your own), with their units, the "
               "norm clause and the assumptions; say whether the check agrees and repeat every ATTENTION line. For "
               "real structures and buildings say that the calculation does not replace the qualified engineer / "
               "architect / geometra who signs it, nor the municipal / Genio Civile authorisations.")
GRID_PATH = "~/.local/share/carlegid/architecture/ntc2018_grid.csv"


def _errors() -> tuple[type[Exception], ...]:
    return (ValueError, KeyError, IndexError, TypeError, ZeroDivisionError, OverflowError, np.linalg.LinAlgError)


def _operations() -> dict[str, Callable]:
    from engine.domains.engineering.architecture import concrete, geotech, loads, physics, quantities, seismic, survey, timber, urban

    return {
        # seismic (NTC 2018 §3.2, §7.3)
        "return_period": seismic.return_period, "interpolate_tr": seismic.interpolate_tr,
        "spectrum": seismic.spectrum, "linear_static": seismic.linear_static, "modal": seismic.modal,
        # actions
        "combinations": loads.combinations, "imposed_load": loads.imposed_load, "snow_load": loads.snow_load,
        "wind_pressure": loads.wind_pressure,
        # structures
        "concrete_class": concrete.concrete_class, "rc_section": concrete.rc_section,
        "timber_material": timber.timber_material, "timber_beam": timber.timber_beam, "clt_panel": timber.clt_panel,
        # geotechnics
        "bearing_capacity": geotech.bearing_capacity, "settlement": geotech.settlement,
        "earth_pressure": geotech.earth_pressure, "retaining_wall": geotech.retaining_wall,
        "slope_stability": geotech.slope_stability, "pile_capacity": geotech.pile_capacity,
        # building physics and dwelling rules
        "u_value": physics.u_value, "glaser": physics.glaser, "surface_condensation": physics.surface_condensation,
        "climate_zone": physics.climate_zone, "heating_energy": physics.heating_energy,
        "reverberation": physics.reverberation, "mass_law": physics.mass_law,
        "acoustic_requirements": physics.acoustic_requirements, "daylight": physics.daylight,
        "dwelling_check": physics.dwelling_check,
        # urban planning, property, condominium
        "polygon_area": urban.polygon_area, "split_area": urban.split_area, "urban_indices": urban.urban_indices,
        "commercial_area": urban.commercial_area, "millesimal": urban.millesimal, "stair_table": urban.stair_table,
        "expense_split": urban.expense_split, "valuation": urban.valuation, "cadastral_value": urban.cadastral_value,
        # survey
        "traverse": survey.traverse, "levelling": survey.levelling, "polar": survey.polar,
        "setting_out": survey.setting_out, "transform": survey.transform,
        # costs and site
        "bill_of_quantities": quantities.bill_of_quantities, "progress": quantities.progress,
        "schedule": quantities.schedule,
    }


COMPUTE_OPERATIONS = (
    "return_period", "interpolate_tr", "spectrum", "linear_static", "modal", "combinations", "imposed_load",
    "snow_load", "wind_pressure", "concrete_class", "rc_section", "timber_material", "timber_beam", "clt_panel",
    "bearing_capacity", "settlement", "earth_pressure", "retaining_wall", "slope_stability", "pile_capacity",
    "u_value", "glaser", "surface_condensation", "climate_zone", "heating_energy", "reverberation", "mass_law",
    "acoustic_requirements", "daylight", "dwelling_check", "polygon_area", "split_area", "urban_indices",
    "commercial_area", "millesimal", "stair_table", "expense_split", "valuation", "cadastral_value", "traverse",
    "levelling", "polar", "setting_out", "transform", "bill_of_quantities", "progress", "schedule",
)


def _result(title: str, data: Any, inputs: list[str], files: list[Path] | None = None) -> ToolResult:
    clean = _clean(data)
    text = f"{title} — computed by CarlEgid."
    if inputs:
        text += "\nInputs understood (SI): " + "; ".join(inputs)
    text += "\nResult: " + truncate(json.dumps(clean, ensure_ascii=False, separators=(", ", ": ")), MAX_RESULT_CHARS)
    flags = list(dict.fromkeys(_flags(clean)))
    if flags:
        text += "\nATTENTION: " + " | ".join(flags)
    if files:
        text += "\nCreated:\n" + "\n".join(f"- {f}" for f in files)
    return ToolResult(f"{text}\n{RESULT_NOTE}", files=list(files or []))


def _compute(operation: str, args: dict) -> tuple[Any, list[str]]:
    from engine.domains.engineering.mechanics import units

    with units.recording() as inputs:
        data = _call(_operations()[operation], args)
    return data, list(inputs)


class ArchComputeTool(DomainTool):
    name = "arch_compute"
    group = "science"
    read_only = True                    # computes only, in CarlEgid's process: no file written, nothing sent
    description = (
        "Architecture, civil engineering and geometra calculations computed by CarlEgid's code (deterministic, "
        "in-process) following the Italian norms (NTC 2018, Eurocodes with the national annexes, DM 236/89, DM "
        "5/7/1975, DPR 138/98...): seismic spectra and analyses, loads and combinations, RC / timber / CLT "
        "sections, geotechnics (bearing capacity, settlement, earth pressure, retaining walls, Bishop slopes, "
        "piles), building physics (U, Glaser, condensation, energy, acoustics, daylight), dwelling rules, urban "
        "indices, condominium tables, valuations, survey (traverse, levelling, polar, setting out, transforms), "
        "bills of quantities, SAL, CPM schedules. Each result names the clause applied and its checks; it does not "
        "replace the signing professional. Use it instead of estimating; charts: arch_plot. Quantities with units "
        "('30 cm', '120 kNm', '19 kN/m3'); bare angles are degrees (survey angles: gon unless unit='deg'); ag as a "
        "fraction of g. Each operation's arguments: operation='catalogue' with args {operation: '<name>'}.")
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": [CATALOGUE, *COMPUTE_OPERATIONS],
                      "description": "The computation ('catalogue': the arguments of one operation)"},
        "args": {"type": "object", "description": "The operation's keyword arguments (operation='catalogue')"}},
        "required": ["operation"]}
    operations = function_catalogue(_operations)
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Architecture computation: {operation}", operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation == CATALOGUE:
            return ToolResult(catalogue_answer(self, arguments.get("args")))
        if operation not in COMPUTE_OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(COMPUTE_OPERATIONS)}")
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        await context.status(msg("Architecture: computing {operation}", operation=operation.replace("_", " ")))
        try:
            data, inputs = await asyncio.to_thread(_compute, operation, dict(args))
        except _errors() as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result(f"architecture {operation}", data, inputs)


# --------------------------------------------------------------------------- #
# arch_plot
# --------------------------------------------------------------------------- #

PLOT_OPERATIONS = ("spectrum", "glaser", "gantt", "traverse", "slope", "reverberation")


def _charts(operation: str, args: dict, folder: Path, stem: str) -> tuple[list[Path], Any, list[str]]:
    from engine.domains.engineering.architecture import geotech, physics, quantities, seismic, survey
    from engine.domains.science.chemistry.plots import chart
    from engine.domains.engineering.mechanics import units

    files: list[Path] = []

    def draw(series, name, title, xlabel, ylabel, vlines=()):
        files.append(chart(series, folder, f"{stem}_{name}" if name else stem, title, xlabel, ylabel,
                           vlines=vlines))

    with units.recording() as inputs:
        if operation == "spectrum":
            periods = [round(0.02 * i, 2) for i in range(201)]
            data = _call(seismic.spectrum, {**args, "periods": periods})
            rows = data["ordinates"]
            series = [{"x": [r["T_s"] for r in rows], "y": [r["Se_g"] for r in rows], "label": "Se elastic (g)"}]
            if "q" in data:
                series.append({"x": [r["T_s"] for r in rows], "y": [r["Sd_g"] for r in rows],
                               "label": f"Sd design, q = {data['q']:g} (g)"})
            draw(series, "", f"NTC 2018 spectrum, soil {data['soil']}, {data['component']}", "T (s)", "S (g)",
                 vlines=[(data["TB"], "TB"), (data["TC"], "TC"), (data["TD"], "TD")])
            data = {k: v for k, v in data.items() if k != "ordinates"}
        elif operation == "glaser":
            data = _call(physics.glaser, args)
            if "design_condition" not in data:
                raise ValueError("the Glaser diagram needs one design condition (T_out, RH_out)")
            rows = data["design_condition"]["interfaces"]
            sd = [r["sd_m"] for r in rows]
            draw([{"x": sd, "y": [r["psat_Pa"] for r in rows], "label": "saturation pressure psat"},
                  {"x": sd, "y": [r["p_Pa"] for r in rows], "label": "vapour pressure p"},
                  {"x": sd, "y": [r["p_Pa"] for r in rows], "label": "", "style": "points"}],
                 "", "Glaser diagram (pressures against sd)", "sd (m)", "Pa")
        elif operation == "gantt":
            data = _call(quantities.schedule, args)
            tasks = data["tasks"]
            series = []
            for i, t in enumerate(tasks):
                label = f"{t['name']}{' *' if t['critical'] else ''}" if len(tasks) <= 12 else ""
                series.append({"x": [t["ES"], max(t["EF"], t["ES"] + 0.05)], "y": [len(tasks) - i] * 2,
                               "label": label})
            draw(series, "", "Gantt chart (* = critical path), rows from the top in task order", "days", "task")
        elif operation == "traverse":
            data = _call(survey.traverse, args)
            pts = data["points"]
            ring = pts + ([pts[0]] if args.get("closed", True) else [])
            series = [{"x": [a["E"], b["E"]], "y": [a["N"], b["N"]], "label": ""} for a, b in zip(ring, ring[1:])]
            series.append({"x": [p["E"] for p in pts], "y": [p["N"] for p in pts], "label": "stations",
                           "style": "points"})
            draw(series, "", "Adjusted traverse (axes not to scale)", "E (m)", "N (m)")
        elif operation == "slope":
            data = _call(geotech.slope_stability, args)
            profile = [[units.q(x, "length"), units.q(y, "length")] for x, y in args["profile"]]
            xc, yc = data["critical_circle"]["centre_m"]
            r = data["critical_circle"]["radius_m"]
            xs = np.linspace(max(xc - r, profile[0][0]), min(xc + r, profile[-1][0]), 200)
            ground = np.interp(xs, [p[0] for p in profile], [p[1] for p in profile])
            arc = yc - np.sqrt(np.maximum(r * r - (xs - xc) ** 2, 0))
            inside = arc <= ground
            draw([{"x": [p[0] for p in profile], "y": [p[1] for p in profile], "label": "ground"},
                  {"x": xs[inside], "y": arc[inside], "label": f"critical circle FS = {data['FS_min']:.2f}"}],
                 "", "Slope stability (Bishop), axes not to scale", "x (m)", "y (m)")
        elif operation == "reverberation":
            data = _call(physics.reverberation, args)
            bands = data["bands"]
            try:
                xs = [float(b["band"]) for b in bands]
                xlabel = "octave band (Hz)"
            except ValueError:
                xs, xlabel = list(range(1, len(bands) + 1)), "band"
            series = [{"x": xs, "y": [b["T_Sabine_s"] for b in bands], "label": "Sabine"},
                      {"x": xs, "y": [b["T_Eyring_s"] for b in bands], "label": "Eyring"}]
            if "target_T_s" in data:
                series.append({"x": xs, "y": [data["target_T_s"]["T_soll_s"]] * len(xs), "label": "target"})
            draw(series, "", "Reverberation time", xlabel, "T (s)")
        else:
            raise ValueError(f"unknown chart {operation!r}")
    return files, data, list(inputs)


class ArchPlotTool(DomainTool):
    name = "arch_plot"
    group = "science"
    read_only = False                   # writes new PNG files in the chat's outputs folder
    description = (
        "Draws architecture / civil engineering charts as new PNG files in the chat's outputs folder (an existing "
        "name gets a numbered suffix, nothing is overwritten), computed by CarlEgid's code from the same args as "
        "arch_compute: spectrum (elastic and design spectra with TB, TC, TD), glaser (one design condition), gantt "
        "(schedule), traverse, slope (profile and critical circle), reverberation. Numbers alone: arch_compute. "
        "Each chart's arguments: find_tools 'arch_plot <operation>'.")
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": list(PLOT_OPERATIONS), "description": "The chart"},
        "args": {"type": "object", "description": "Arguments of the computation (as in arch_compute)"},
        "filename": {"type": "string", "description": "File name without extension (architecture_<operation> "
                                                      "when absent)"}}, "required": ["operation"]}
    operations = tool_specs.plot_catalogue()
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Architecture chart ({operation}) in the chat's outputs folder",
                   operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in PLOT_OPERATIONS:
            return ToolResult.failure(f"unknown chart {operation!r}: one of {', '.join(PLOT_OPERATIONS)}")
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        stem = str(arguments.get("filename") or f"architecture_{operation}")
        await context.status(msg("Architecture: drawing {operation}", operation=operation))
        try:
            files, data, inputs = await asyncio.to_thread(_charts, operation, dict(args),
                                                          context.workspace / "outputs", stem)
        except _errors() as exc:
            return ToolResult.failure(f"not drawn: {exc}")
        return _result(f"architecture chart {operation}", data, inputs, files)


# --------------------------------------------------------------------------- #
# arch_read
# --------------------------------------------------------------------------- #

READ_ACTIONS = ("gsi", "landxml", "rinex", "las", "ifc", "sh3d", "price_list", "seismic_site")


def _agent():
    from engine.domains.framework import registry

    return registry.get("architecture")


def _installed(context: ToolContext, key: str) -> str:
    """Where a dependency of the agent is installed for this OS ("" when missing or not for this OS)."""
    from engine.domains.framework import dependencies

    agent = _agent()
    if agent is None:
        return ""
    deps = [d for d in agent.dependencies if d.key == key]
    services: SettingsView = context.services
    statuses = dependencies.check(deps, services.settings)
    return (statuses[0].found or "installed") if statuses and statuses[0].installed else ""


def _path(raw: str, context: ToolContext) -> Path:
    from engine.coding.workspace.paths import resolve_code_path

    path = resolve_code_path(raw, context)
    if not path.is_file():
        raise ValueError(f"{path} does not exist or is not a file")
    return path


class ArchReadTool(DomainTool):
    name = "arch_read"
    group = "documents"
    read_only = True                    # reads files only
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    description = (
        "Reads survey, model and cost files (nothing is written): gsi (Leica GSI-8/16 observations), landxml "
        "(CgPoint points), rinex (GNSS header: marker, receiver, approximate position), las (LAS / LAZ "
        "header), ifc (IFC 2x3 / 4 summary: schema, project, element counts, storeys, spaces; quantities with "
        "IfcOpenShell when installed), sh3d (Sweet Home 3D home: rooms, areas, walls, openings, furniture; plan "
        "PNG / SVG), price_list (CSV / Excel price list; search words), seismic_site (NTC 2018 ag, F0, Tc* "
        "at lat / lon for a return period, from the 4 nearest Allegato B grid nodes; path optional: the installed "
        "grid)."
    )
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(READ_ACTIONS), "description": "The file kind"},
        "path": {"type": "string", "description": "The file to read (seismic_site: a grid file instead of the "
                                                  "installed one)"},
        "search": {"type": "string", "description": "price_list: words to look for (code or description)"},
        "lat": {"type": "number", "description": "seismic_site: latitude, decimal degrees"},
        "lon": {"type": "number", "description": "seismic_site: longitude, decimal degrees"},
        "return_period": {"type": "number", "exclusiveMinimum": 0, "description": "seismic_site: TR in years"}},
        "required": ["action"]}
    operation_key = "action"
    operations = tool_specs.READ_SPECS
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Read {action} file {path}", action=str(arguments.get("action") or ""),
                   path=str(arguments.get("path") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "").strip().lower()
        if action not in READ_ACTIONS:
            return ToolResult.failure(f"unknown action {action!r}: one of {', '.join(READ_ACTIONS)}")
        try:
            if action == "sh3d":
                data, files = await asyncio.to_thread(self._read_home, arguments, context)
                return _result("Sweet Home 3D home (measured from its plan)", data, [], files)
            data = await asyncio.to_thread(self._read, action, arguments, context)
        except (*_errors(), OSError) as exc:
            return ToolResult.failure(f"not read: {exc}")
        return _result(f"architecture file ({action})", data, [])

    def _read_home(self, arguments: dict, context: ToolContext) -> tuple[dict, list[Path]]:
        """The summary of a .sh3d and its floor plan (PNG + SVG, new files in the chat's outputs folder)."""
        from engine.formats.cad import sh3d
        from engine.security.guards.user_files import free_stem
        from engine.tools.formats.fritzing import _stem

        path = _path(str(arguments.get("path") or ""), context)
        home = sh3d.read_home(path)
        data = sh3d.summary(home)
        outputs = context.workspace / "outputs"
        stem = free_stem(outputs, f"{_stem(path.stem) or 'home'}_plan", [".png", ".svg"])
        files = [sh3d.render_png(home, outputs / f"{stem}.png"), sh3d.render_svg(home, outputs / f"{stem}.svg")]
        return data, files

    def _read(self, action: str, arguments: dict, context: ToolContext) -> Any:
        from engine.domains.engineering.architecture import readers, seismic

        if action == "seismic_site":
            raw = str(arguments.get("path") or "").strip()
            if raw:
                grid = _path(raw, context)
            else:
                grid = Path(GRID_PATH).expanduser()
                if not grid.is_file():
                    from engine.domains.framework import dependencies

                    services: SettingsView = context.services
                    problem = dependencies.require(_agent(), ["ntc_grid"], services.settings)
                    raise ValueError(problem or f"the NTC grid file is not at {grid}")
            if arguments.get("lat") is None or arguments.get("lon") is None or not arguments.get("return_period"):
                raise ValueError("give lat, lon and return_period")
            return seismic.site_parameters(float(arguments["lat"]), float(arguments["lon"]),
                                           float(arguments["return_period"]), grid)
        path = _path(str(arguments.get("path") or ""), context)
        if action == "gsi":
            return readers.read_gsi(path)
        if action == "landxml":
            return readers.read_landxml(path)
        if action == "rinex":
            return readers.read_rinex(path)
        if action == "las":
            return readers.read_las(path)
        if action == "ifc":
            return readers.ifc_summary(path, use_ifcopenshell=bool(_installed(context, "ifcopenshell")))
        return readers.read_price_list(path, str(arguments.get("search") or ""))


# --------------------------------------------------------------------------- #
# arch_export
# --------------------------------------------------------------------------- #

EXPORT_ACTIONS = ("schedule_xml", "dwg_to_dxf", "dxf_to_dwg")
ODA_VERSIONS = ("ACAD9", "ACAD10", "ACAD12", "ACAD14", "ACAD2000", "ACAD2004", "ACAD2007", "ACAD2010", "ACAD2013",
                "ACAD2018")


def dwg_converter(context: ToolContext, action: str) -> tuple[str, str]:
    """(key, program) of the converter for this OS: ODA File Converter first (the most complete), then LibreDWG
    (DWG -> DXF only); ("", "") when none is installed."""
    from engine.domains.framework import dependencies

    agent = _agent()
    for key in ("oda_converter", "libredwg"):
        if key == "libredwg" and action != "dwg_to_dxf":
            continue
        dep = next((d for d in agent.dependencies if d.key == key), None)
        if dep is None or not dependencies.applies(dep):
            continue
        if _installed(context, key):
            program = dependencies._program(dep.target)
            if program:
                return key, program
    return "", ""


class ArchExportTool(DomainTool):
    name = "arch_export"
    group = "documents"
    read_only = False                   # writes NEW files in the chat's outputs folder (never in place)
    path_scope = "file_read"
    description = (
        "Writes new files in the chat's outputs folder (an existing name gets a numbered suffix; the source is "
        "never changed): schedule_xml (the schedule arguments of arch_compute -> Microsoft Project XML, opened by "
        "ProjectLibre / GanttProject / MS Project), dwg_to_dxf / dxf_to_dwg (a copy converted with the converter "
        "installed: ODA File Converter, else LibreDWG for DWG -> DXF only; availability: doctor / capability "
        "discovery; the answer names the one used)."
    )
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(EXPORT_ACTIONS), "description": "What to write"},
        "path": {"type": "string", "description": "dwg_to_dxf / dxf_to_dwg: the drawing to convert"},
        "version": {"type": "string", "enum": list(ODA_VERSIONS), "description": "DWG / DXF version (ODA "
                                                                                 "converter)", "default": "ACAD2018"},
        "args": {"type": "object", "description": "schedule_xml: the arguments of arch_compute's schedule operation "
                                                  "(find_tools 'arch_compute schedule')"},
        "name": {"type": "string", "description": "schedule_xml: project name", "default": "Schedule"},
        "filename": {"type": "string", "description": "File name without extension (schedule, or the source's "
                                                      "name, when absent)"}}, "required": ["action"]}
    operation_key = "action"
    operations = tool_specs.EXPORT_SPECS
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Architecture export ({action}) in the chat's outputs folder",
                   action=str(arguments.get("action") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.scientific_files.plot import unique_output

        action = str(arguments.get("action") or "").strip().lower()
        if action not in EXPORT_ACTIONS:
            return ToolResult.failure(f"unknown action {action!r}: one of {', '.join(EXPORT_ACTIONS)}")
        outputs = context.workspace / "outputs"
        if action == "schedule_xml":
            from engine.domains.engineering.architecture import quantities

            args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
            try:
                plan = quantities.schedule(**args)
                xml = quantities.ms_project_xml(plan, str(arguments.get("name") or "Schedule"),
                                                args.get("start_date"))
            except _errors() as exc:
                return ToolResult.failure(f"schedule not written: {exc}")
            target = unique_output(outputs, str(arguments.get("filename") or "schedule"), ".xml")
            await asyncio.to_thread(target.write_text, xml, "utf-8")
            return ToolResult(f"Microsoft Project XML written ({len(plan['tasks'])} tasks, "
                              f"{plan['duration_days']:g} days, critical path {' -> '.join(plan['critical_path'])}):"
                              f"\n- {target}", files=[target])
        try:
            source = _path(str(arguments.get("path") or ""), context)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        wanted = ".dwg" if action == "dwg_to_dxf" else ".dxf"
        if source.suffix.lower() != wanted:
            return ToolResult.failure(f"{action} needs a {wanted} file")
        key, program = dwg_converter(context, action)
        if not program:
            from engine.domains.framework import dependencies

            keys = ["oda_converter"] if action == "dxf_to_dwg" else ["oda_converter", "libredwg"]
            agent = _agent()
            hints = [dependencies.missing_message(d) for d in agent.dependencies
                     if d.key in keys and dependencies.applies(d)]
            return ToolResult.failure("No DWG converter is installed on this computer.\n" + "\n".join(hints))
        version = str(arguments.get("version") or "ACAD2018")
        if version not in ODA_VERSIONS:
            return ToolResult.failure(f"version: one of {', '.join(ODA_VERSIONS)}")
        return await self._convert(context, source, action, key, program, version,
                                   str(arguments.get("filename") or source.stem))

    async def _convert(self, context: ToolContext, source: Path, action: str, key: str, program: str, version: str,
                       stem: str) -> ToolResult:
        from engine.coding.workspace.scratch import scratch_dir
        from engine.formats.scientific_files.plot import unique_output
        from engine.tools.media.model3d import _run_program

        out_suffix = ".dxf" if action == "dwg_to_dxf" else ".dwg"
        label = "ODA File Converter" if key == "oda_converter" else "LibreDWG dwg2dxf"
        await context.status(msg("Converting {name} with {program}", name=source.name, program=label))
        # work on a copy in the chat's scratch folder: the user's drawing is never opened for writing
        with tempfile.TemporaryDirectory(dir=scratch_dir(context)) as work:
            work_dir = Path(work)
            in_dir, out_dir = work_dir / "in", work_dir / "out"
            in_dir.mkdir()
            out_dir.mkdir()
            copy = in_dir / f"drawing{source.suffix.lower()}"
            await asyncio.to_thread(shutil.copy2, source, copy)
            if key == "oda_converter":
                command = [program, str(in_dir), str(out_dir), version, out_suffix[1:].upper(), "0", "1",
                           f"*{source.suffix.upper()}"]
            else:
                command = [program, "-y", "-o", str(out_dir / f"drawing{out_suffix}"), str(copy)]
            run = await _run_program(context, command, [in_dir], [out_dir], 300.0, f"{label} {source.name}")
            produced = next(iter(sorted(out_dir.glob(f"*{out_suffix}"))), None)
            if produced is None:
                hint = (" On Linux without a display ODA File Converter needs xvfb-run (sudo apt install xvfb)."
                        if key == "oda_converter" else "")
                return ToolResult.failure(f"{label} did not produce a {out_suffix} file (exit {run.code}): "
                                          f"{truncate(run.output.strip(), 1200)}{hint}")
            target = unique_output(context.workspace / "outputs", stem, out_suffix)
            await asyncio.to_thread(shutil.copy2, produced, target)
        note = ""
        if key == "libredwg":
            note = ("\nLibreDWG support of recent DWG versions is partial: check the drawing (layers, blocks, "
                    "dimensions) and use ODA File Converter if something is missing.")
        return ToolResult(f"{source.name} converted by {label} ({version if key == 'oda_converter' else 'DXF'}):"
                          f"\n- {target}{note}", files=[target])


AGENT_TOOLS = (ArchComputeTool, ArchPlotTool, ArchReadTool, ArchExportTool)
