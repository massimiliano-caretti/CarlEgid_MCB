"""
Tools of the "vehicles" domain agent (engine/domains/engineering/vehicles/agent.py; the logic is in engine/domains/engineering/vehicles).
Every number they return is computed by code, never by the model.

  vehicle_dtc     (read-only; also in the main loop, keyword-only) trouble codes explained: structure, the generic
                  SAE J2012 description (offline), manufacturer codes only from a table the user declared
  vehicle_obd     an ELM327 / STN adapter (USB, Bluetooth, Wi-Fi, BLE): ports, scan (adapter, protocol, battery
                  voltage, VIN, MIL, stored / pending / permanent codes explained, readiness monitors), live data
                  (CSV log + analysis + charts), freeze frame, readiness, clear. Only READ requests reach the car
                  (engine/domains/engineering/vehicles/elm327.py whitelist); "clear" is the one write: it ALWAYS shows the dialog (even
                  with full access), needs user_asked, a chat with the user present and vehicles.clear_codes, and it
                  saves the codes and the freeze frame to a report BEFORE erasing them
  vehicle_log     an OBD log (Torque / Car Scanner / OBD Fusion CSV, the agent's own logs) analysed with charts, or a
                  GPX trip (distance, times, climbs)
  vehicle_garage  the user's vehicles on this computer: maintenance plan and what is due, services, fuel / energy log
                  and consumption trend (chart), the Italian deadlines as dates (+ an .ics calendar with reminders)
  vehicle_calc    (read-only) tyres (size, load / speed, equivalents, speedometer error), consumption, trip cost,
                  a repair quote against the user's standard labour times

Vehicle dynamics and engine maths reuse the Mechanics tool mech_compute (vehicle, braking, engine operations).
Outputs go to the chat's outputs folder under new names; nothing deletes or overwrites a user file.
"""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
from typing import Any, Callable

from engine.coding.workspace.paths import resolve_code_path
from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.engineering.vehicles import tool_specs
from engine.domains.framework.domain_tool import DomainTool, finish, to_json  # noqa: F401
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.engineering.vehicles.main_tools import (  # noqa: F401  (re-exported: every old name stays here)
    RESULT_NOTE, SAFETY_NOTE, VehicleDtcTool, _agent, _manufacturer_tables, _output, _VehicleTool, vehicles_settings)
from engine.core.service_views import SettingsView

# Tests replace it with a scripted adapter (never a real port in tests)
OPEN_TRANSPORT: Callable[..., Any] | None = None


# --------------------------------------------------------------------------- #
# vehicle_obd
# --------------------------------------------------------------------------- #

OBD_ACTIONS = ("ports", "scan", "live", "freeze_frame", "readiness", "clear")


def _clear_refusal(arguments: dict, context: ToolContext) -> str:
    """Why the codes may not be cleared now ("" = they may: the dialog already said yes)."""
    services: SettingsView = context.services
    if not vehicles_settings(services.settings).clear_codes:
        return "clearing trouble codes is turned off (vehicles.clear_codes: false)"
    if not arguments.get("user_asked"):
        return "trouble codes are cleared only when the user explicitly asks for it"
    if not getattr(context, "interactive", False):
        return ("trouble codes are cleared only in a chat turn with the user present (never from automations, "
                "schedules or remote channels)")
    return ""


