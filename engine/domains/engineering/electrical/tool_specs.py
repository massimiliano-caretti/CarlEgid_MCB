"""
Operation catalogues of elec_file, elec_plot and elec_pvgis (engine/domains/engineering/electrical/tools.py), read by
the strict argument check and by find_tools (engine/tools/framework/operations.py); elec_compute's catalogue is
ComputeCatalogue (its functions' signatures). The file and chart operations read the keys of `args` they know and
ignore the others, so their schemas stay open; the ones that call a function with **args take its signature.
"""

from __future__ import annotations

from engine.domains.framework.operation_specs import LazyCatalogue, from_signature, obj
from engine.tools.framework.operations import OperationSpec

QTY = ["number", "string"]


def qty(text: str, **extra) -> dict:
    return {"type": QTY, "description": text, **extra}


def text(description: str, **extra) -> dict:
    return {"type": "string", "description": description, **extra}


METER = {
    "values": text("What the meter column holds", default="auto", enum=[
        "auto", "interval_kWh", "interval_Wh", "cumulative_kWh", "power_W", "power_kW"]),
    "column": text("Column of the values (found automatically when absent)"),
    "timestamps": text("'end': a timestamp marks the end of its interval; anything else the start",
                       default="start"),
}
OFFERS = {
    "offers": {"type": "array", "description": "Supply offers to rank", "items": {"type": "object", "properties": {
        "name": text("Offer name"), "price": {"type": "number", "description": "Single rate, per kWh"},
        "F1": {"type": "number", "description": "F1 price per kWh"}, "F2": {"type": "number",
                                                                           "description": "F2 price per kWh"},
        "F3": {"type": "number", "description": "F3 price per kWh"},
        "F23": {"type": "number", "description": "F2 and F3 price per kWh"},
        "fixed_per_month": {"type": "number", "description": "Fixed cost per month"},
        "per_kW_month": {"type": "number", "description": "Cost per contracted kW per month"}}}},
    "scale_to_days": {"type": "number", "description": "Scale the measured consumption to this many days"},
    "months": {"type": "integer", "description": "Months the offers are compared over", "default": 12},
    "contract_kW": {"type": "number", "description": "Contracted power, kW"},
}
PV = {
    "peak_power": qty("PV peak power (kWp when bare)"),
    "tilt": {"type": "number", "description": "Panel tilt, degrees", "default": 30.0},
    "azimuth": {"type": "number", "description": "Azimuth, degrees: 0 south, -90 east, 90 west", "default": 0.0},
    "losses": qty("System losses as a fraction", default=0.14),
    "albedo": {"type": "number", "description": "Ground albedo", "default": 0.2},
    "temperature_coefficient": {"type": "number", "description": "Power temperature coefficient, 1/K",
                                "default": -0.004},
    "noct": {"type": "number", "description": "Nominal operating cell temperature, °C", "default": 45.0},
    "inverter_power": qty("Inverter AC power limit"),
}
BATTERY = {
    "battery_kWh": qty("Battery capacity, kWh", default=0), "battery_kW": qty("Battery power limit, kW"),
    "round_trip_efficiency": qty("Battery round-trip efficiency", default=0.9),
    "min_soc": qty("Minimum state of charge", default=0.1),
}

FILE_SPECS = {
    "meter": OperationSpec("Meter / supplier / Home Assistant CSV: totals by F1-F3 band and month, daily profile, "
                           "base load, peak; offers ranked", obj({**METER, **OFFERS})),
    "weather": OperationSpec("EPW or PVGIS TMY weather file summary", obj({})),
    "pv_simulation": OperationSpec("Hourly PV production over the weather file's year", obj(PV, ("peak_power",))),
    "self_consumption": OperationSpec("PV (weather_path) against the meter file (path), with a battery: "
                                      "self-consumption and self-sufficiency", obj({**METER, **PV, **BATTERY},
                                                                                   ("peak_power",))),
    "matpower": OperationSpec("Load flow (and a fault) of a MATPOWER .m case", obj({
        "fault_bus": {"type": "integer", "description": "Bus of a three-phase fault"},
        "generators": {"type": "array", "description": "Fault: generators", "items": {"type": "object",
                                                                                      "properties": {
            "bus": {"type": "integer", "description": "Bus number"},
            "x": {"type": "number", "description": "Subtransient reactance, per unit"}}}},
        "Zf": qty("Fault impedance, per unit", default=0),
        "prefault_V": {"type": "number", "description": "Pre-fault voltage, per unit", "default": 1.0},
        "base_kV": qty("Base voltage for currents in kA")})),
    "qet": OperationSpec("QElectroTech project summary", obj({})),
}

SERIES = {"type": "array", "description": "Series to draw", "items": {"type": "object", "properties": {
    "x": {"type": "array", "items": {"type": "number"}, "description": "x values"},
    "y": {"type": "array", "items": {"type": "number"}, "description": "y values"},
    "label": text("Legend label"), "style": text("'points' draws markers, anything else a line", default="line")},
    "required": ["x", "y"]}}
LABELS = {"title": text("Chart title"), "label": text("Series label", default="kWh"),
          "ylabel": text("y axis label", default="kWh")}


def plot_catalogue() -> LazyCatalogue:
    """elec_plot: the arguments of each chart."""
    def build() -> dict[str, OperationSpec]:
        from engine.domains.engineering.electrical import plants

        return {
            "phasors": OperationSpec("Phasor diagram", obj({
                "phasors": {"type": "array", "description": "Phasors", "items": {"type": "object", "properties": {
                    "label": text("Label"),
                    "value": {"type": ["number", "string", "object", "array"],
                              "description": "'230 V' (angle 0), '230-10j V', {magnitude, angle (deg)} or "
                                             "[magnitude, angle]"},
                    "kind": text("Quantity", enum=["voltage", "current"], default="voltage")}, "required": ["value"]}},
                "title": text("Chart title")}, ("phasors",))),
            "profile": OperationSpec("Average daily profile and daily energy of the meter file given as path",
                                     obj(METER)),
            "monthly": OperationSpec("Bars of values by label (e.g. months)", obj({
                "values": {"type": "object", "additionalProperties": {"type": QTY},
                           "description": "{label: number}"}, **LABELS}, ("values",))),
            "pv_months": OperationSpec("PV production by month: from the weather file given as path (PV system "
                                       "arguments) or pv_estimate's arguments", obj({
                                           **PV, "specific_yield": {"type": "number", "description": "kWh/kWp/year"},
                                           "monthly_irradiation": {"type": "array", "items": {"type": "number"},
                                                                   "description": "12 monthly values, kWh/m²"},
                                           "performance_ratio": qty("Performance ratio", default=0.8), **LABELS},
                                           ("peak_power",))),
            "merit_order": OperationSpec("Merit-order supply curve and the demand",
                                         from_signature(plants.merit_order).args),
            "wind_curve": OperationSpec("Wind turbine power curve, 0-30 m/s (wind arguments)",
                                        from_signature(plants.wind).args),
            "xy": OperationSpec("Any x-y series", obj({"series": SERIES, "title": text("Chart title"),
                                                       "xlabel": text("x axis label"), "ylabel": text("y axis label")},
                                                      ("series",))),
        }
    return LazyCatalogue(build, with_catalogue=False)


PVGIS_SPECS = {
    "pv": OperationSpec("Monthly and yearly production of a grid-connected PV system", obj({}, ("peak_power_kw",))),
    "tmy": OperationSpec("Typical meteorological year saved as a CSV in the outputs folder", obj({})),
}
