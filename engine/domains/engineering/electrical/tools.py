"""
Tools of the Electrical & Energy domain agent (engine/domains/engineering/electrical/agent.py). Every number is COMPUTED by
engine/domains/engineering/electrical (numpy and the standard library, in CarlEgid's own process, offline), never by the model: inputs
are quantities with units (a wrong unit is refused, a bare number is SI unless the operation says otherwise), and
results carry a "check" computed another way where one exists, "warnings" for unsafe or impossible values and the
standard or method used.

  elec_compute  (read-only) circuits, three-phase, machines, power electronics, LV installations (IEC 60364 /
                CEI 64-8), grids (per unit, lines, load flow, faults, droop, stability), power plants and economics,
                home energy (PV, battery, payback, EV, heat pump, bands, offers)
  elec_file     (read-only) the field's files: meter / Home Assistant load curves (bands, profile, base load, offers),
                EPW / PVGIS weather files (summary, hourly PV simulation, self-consumption with a battery against a
                meter file), MATPOWER cases (load flow, faults), QElectroTech projects (summary)
  elec_plot     (writes PNG charts in the chat's outputs folder) phasor diagrams, load profiles, monthly bars,
                merit-order curve, wind power curve, PV months, any x-y series
  elec_pvgis    (online, public, declared) PVGIS monthly PV production of a place, or its typical meteorological
                year saved as a CSV in the outputs folder
  energy_band   (main loop, keyword-only, read-only) the Italian F1 / F2 / F3 band of now or of a date-time
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Callable

import numpy as np

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target, truncate
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.framework.compute_catalogue import CATALOGUE, ComputeCatalogue
from engine.domains.engineering.electrical import tool_specs
from engine.domains.engineering.mechanics.main_tools import _call, _clean, _flags
from engine.domains.engineering.electrical.main_tools import EnergyBandTool, _errors  # noqa: F401  (re-exported)
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView

MAX_RESULT_CHARS = 24_000
RESULT_NOTE = ("Report these computed values as they are (never add numbers of your own); give the units, the "
               "assumptions and the standard or method, and say whether the check agrees. On 230 / 400 V and "
               "installations give calculations and explanations only, never instructions for do-it-yourself work on "
               "live parts: a qualified installer designs and certifies the work (in Italy DM 37/2008).")


def _settings(context: ToolContext):
    from engine.core.settings import ElectricalSettings

    services: SettingsView = context.services
    return getattr(services.settings, "electrical", None) or ElectricalSettings()


def _result(title: str, data: Any, inputs: list[str], files: list[Path] | None = None,
            notes: list[str] | None = None) -> ToolResult:
    clean = _clean(data)
    text = f"{title} — computed by CarlEgid."
    if inputs:
        text += "\nInputs understood (SI): " + "; ".join(inputs)
    text += "\nResult: " + truncate(json.dumps(clean, ensure_ascii=False, separators=(", ", ": ")), MAX_RESULT_CHARS)
    flags = list(dict.fromkeys(_flags(clean)))
    if flags:
        text += "\nATTENTION: " + " | ".join(flags)
    if notes:
        text += "\nNotes: " + " | ".join(notes)
    if files:
        text += "\nCreated:\n" + "\n".join(f"- {f}" for f in files)
    return ToolResult(f"{text}\n{RESULT_NOTE}", files=list(files or []))


# --------------------------------------------------------------------------- #
# elec_compute
# --------------------------------------------------------------------------- #

def _operations() -> dict[str, Callable]:
    from engine.domains.engineering.electrical import circuits, grid, home, installations, machines, plants
    from engine.domains.engineering.mechanics import units

    return {
        "convert": units.convert,
        # circuits
        "impedance": circuits.impedance, "ac_power": circuits.ac_power, "pf_correction": circuits.pf_correction,
        "three_phase": circuits.three_phase, "star_delta": circuits.star_delta,
        "unbalanced_star": circuits.unbalanced_star, "network": circuits.network, "harmonics": circuits.harmonics,
        # machines and power electronics
        "transformer": machines.transformer, "induction_motor": machines.induction_motor,
        "motor_nameplate": machines.motor_nameplate, "dc_motor": machines.dc_motor,
        "synchronous_generator": machines.synchronous_generator, "rectifier": machines.rectifier,
        "dc_dc": machines.dc_dc,
        # installations
        "ampacity": installations.ampacity, "voltage_drop": installations.voltage_drop,
        "cable_section": installations.cable_section, "protection": installations.protection,
        "short_circuit": installations.short_circuit, "indirect_contact": installations.indirect_contact,
        "earth_rod": installations.earth_rod, "mcb_trip": installations.mcb_trip,
        "selectivity": installations.selectivity,
        # grids
        "per_unit": grid.per_unit, "line_parameters": grid.line_parameters, "line_model": grid.line_model,
        "load_flow": grid.load_flow, "fault": grid.fault, "droop": grid.droop, "stability": grid.stability,
        # plants and economics
        "lcoe": plants.lcoe, "capacity_factor": plants.capacity_factor, "thermal_plant": plants.thermal_plant,
        "combined_cycle": plants.combined_cycle, "cogeneration": plants.cogeneration, "hydro": plants.hydro,
        "wind": plants.wind, "merit_order": plants.merit_order, "fission_fuel": plants.fission_fuel,
        # home energy
        "tariff_band": home.tariff_band, "compare_offers": home.compare_offers, "pv_estimate": home.pv_estimate,
        "self_consumption": home.self_consumption, "payback": home.payback, "ev_charging": home.ev_charging,
        "heat_pump": home.heat_pump, "solar_thermal": home.solar_thermal, "co2": home.co2,
    }


COMPUTE_OPERATIONS = (
    "convert", "impedance", "ac_power", "pf_correction", "three_phase", "star_delta", "unbalanced_star", "network",
    "harmonics", "transformer", "induction_motor", "motor_nameplate", "dc_motor", "synchronous_generator",
    "rectifier", "dc_dc", "ampacity", "voltage_drop", "cable_section", "protection", "short_circuit",
    "indirect_contact", "earth_rod", "mcb_trip", "selectivity", "per_unit", "line_parameters", "line_model",
    "load_flow", "fault", "droop", "stability", "lcoe", "capacity_factor", "thermal_plant", "combined_cycle",
    "cogeneration", "hydro", "wind", "merit_order", "fission_fuel", "tariff_band", "compare_offers", "pv_estimate",
    "self_consumption", "payback", "ev_charging", "heat_pump", "solar_thermal", "co2",
)


def _compute(operation: str, args: dict) -> tuple[Any, list[str]]:
    from engine.domains.engineering.electrical import units

    with units.recording() as inputs:
        data = _call(_operations()[operation], args)
    return data, list(inputs)


# the operations most runs use, described in full; the others by name (their arguments: operation="catalogue")
COMMON_OPERATIONS = ("impedance", "ac_power", "pf_correction", "three_phase", "voltage_drop", "cable_section",
                     "protection", "short_circuit", "pv_estimate", "payback", "ev_charging", "heat_pump")
CATALOGUE_OF = ComputeCatalogue(_operations, COMMON_OPERATIONS)


class ElecComputeTool(DomainTool):
    name = "elec_compute"
    group = "science"
    read_only = True                    # computes only, in CarlEgid's process: no file written, nothing sent
    description = (
        "Electrical engineering and energy numbers computed by CarlEgid's code (deterministic, in-process, "
        "offline): circuits and phasors, three-phase, machines, power electronics, LV installations (IEC 60364 / "
        "CEI 64-8: voltage drop, cable sections, protections, short circuits), grids (per unit, lines, load flow, "
        "faults, droop, stability), power plants and economics, home energy (PV estimates, batteries, payback, EV "
        "charging, heat pumps, tariff bands, offers). Each result names the standard or method used. "
        "Use it instead of estimating; files: elec_file; charts: elec_plot. "
        "Quantities with units ('230 V', '16 A', '3+4j ohm', '7.4 kW'); a bare number is SI except sections in "
        "mm², electrical angles in degrees, home energy in kWh / kW, plant capacities in MW, grid data per unit. "
        "Three-phase voltages are line-to-line; money is a plain number. Common operations: " +
        ", ".join(COMMON_OPERATIONS) + ". Each operation's arguments: operation='catalogue' with args "
        "{operation: '<name>'}.")
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": [CATALOGUE, *COMPUTE_OPERATIONS],
                      "description": "The computation ('catalogue': the arguments of one operation)"},
        "args": {"type": "object", "description": "The operation's keyword arguments (operation='catalogue')"}},
        "required": ["operation"]}
    operations = CATALOGUE_OF             # per-operation arguments, validated and shown on demand
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Electrical computation: {operation}", operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation == CATALOGUE:
            return ToolResult(CATALOGUE_OF.lookup(arguments.get("args") if isinstance(arguments.get("args"), dict)
                                                  else {}))
        if operation not in COMPUTE_OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(COMPUTE_OPERATIONS)}")
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        await context.status(msg("Electrical: computing {operation}", operation=operation.replace("_", " ")))
        try:
            data, inputs = await asyncio.to_thread(_compute, operation, dict(args))
        except _errors() as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result(f"electrical {operation}", data, inputs)


# --------------------------------------------------------------------------- #
# elec_file
# --------------------------------------------------------------------------- #

FILE_OPERATIONS = ("meter", "weather", "pv_simulation", "self_consumption", "matpower", "qet")


def _file_job(operation: str, paths: dict[str, Path], args: dict, tz: str) -> tuple[Any, list[str]]:
    from engine.domains.engineering.electrical import files, grid, home, units

    notes: list[str] = []
    with units.recording() as inputs:
        if operation == "meter":
            read = files.read_series(paths["path"], args.get("values", "auto"), args.get("column"),
                                     args.get("timestamps", "start"), tz)
            notes += read["notes"]
            data = {"layout": read["layout"], "values": read["values"], **home.consumption(read["series"])}
            if args.get("offers"):
                bands = data["by_band_kWh"]
                scale = float(args.get("scale_to_days", 0) or 0)
                factor = scale / data["days"] if scale and data["days"] else 1.0
                data["offers"] = home.compare_offers(args["offers"], F1=bands["F1"] * factor,
                                                     F2=bands["F2"] * factor, F3=bands["F3"] * factor,
                                                     months=int(args.get("months", 12)),
                                                     contract_kW=args.get("contract_kW"))
                if factor != 1.0:
                    notes.append(f"consumption scaled from {data['days']:.1f} days to {scale:g} days")
        elif operation == "weather":
            data = files.read_weather(paths["path"])["summary"]
        elif operation == "pv_simulation":
            weather = files.read_weather(paths["path"])
            system = {k: v for k, v in args.items() if k in ("peak_power", "tilt", "azimuth", "losses", "albedo",
                                                              "temperature_coefficient", "noct", "inverter_power")}
            data = home.pv_simulation(weather, **system)
        elif operation == "self_consumption":
            if "weather_path" not in paths:
                raise ValueError("self_consumption needs path (meter file) and weather_path (EPW / PVGIS TMY)")
            read = files.read_series(paths["path"], args.get("values", "auto"), args.get("column"),
                                     args.get("timestamps", "start"), tz)
            notes += read["notes"]
            weather = files.read_weather(paths["weather_path"])
            system = {k: v for k, v in args.items() if k in ("peak_power", "tilt", "azimuth", "losses", "albedo",
                                                              "temperature_coefficient", "noct", "inverter_power")}
            pv = home.pv_simulation(weather, keep_hourly=True, **system)
            production: dict[tuple[int, int, int], float] = {}
            for moment, value in zip(files.utc_to_local(pv["_times"], tz), pv["_hourly_kWh"]):
                key = (moment.month, moment.day, moment.hour)
                production[key] = production.get(key, 0.0) + float(value)
            load: dict[tuple[int, int, int], float] = {}
            for moment, value in read["series"]:
                key = (moment.month, moment.day, moment.hour)
                load[key] = load.get(key, 0.0) + value
            keys = sorted(k for k in load if k in production)
            if len(keys) < 24:
                raise ValueError("the meter file and the weather year share fewer than 24 hours")
            battery = {k: v for k, v in args.items() if k in ("battery_kWh", "battery_kW", "round_trip_efficiency",
                                                               "min_soc")}
            data = home.self_consumption([production[k] for k in keys], [load[k] for k in keys], **battery)
            data["hours_compared"] = len(keys)
            data["pv_annual_kWh"] = pv["annual_kWh"]
            notes.append("PV hour by hour from the typical weather year matched to the meter's calendar days "
                         "(month, day, hour)")
        elif operation == "matpower":
            case = files.read_matpower(paths["path"])
            buses, branches, base = grid.matpower_case(case)
            data = {"buses": len(buses), "branches": len(branches), "base_MVA": base,
                    "load_flow": grid.load_flow(buses, branches, base)}
            if args.get("fault_bus") is not None:
                generators = args.get("generators") or []
                if not generators:
                    raise ValueError("fault: give generators [{bus, x (pu subtransient)}]")
                data["fault"] = grid.fault(buses, branches, args["fault_bus"], generators, base,
                                           args.get("Zf", 0), float(args.get("prefault_V", 1.0)),
                                           args.get("base_kV"))
        elif operation == "qet":
            data = files.read_qet(paths["path"])
        else:
            raise ValueError(f"unknown operation {operation!r}")
    return data, list(inputs) + notes


class ElecFileTool(DomainTool):
    name = "elec_file"
    group = "science"
    read_only = True                    # the files are only read; results are computed in CarlEgid's process
    path_scope = PATH_SCOPE_READ
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path", "weather_path")
    description = (
        "Reads the field's files and reports what CarlEgid's code computes from them (deterministic): meter = a "
        "meter / supplier / Home Assistant CSV -> totals by F1 / F2 / F3 band and month, daily profile, base load, "
        "peak, supply offers ranked; weather = EPW or PVGIS TMY summary; pv_simulation = hourly PV over the weather "
        "file's year (isotropic sky, NOCT cell temperature, losses, inverter clipping); self_consumption = that PV "
        "against a meter file, with a battery: self-consumption and self-sufficiency; matpower = load flow (and a "
        "fault) of a .m case; qet = QElectroTech project summary. Reads only. Each operation's arguments: "
        "find_tools 'elec_file <operation>'."
    )
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": list(FILE_OPERATIONS), "description": "What to compute"},
        "path": {"type": "string", "description": "The file to read (self_consumption: the meter file)"},
        "weather_path": {"type": "string", "description": "self_consumption: the EPW / PVGIS TMY file"},
        "args": {"type": "object", "description": "Options of the operation"}},
        "required": ["operation", "path"]}
    operations = tool_specs.FILE_SPECS
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Electrical file analysis ({operation}): {path}", operation=str(arguments.get("operation") or ""),
                   path=str(arguments.get("path") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in FILE_OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(FILE_OPERATIONS)}")
        paths: dict[str, Path] = {}
        for key in self.path_arguments:
            if arguments.get(key):
                path = resolve_target(str(arguments[key]), self.path_base(context))
                if not path.is_file():
                    return ToolResult.failure(f"file not found: {path}")
                paths[key] = path
        if "path" not in paths:
            return ToolResult.failure("give path")
        args = dict(arguments.get("args") if isinstance(arguments.get("args"), dict) else {})
        await context.status(msg("Electrical: reading {name}", name=paths["path"].name))
        try:
            data, inputs = await asyncio.to_thread(_file_job, operation, paths, args, _settings(context).timezone)
        except _errors() as exc:
            return ToolResult.failure(f"not computed: {exc}")
        except OSError as exc:
            return ToolResult.failure(f"file not read: {exc}")
        return _result(f"electrical file {operation} ({paths['path'].name})", data, inputs)


# --------------------------------------------------------------------------- #
# elec_plot
# --------------------------------------------------------------------------- #

PLOT_OPERATIONS = ("phasors", "profile", "monthly", "merit_order", "wind_curve", "pv_months", "xy")


def _charts(operation: str, args: dict, paths: dict[str, Path], folder: Path, stem: str,
            tz: str) -> tuple[list[Path], Any, list[str]]:
    from engine.domains.science.chemistry.plots import chart
    from engine.domains.engineering.electrical import files, home, plants, units
    from engine.domains.engineering.electrical.units import phasor

    out: list[Path] = []

    def draw(series, name, title, xlabel, ylabel, vlines=()):
        out.append(chart(series, folder, f"{stem}_{name}" if name else stem, title, xlabel, ylabel, vlines=vlines))

    with units.recording() as inputs:
        if operation == "phasors":
            items = args.get("phasors") or []
            if not items:
                raise ValueError("give phasors [{label, value ('230 V' | {magnitude, angle} | '3+4j'), kind}]")
            series = []
            for item in items:
                value = phasor(item.get("value"), item.get("kind", "voltage"), str(item.get("label") or ""))
                series.append({"x": [0, value.real], "y": [0, value.imag], "label": str(item.get("label") or "")})
            data = {"phasors": len(series)}
            draw(series, "", str(args.get("title") or "Phasor diagram (axes not to scale)"), "Re", "Im")
        elif operation == "profile":
            if "path" not in paths:
                raise ValueError("give path (meter / Home Assistant CSV)")
            read = files.read_series(paths["path"], args.get("values", "auto"), args.get("column"),
                                     args.get("timestamps", "start"), tz)
            data = home.consumption(read["series"])
            hours = list(range(24))
            draw([{"x": hours, "y": [data["average_profile_kW"][f"{h:02d}"] for h in hours], "label": "kW"}],
                 "daily", "Average daily profile", "hour of the day", "kW (average)")
            daily: dict[str, float] = {}
            for moment, value in read["series"]:
                key = moment.date().isoformat()
                daily[key] = daily.get(key, 0.0) + value
            draw([{"x": list(range(1, len(daily) + 1)), "y": list(daily.values()), "label": "kWh per day"}],
                 "days", f"Daily energy {min(daily)} .. {max(daily)}", "day", "kWh")
            data = {k: data[k] for k in ("total_kWh", "by_band_kWh", "base_load_kW")}
        elif operation in ("monthly", "pv_months"):
            if operation == "pv_months":
                if "path" in paths:
                    system = {k: v for k, v in args.items() if k in ("peak_power", "tilt", "azimuth", "losses",
                                                                      "inverter_power")}
                    values = home.pv_simulation(files.read_weather(paths["path"]), **system)["monthly_kWh"]
                else:
                    values = home.pv_estimate(**{k: v for k, v in args.items() if k in (
                        "peak_power", "specific_yield", "monthly_irradiation", "performance_ratio")})["monthly_kWh"]
            else:
                values = args.get("values") or {}
            if not values:
                raise ValueError("give values {label: number} (e.g. months)")
            labels = list(values)
            numbers = [float(values[k]) for k in labels]
            xs = list(range(1, len(labels) + 1))
            draw([{"x": xs, "y": numbers, "label": str(args.get("label") or "kWh")},
                  {"x": xs, "y": numbers, "label": "", "style": "points"}], "",
                 str(args.get("title") or ("PV production by month" if operation == "pv_months" else "")),
                 " ".join(f"{i}={k}" for i, k in zip(xs, labels))[:120], str(args.get("ylabel") or "kWh"))
            data = dict(zip(labels, numbers))
        elif operation == "merit_order":
            result = _call(plants.merit_order, args)
            x, y, total = [], [], 0.0
            for unit in result["merit_order"]:
                x += [total, total + unit["capacity_MW"]]
                y += [unit["marginal_cost"], unit["marginal_cost"]]
                total += unit["capacity_MW"]
            demand = args.get("demand")
            first = demand[0] if isinstance(demand, (list, tuple)) else demand
            draw([{"x": x, "y": y, "label": "supply (merit order)"}], "", "Merit order", "MW", "marginal cost",
                 vlines=[(float(first), "demand")] if isinstance(first, (int, float)) else ())
            data = result
        elif operation == "wind_curve":
            speeds = np.linspace(0, 30, 301)
            powers = []
            for v in speeds:
                result = _call(plants.wind, {**{k: a for k, a in args.items() if k not in ("mean_speed", "weibull_c")},
                                             "wind_speed": float(v)})
                powers.append(result["at_speed"]["power_W"] / 1e3)
            draw([{"x": speeds, "y": powers, "label": "kW"}], "", "Wind turbine power", "wind speed (m/s)", "kW")
            data = {"rated_kW": max(powers)}
        elif operation == "xy":
            series = args.get("series") or []
            if not series:
                raise ValueError("give series [{x, y, label, style}]")
            data = {"series": len(series)}
            draw(series, "", str(args.get("title") or ""), str(args.get("xlabel") or ""), str(args.get("ylabel") or ""))
        else:
            raise ValueError(f"unknown chart {operation!r}")
    return out, data, list(inputs)


class ElecPlotTool(DomainTool):
    name = "elec_plot"
    group = "science"
    read_only = False                   # writes new PNG files in the chat's outputs folder
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    description = (
        "Electrical / energy charts as new PNG files in the chat's outputs folder (an existing name gets a numbered "
        "suffix, nothing is overwritten), computed by CarlEgid's code: phasors, profile (average daily profile and "
        "daily energy of a meter / Home Assistant CSV), monthly bars, pv_months (from a weather file or "
        "pv_estimate's arguments), merit_order, wind_curve (turbine power 0-30 m/s), xy series. Numbers alone: "
        "elec_compute / elec_file. Each chart's arguments: find_tools 'elec_plot <operation>'."
    )
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": list(PLOT_OPERATIONS), "description": "The chart"},
        "path": {"type": "string", "description": "profile / pv_months: the file to read"},
        "args": {"type": "object", "description": "Arguments of the chart"},
        "filename": {"type": "string", "description": "File name without extension (electrical_<operation> when "
                                                      "absent)"}}, "required": ["operation"]}
    operations = tool_specs.plot_catalogue()
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Electrical chart ({operation}) in the chat's outputs folder",
                   operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in PLOT_OPERATIONS:
            return ToolResult.failure(f"unknown chart {operation!r}: one of {', '.join(PLOT_OPERATIONS)}")
        paths = {}
        if arguments.get("path"):
            path = resolve_target(str(arguments["path"]), self.path_base(context))
            if not path.is_file():
                return ToolResult.failure(f"file not found: {path}")
            paths["path"] = path
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        stem = str(arguments.get("filename") or f"electrical_{operation}")
        await context.status(msg("Electrical: drawing {operation}", operation=operation.replace("_", " ")))
        try:
            files, data, inputs = await asyncio.to_thread(_charts, operation, dict(args), paths,
                                                          context.workspace / "outputs", stem,
                                                          _settings(context).timezone)
        except _errors() as exc:
            return ToolResult.failure(f"not drawn: {exc}")
        return _result(f"electrical chart {operation}", data, inputs, files)


# --------------------------------------------------------------------------- #
# elec_pvgis (online, declared)
# --------------------------------------------------------------------------- #

class ElecPvgisTool(DomainTool):
    name = "elec_pvgis"
    group = "science"
    read_only = False                   # mode tmy saves a NEW CSV in the outputs folder; pv only reads online data
    description = (
        "PVGIS (EU JRC public service) over the network, through CarlEgid's online-access check: mode pv = monthly "
        "and yearly production of a grid-connected PV system computed by PVGIS; mode tmy = the typical "
        "meteorological year saved as a new CSV in the chat's outputs folder (then elec_file pv_simulation / "
        "self_consumption, offline). The place is latitude / longitude, else the home place of Settings."
    )
    input_schema = {"type": "object", "properties": {
        "mode": {"type": "string", "enum": ["pv", "tmy"], "description": "What to ask PVGIS"},
        "latitude": {"type": "number", "description": "Latitude, decimal degrees (the home place when absent)"},
        "longitude": {"type": "number", "description": "Longitude, decimal degrees"},
        "place_name": {"type": "string", "description": "Name of the place, for the report"},
        "peak_power_kw": {"type": "number", "exclusiveMinimum": 0, "description": "pv: peak power, kWp"},
        "loss_pct": {"type": "number", "description": "pv: system losses, %", "default": 14},
        "tilt": {"type": "number", "description": "pv: tilt, degrees", "default": 30},
        "azimuth": {"type": "number", "description": "pv: azimuth, degrees (0 south, -90 east, 90 west)",
                    "default": 0},
        "optimal": {"type": "boolean", "description": "pv: let PVGIS choose the optimal tilt and azimuth",
                    "default": False},
        "mounting": {"type": "string", "enum": ["free", "building"], "description": "pv: free-standing or "
                                                                                   "building-integrated",
                     "default": "free"}}, "required": ["mode"]}
    operation_key = "mode"
    operations = tool_specs.PVGIS_SPECS
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=True)

    def permission_summary(self, arguments: dict) -> str:
        return msg("PVGIS (online): {mode}", mode=str(arguments.get("mode") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import online
        from engine.domains.science.astronomy import AstronomyError, fetch_text, resolve_place
        from engine.domains.engineering.electrical import ElectricalError, files, pvgis
        from engine.formats.scientific_files.plot import unique_output

        mode = str(arguments.get("mode") or "pv")
        if mode not in ("pv", "tmy"):
            return ToolResult.failure("mode: pv or tmy")
        place = resolve_place(arguments, context.services)
        if place.data is None:
            return ToolResult.failure("; ".join(place.notes) or "no place: give latitude and longitude")
        lat, lon = place.data["latitude"], place.data["longitude"]
        options = _settings(context)
        try:
            if mode == "pv":
                url = pvgis.pvcalc_url(options.pvgis_url, lat, lon, float(arguments.get("peak_power_kw") or 0),
                                       float(arguments.get("loss_pct", 14) or 14), arguments.get("tilt"),
                                       arguments.get("azimuth"), bool(arguments.get("optimal")),
                                       str(arguments.get("mounting") or "free"))
            else:
                url = pvgis.tmy_url(options.pvgis_url, lat, lon)
        except (ElectricalError, TypeError, ValueError) as exc:
            return ToolResult.failure(f"not requested: {exc}")
        from engine.domains.engineering.electrical.agent import PVGIS

        refusal = await online.ensure_online(context, PVGIS, f"PVGIS {mode} for lat {lat:.3f}, lon {lon:.3f}")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            text = await fetch_text(url, max_bytes=int(options.max_online_kb) * 1024,
                                    user_agent="CarlEgid/1.0 (local assistant; energy data)")
        except (AstronomyError, OSError) as exc:
            return ToolResult.failure(f"PVGIS not reached: {exc}")
        except Exception as exc:
            return ToolResult.failure(f"PVGIS not reached: {exc}")
        notes = [f"place: {place.data.get('name') or 'point'} (lat {lat:.4f}, lon {lon:.4f}) from {place.source}",
                 "source: PVGIS © European Union (JRC), https://re.jrc.ec.europa.eu/pvg_tools/"] + list(place.notes)
        if mode == "pv":
            try:
                data = pvgis.parse_pvcalc(json.loads(text))
            except (ElectricalError, ValueError) as exc:
                return ToolResult.failure(f"PVGIS answer not understood: {exc}")
            return _result("PVGIS PV production", data, [], notes=notes)
        target = unique_output(context.workspace / "outputs", f"pvgis_tmy_{lat:.3f}_{lon:.3f}", ".csv")
        target.write_text(text, encoding="utf-8")
        try:
            summary = await asyncio.to_thread(lambda: files.read_weather(target)["summary"])
        except ElectricalError as exc:
            return ToolResult(f"PVGIS TMY saved to {target}, but it could not be read: {exc}", files=[target])
        return _result("PVGIS typical meteorological year", summary, [], files=[target], notes=notes)


AGENT_TOOLS = (ElecComputeTool, ElecFileTool, ElecPlotTool, ElecPvgisTool)