class VehicleObdTool(_VehicleTool):
    name = "vehicle_obd"
    group = "computer"
    description = ("Talks to the car's OBD-II port through an ELM327 / STN adapter (serial, Bluetooth, Wi-Fi or BLE; "
                   "pyserial / bleak when needed): ports (list), scan (codes explained, MIL, readiness, VIN, battery "
                   "voltage), live (parameters for some seconds: CSV log, analysis, charts in the outputs folder), "
                   "freeze_frame, readiness, clear (ERASES codes, freeze frame and readiness on the car; a report is "
                   "saved first; only when the user asked, user_asked=true, confirmed in a dialog every time). "
                   "Explaining codes without a car: vehicle_dtc.")
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(OBD_ACTIONS), "description": "What to do"},
        "port": {"type": "string", "description": "Adapter: /dev/ttyUSB0, /dev/rfcomm0, COM5, 192.168.0.10:35000 "
                                                  "(Wi-Fi) or ble:<address>"},
        "baud": {"type": "integer", "description": "Serial speed (vehicles.baud of the settings when absent)"},
        "pids": {"type": "array", "items": {"type": "string"}, "description": "live: parameter names (rpm, "
                 "coolant_temp, stft_b1, ltft_b1, o2_b1s1_voltage, maf, module_voltage...; a standard set when "
                 "absent)"},
        "seconds": {"type": "number", "description": "live: recording time, s (capped by vehicles.live_max_seconds)",
                    "default": 30},
        "make": {"type": "string", "description": "Car make, for the manufacturer code tables"},
        "user_asked": {"type": "boolean", "description": "clear: true only if the user explicitly asked to clear "
                                                         "the codes", "default": False}},
        "required": ["action"]}
    operation_key = "action"
    operations = tool_specs.OBD_SPECS
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return arguments.get("action") == "clear"

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        return arguments.get("action") == "clear"         # a write to the car: every time, even with full access

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("action") == "clear":
            return msg("CLEAR the trouble codes of the car through {port}: the stored codes, the freeze frame and the "
                       "readiness monitors are erased (a report is saved first)",
                       port=str(arguments.get("port") or ""))
        return msg("Car diagnosis (OBD): {action} through {port}", action=str(arguments.get("action") or ""),
                   port=str(arguments.get("port") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.vehicles import VehicleError, elm327

        action = str(arguments.get("action") or "")
        if action not in OBD_ACTIONS:
            return ToolResult.failure(f"action one of {', '.join(OBD_ACTIONS)}")
        if action == "ports":
            from engine.domains.engineering.electronics.serial_port import list_ports
            ports = await asyncio.to_thread(list_ports)
            return finish(context, to_json({"serial_ports": ports, "forms": elm327.port_examples()}))
        if action == "clear":
            refusal = _clear_refusal(arguments, context)
            if refusal:
                return ToolResult.failure(refusal)
        try:
            where = elm327.describe_port(str(arguments.get("port") or ""))
        except VehicleError as exc:
            return ToolResult.failure(str(exc))
        needs = {"serial": ["pyserial"], "ble": ["bleak"]}.get(where["kind"], [])
        services: SettingsView = context.services
        if needs and OPEN_TRANSPORT is None:
            from engine.domains.framework import dependencies
            problem = dependencies.require(_agent(), needs, services.settings)
            if problem:
                return ToolResult.failure(problem)
        settings = vehicles_settings(services.settings)
        await context.status(msg("Car diagnosis: {action}", action=action.replace("_", " ")))
        try:
            data, files = await asyncio.to_thread(self._session, action, arguments, context, settings)
        except self._errors() as exc:
            return ToolResult.failure(f"vehicle_obd {action}: {exc}")
        text = f"OBD {action} (read and decoded by CarlEgid):\n{to_json(data)}"
        if data.get("safety"):
            text += "\nSAFETY: " + SAFETY_NOTE
        if files:
            text += "\nCreated:\n" + "\n".join(f"- {f}" for f in files)
        return finish(context, f"{text}\n{RESULT_NOTE}", files)

    def _session(self, action: str, arguments: dict, context: ToolContext, settings) -> tuple[dict, list[Path]]:
        from engine.domains.engineering.vehicles import dtc, elm327, logs, pids

        opener = OPEN_TRANSPORT or elm327.open_transport
        transport = opener(str(arguments.get("port")), int(arguments.get("baud") or settings.baud),
                           float(settings.timeout_s) * 2)
        session = elm327.Elm327(transport, float(settings.timeout_s))
        files: list[Path] = []
        try:
            data: dict[str, Any] = {"connection": session.connect()}
            tables = dtc.load_manufacturer_tables(settings.manufacturer_code_files)
            make = str(arguments.get("make") or "")
            if action == "scan":
                data["vin"] = session.vin() or "not given by this car"
                data["readiness"] = session.readiness()
                for label, mode in (("stored", 0x03), ("pending", 0x07), ("permanent", 0x0A)):
                    data[f"{label}_codes"] = dtc.describe_many(session.codes(mode), tables, make)
            elif action == "readiness":
                data["readiness"] = session.readiness()
            elif action == "freeze_frame":
                frame = session.freeze_frame()
                if frame.get("code"):
                    frame["code"] = dtc.describe(frame["code"], tables, make)
                data["freeze_frame"] = frame
            elif action == "live":
                available = session.supported_pids()
                names = [pids.lookup(n).name for n in arguments.get("pids") or pids.DEFAULT_LIVE]
                seconds = max(1.0, min(float(arguments.get("seconds") or 30), float(settings.live_max_seconds)))
                rows = session.sample(names, seconds, float(settings.live_interval_s), available or None)
                data["not_supported_by_this_car"] = [n for n in names if available and
                                                     pids.lookup(n).pid not in available]
                if rows:
                    log = logs.write_live_log(rows, _output(context, "obd_live", ".csv"))
                    files.append(log)
                    data["analysis"] = logs.analyse({"rows": rows})
                    files += logs.charts(rows, context.workspace / "outputs", log.stem)
                data["samples"] = len(rows)
            elif action == "clear":
                # the evidence first: codes and freeze frame saved before they are erased
                before = {"stored_codes": dtc.describe_many(session.codes(0x03), tables, make),
                          "pending_codes": dtc.describe_many(session.codes(0x07), tables, make),
                          "freeze_frame": session.freeze_frame(), "readiness": session.readiness(),
                          "date": date.today().isoformat()}
                report = _output(context, "obd_codes_before_clear", ".json")
                report.write_text(to_json(before), encoding="utf-8")
                files.append(report)
                data["saved_before_clear"] = before
                data["clear"] = session.clear_codes(confirmed=True)
                data["after"] = ("the readiness monitors are now incomplete: drive cycles (several days of mixed "
                                 "driving) are needed before an inspection; a fault still present comes back")
            codes = [row for key in ("stored_codes", "pending_codes", "permanent_codes") for row in data.get(key, [])]
            codes += data.get("saved_before_clear", {}).get("stored_codes", [])
            data["safety"] = any(row.get("safety") for row in codes)
        finally:
            session.close()
        return data, files


# --------------------------------------------------------------------------- #
# vehicle_log
# --------------------------------------------------------------------------- #

class VehicleLogTool(_VehicleTool):
    name = "vehicle_log"
    group = "files"
    read_only = False                    # writes new PNG charts in the chat's outputs folder
    reads_external_files = True
    path_scope = PATH_SCOPE_READ
    description = ("Reads an OBD log (Torque, Car Scanner, OBD Fusion CSV, the agent's own logs) and analyses it with "
                   "CarlEgid's code: statistics, time outside the typical range, fuel trims, warm-up, charging, O2 "
                   "switching, idle; charts as new PNG files in the outputs folder (chart=true). A .gpx trip: "
                   "distance, times, climbs. The log is only read.")
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The CSV log or .gpx file"},
        "chart": {"type": "boolean", "description": "Also draw charts", "default": False}}, "required": ["path"]}
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Read the vehicle log {path}", path=str(arguments.get("path") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.vehicles import logs

        path = resolve_code_path(str(arguments.get("path") or ""), context)
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        await context.status(msg("Reading the vehicle log {name}", name=path.name))
        try:
            if path.suffix.lower() == ".gpx":
                return finish(context, f"GPX trip {path.name} (computed):\n{to_json(logs.trip(path))}")
            log = await asyncio.to_thread(logs.read_log, path)
            report = {k: log[k] for k in ("format", "columns", "unknown", "time_column")}
            report.update(logs.analyse(log))
            files = []
            if arguments.get("chart"):
                files = await asyncio.to_thread(logs.charts, log["rows"], context.workspace / "outputs",
                                                f"{path.stem}_chart")
        except self._errors() as exc:
            return ToolResult.failure(f"vehicle_log: {exc}")
        text = f"OBD log {path.name} (computed by CarlEgid):\n{to_json(report)}"
        if files:
            text += "\nCreated:\n" + "\n".join(f"- {f}" for f in files)
        return finish(context, f"{text}\n{RESULT_NOTE}", files)


