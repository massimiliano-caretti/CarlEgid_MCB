"""
Argument schemas and operation catalogues of the vehicles tools (engine/domains/engineering/vehicles/tools.py), read
by the strict argument check and by find_tools (engine/tools/framework/operations.py): vehicle_obd and
vehicle_garage are flat (their arguments are first-level properties, each spec names the required ones),
vehicle_calc takes `args` (trip_cost / quote_compare call their function with **args: the signature).
"""

from __future__ import annotations

from engine.domains.framework.operation_specs import LazyCatalogue, from_signature, obj
from engine.tools.framework.operations import OperationSpec


def text(description: str, **extra) -> dict:
    return {"type": "string", "description": description, **extra}


PLAN = {"type": "array", "description": "Maintenance plan", "items": {"type": "object", "properties": {
    "item": text("What is done (e.g. oil and filter)"),
    "km": {"type": "number", "description": "Interval, km"},
    "months": {"type": "number", "description": "Interval, months"}}, "required": ["item"]}}
DEADLINES = {"type": "object", "description": "Legal deadlines (dates)", "additionalProperties": {"type": "string"},
             "properties": {"last_revisione": text("Last periodic inspection", format="date"),
                            "bollo_expiry": text("Road tax expiry", format="date"),
                            "insurance_expiry": text("Insurance expiry", format="date")}}
INFO = {"type": "object", "description": "add_vehicle: the new vehicle; set: the fields to change", "properties": {
    "name": text("Vehicle name (the vehicle argument when absent)"),
    "kind": text("Kind", enum=["car", "motorcycle"], default="car"),
    "fuel": text("Fuel", enum=["petrol", "diesel", "lpg", "cng", "hybrid", "electric"], default="petrol"),
    "make": text("Make"), "model": text("Model"), "year": {"type": ["integer", "string"], "description": "Year"},
    "plate": text("Plate"), "engine": text("Engine"), "tyre": text("Tyre size, e.g. 205/55 R16"),
    "first_registration": text("First registration", format="date"),
    "km": {"type": "number", "description": "add_vehicle: current odometer, km"},
    "plan": PLAN, "deadlines": DEADLINES}}

OBD_SPECS = {
    "ports": OperationSpec("Serial ports of this computer and the port forms", obj({})),
    "scan": OperationSpec("Codes explained, MIL, readiness, VIN", obj({}, ("port",))),
    "live": OperationSpec("Live parameters for some seconds: CSV log, analysis, charts", obj({}, ("port",))),
    "freeze_frame": OperationSpec("Freeze frame of the stored code", obj({}, ("port",))),
    "readiness": OperationSpec("Readiness monitors", obj({}, ("port",))),
    "clear": OperationSpec("ERASES the codes, freeze frame and readiness (a report is saved first); only when the "
                           "user asked: user_asked true, confirmed in a dialog", obj({}, ("port", "user_asked"))),
}

GARAGE_SPECS = {
    "list": OperationSpec("The vehicles on this computer", obj({})),
    "add_vehicle": OperationSpec("Adds a vehicle (info; with a generic maintenance plan)", obj({})),
    "set": OperationSpec("Changes the fields given in info (plan, deadlines, tyre, make...)", obj({}, ("vehicle",))),
    "odometer": OperationSpec("Records the odometer", obj({}, ("vehicle", "km"))),
    "add_service": OperationSpec("Records a service", obj({}, ("vehicle", "items"))),
    "add_fuel": OperationSpec("Records a refuel / charge", obj({}, ("vehicle", "km", "amount"))),
    "due": OperationSpec("Maintenance due by km and date", obj({}, ("vehicle",))),
    "consumption": OperationSpec("Full-to-full consumption (chart optional)", obj({}, ("vehicle",))),
    "deadlines": OperationSpec("Legal deadlines (ics: a calendar file with reminders)", obj({}, ("vehicle",))),
}


def calc_catalogue() -> LazyCatalogue:
    """vehicle_calc: the arguments of each operation."""
    def build() -> dict[str, OperationSpec]:
        from engine.domains.engineering.vehicles import calc

        return {
            "tyre": OperationSpec("Dimensions of a tyre size", obj({
                "size": text("Tyre size, e.g. 205/55 R16"), "reference": text("Alternative to size")})),
            "tyre_compare": OperationSpec("Two tyre sizes compared (diameter, speedometer error)", obj({
                "reference": text("Reference size"), "other": text("Other size")}, ("reference", "other"))),
            "tyre_equivalents": OperationSpec("Equivalent sizes within a diameter tolerance", obj({
                "reference": text("Reference size"),
                "tolerance_percent": {"type": "number", "description": "Diameter tolerance, %", "default": 3}},
                ("reference",))),
            "consumption": OperationSpec("Consumption per 100 km, km per unit, mpg, cost per km", obj({
                "distance_km": {"type": "number", "description": "Distance, km"},
                "fuel": {"type": "number", "description": "Fuel or energy used"},
                "unit": text("Unit of fuel: L, kWh or kg (anything else counts as L)", default="L"),
                "price": {"type": "number", "description": "Price per unit"}}, ("distance_km", "fuel"))),
            "trip_cost": OperationSpec("Cost of a trip", from_signature(calc.trip_cost).args),
            "quote_compare": OperationSpec("A repair quote against standard times",
                                           from_signature(calc.quote_compare).args),
        }
    return LazyCatalogue(build, with_catalogue=False)