# --------------------------------------------------------------------------- #
# vehicle_garage
# --------------------------------------------------------------------------- #

GARAGE_ACTIONS = ("list", "add_vehicle", "set", "odometer", "add_service", "add_fuel", "due", "consumption",
                  "deadlines")


class VehicleGarageTool(_VehicleTool):
    name = "vehicle_garage"
    read_only = False                    # writes the garage file in CarlEgid's data folder, charts / .ics in outputs
    description = ("The user's vehicles kept in CarlEgid's data folder on this computer: list, add_vehicle, set "
                   "(plan, deadlines, tyre...), odometer, add_service, add_fuel, due (maintenance by km and date), "
                   "consumption (full-to-full, chart optional), deadlines (ics=true: a calendar file with reminders "
                   "in the outputs folder). The record actions add to or change the stored records. Each action's "
                   "required arguments: find_tools 'vehicle_garage <action>'.")
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(GARAGE_ACTIONS), "description": "What to do"},
        "vehicle": {"type": "string", "description": "Vehicle name (a unique part of it is enough)"},
        "info": tool_specs.INFO,
        "date": {"type": "string", "format": "date", "description": "Date of the record (today when absent)"},
        "km": {"type": "number", "description": "Odometer, km"},
        "items": {"type": "array", "items": {"type": "string"}, "description": "add_service: what was done (the "
                                                                              "plan's item names)"},
        "cost": {"type": "number", "description": "Cost"},
        "amount": {"type": "number", "description": "add_fuel: fuel or energy added"},
        "unit": {"type": "string", "description": "add_fuel: unit of amount (L, kWh, kg; stored as given)",
                 "default": "L"},
        "full": {"type": "boolean", "description": "add_fuel: tank filled up", "default": True},
        "note": {"type": "string", "description": "add_service: note"},
        "chart": {"type": "boolean", "description": "consumption: also draw a chart", "default": False},
        "ics": {"type": "boolean", "description": "deadlines: also write a calendar file", "default": False}},
        "required": ["action"]}
    operation_key = "action"
    operations = tool_specs.GARAGE_SPECS
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Vehicle records on this computer: {action} {vehicle}", action=str(arguments.get("action") or ""),
                   vehicle=str(arguments.get("vehicle") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.vehicles.garage import GarageStore

        services: SettingsView = context.services
        store = GarageStore(services.settings.paths.data_dir, context.user_id)
        action = str(arguments.get("action") or "")
        try:
            return await asyncio.to_thread(self._act, store, action, arguments, context)
        except self._errors() as exc:
            return ToolResult.failure(f"vehicle_garage {action}: {exc}")

    def _act(self, store, action: str, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.vehicles import VehicleError, garage

        name = str(arguments.get("vehicle") or "")
        today = date.today().isoformat()
        if action == "list":
            vehicles = store.load()["vehicles"]
            listing = [{k: v.get(k) for k in ("name", "kind", "fuel", "make", "model", "year", "tyre")} |
                       {"km": garage.odometer(v)[0]} for v in vehicles.values()]
            return finish(context, "Vehicles on this computer:\n" + to_json(listing or "none yet"))
        if action == "add_vehicle":
            info = dict(arguments.get("info") or {})
            info.setdefault("name", name)
            vehicle = store.add_vehicle(info)
            text = f"Vehicle added: {vehicle['name']}."
            if vehicle.get("plan_is_generic"):
                text += (" It got a GENERIC maintenance plan (intervals in km / months): tell the user to replace "
                         "them with the owner's manual (action set, fields.plan).\n" + to_json(vehicle["plan"]))
            return finish(context, text)
        if action == "set":
            fields = dict(arguments.get("info") or {})
            allowed = {"plan", "deadlines", "tyre", "make", "model", "year", "first_registration", "plate", "engine",
                       "fuel", "kind"}
            unknown = sorted(set(fields) - allowed)
            if unknown:
                raise VehicleError(f"fields not known: {', '.join(unknown)}")

            def change(vehicle):
                for key, value in fields.items():
                    if key == "deadlines":
                        for field, day in dict(value).items():
                            vehicle.setdefault("deadlines", {})[field] = garage._day(day, field).isoformat()
                    elif key == "plan":
                        vehicle["plan"] = [{"item": str(p["item"]), "km": p.get("km"), "months": p.get("months")}
                                           for p in value]
                        vehicle["plan_is_generic"] = False
                    elif key == "first_registration":
                        vehicle[key] = garage._day(value, key).isoformat()
                    else:
                        vehicle[key] = value
            vehicle = store.update(name, change)
            return finish(context, f"{vehicle['name']} updated: {', '.join(fields)}.")
        if action == "odometer":
            km = float(arguments["km"])
            store.update(name, lambda v: v["odometer"].append({"date": arguments.get("date") or today, "km": km}))
            return finish(context, f"Odometer of {name}: {km:g} km recorded.")
        if action == "add_service":
            items = [str(i) for i in arguments.get("items") or []]
            if not items:
                raise VehicleError("items: what was done (use the names of the plan items)")
            entry = {"date": garage._day(arguments.get("date") or today).isoformat(), "km": arguments.get("km"),
                     "items": items, "cost": arguments.get("cost"), "note": arguments.get("note") or ""}
            store.update(name, lambda v: v["services"].append(entry))
            return finish(context, f"Service of {entry['date']} recorded for {name}: {', '.join(items)}.")
        if action == "add_fuel":
            if arguments.get("km") is None or not arguments.get("amount"):
                raise VehicleError("add_fuel needs km (odometer) and amount")
            entry = {"date": garage._day(arguments.get("date") or today).isoformat(), "km": float(arguments["km"]),
                     "amount": float(arguments["amount"]), "unit": arguments.get("unit") or "L",
                     "cost": arguments.get("cost"), "full": arguments.get("full", True) is not False}
            store.update(name, lambda v: v["fuel_log"].append(entry))
            return finish(context, f"Refuel / charge of {entry['date']} recorded for {name}.")
        vehicle = store.vehicle(store.load(), name)
        if action == "due":
            rows = garage.due(vehicle)
            text = f"Maintenance of {vehicle['name']} (computed; current km {garage.odometer(vehicle)[0]}):\n{to_json(rows)}"
            if vehicle.get("plan_is_generic"):
                text += "\nThe intervals are GENERIC: the owner's manual wins."
            return finish(context, text)
        if action == "consumption":
            result = garage.consumption(vehicle)
            files = []
            if arguments.get("chart") and len(result.get("fills", [])) >= 2:
                from engine.domains.science.chemistry.plots import chart
                key = f"{result['unit']}_per_100_km"
                files.append(chart([{"x": [f["km"] for f in result["fills"]], "y": [f[key] for f in result["fills"]],
                                     "label": key.replace("_", " ")}], context.workspace / "outputs",
                                   f"consumption_{vehicle['id']}", f"Consumption of {vehicle['name']}",
                                   "odometer (km)", key.replace("_", " ")))
            text = f"Consumption of {vehicle['name']} (full-to-full, computed):\n{to_json(result)}"
            if files:
                text += "\nCreated:\n" + "\n".join(f"- {f}" for f in files)
            return finish(context, text, files)
        if action == "deadlines":
            rows = garage.deadlines(vehicle)
            files = []
            if arguments.get("ics"):
                from engine.formats.pim.ics import write_calendar
                services: SettingsView = context.services
                events = garage.calendar_events(vehicle, rows + [r for r in garage.due(vehicle) if r.get("next_date")],
                                                int(vehicles_settings(services.settings).reminder_days))
                if not events:
                    raise VehicleError("no dated deadline yet: enter the deadlines or the plan first")
                target = _output(context, f"deadlines_{vehicle['id']}", ".ics")
                target.write_bytes(write_calendar(events, name=f"{vehicle['name']} deadlines"))
                files.append(target)
            text = f"Deadlines of {vehicle['name']} (computed):\n{to_json(rows or 'none entered yet')}"
            if files:
                text += "\nCreated (import it into the calendar):\n" + "\n".join(f"- {f}" for f in files)
            return finish(context, text, files)
        raise VehicleError(f"action one of {', '.join(GARAGE_ACTIONS)}")


# --------------------------------------------------------------------------- #
# vehicle_calc
# --------------------------------------------------------------------------- #

CALC_OPERATIONS = ("tyre", "tyre_compare", "tyre_equivalents", "consumption", "trip_cost", "quote_compare")


class VehicleCalcTool(_VehicleTool):
    name = "vehicle_calc"
    read_only = True
    description = ("Vehicle calculations by CarlEgid's code (offline): tyre (dimensions of a size), tyre_compare "
                   "(diameter difference, speedometer reading), tyre_equivalents (sizes within a diameter "
                   "tolerance), consumption (per 100 km, km per unit, mpg, cost), trip_cost, quote_compare (a "
                   "repair quote against standard times). Speed per gear, road load, braking, engine: mech_compute. "
                   "Each operation's arguments: find_tools 'vehicle_calc <operation>'.")
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": list(CALC_OPERATIONS), "description": "The calculation"},
        "args": {"type": "object", "description": "The operation's arguments"}}, "required": ["operation"]}
    operations = tool_specs.calc_catalogue()
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.vehicles import calc

        operation = str(arguments.get("operation") or "")
        args = dict(arguments.get("args") or {})
        functions = {"tyre": lambda a: calc.parse_tyre(a.get("size") or a.get("reference")),
                     "tyre_compare": lambda a: calc.tyre_compare(a["reference"], a["other"]),
                     "tyre_equivalents": lambda a: calc.tyre_equivalents(a["reference"],
                                                                         float(a.get("tolerance_percent") or 3)),
                     "consumption": lambda a: calc.consumption(a["distance_km"], a["fuel"], a.get("unit", "L"),
                                                               a.get("price")),
                     "trip_cost": lambda a: calc.trip_cost(**a), "quote_compare": lambda a: calc.quote_compare(**a)}
        if operation not in functions:
            return ToolResult.failure(f"operation one of {', '.join(CALC_OPERATIONS)}")
        try:
            result = functions[operation](args)
        except self._errors() as exc:
            return ToolResult.failure(f"vehicle_calc {operation}: {exc}")
        return finish(context, f"vehicle {operation} (computed by CarlEgid):\n{to_json(result)}\n{RESULT_NOTE}")


AGENT_TOOLS = (VehicleDtcTool, VehicleObdTool, VehicleLogTool, VehicleGarageTool, VehicleCalcTool)
